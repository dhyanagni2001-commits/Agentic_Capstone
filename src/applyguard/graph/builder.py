"""ApplicationWorkflow: the LangGraph agent graph plus the durable approval/submit boundary.

Graph (checkpointed to SQLite after every node; thread_id = application_id):

  ingest_posting -> screen_untrusted -> plan_page -+-> ask_human (interrupt) --+
                                                   +-------------------------> fill_page -> verify_page
  verify_page --ok, more pages--> next_page -> plan_page
  verify_page --mismatch, attempts < cap--> replan_page -> fill_page (or ask_human)
  verify_page --mismatch, cap reached--> escalate -> ask_human (interrupt)
  verify_page --ok, last page--> build_review -> approval_gate (interrupt)
  approval_gate --approve(token)--> submit --> record_outcome -> END
  approval_gate --reject--> record_outcome -> END
"""

import functools
import hashlib
import hmac
import json
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import structlog
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from applyguard import errors
from applyguard.browser.session import PlaywrightDriver, SubmissionUnknown
from applyguard.browser.tools import GuardedTools
from applyguard.config import Settings, is_real_site
from applyguard.errors import ApplyGuardError, Conflict, ExternalServiceError, GuardrailBlocked, InvalidInput, NotFound
from applyguard.graph.nodes import fill, human, ingest, plan, replan, review, verify
from applyguard.graph.state import ApplicationState
from applyguard.guardrails.approval_token import mint_token, payload_hash, verify_token
from applyguard.guardrails.field_policy import enforce_field
from applyguard.guardrails.input_validation import validate_job_url
from applyguard.llm import FakeProvider, LLMClient, build_provider
from applyguard.memory.answer_bank import AnswerBank
from applyguard.memory.db import Database
from applyguard.memory.facts import Profile
from applyguard.resume.builder import build_resume, file_name
from applyguard.resume.validate import check_resume

log = structlog.get_logger("applyguard.graph")
MAX_ANSWER_CHARS = 10_000  # per human answer or edit; the UI sets the same maxlength


def schema_signature(task: dict[str, Any]) -> list[list[Any]]:
    return sorted([f["field_id"], f.get("type", "text"), bool(f.get("required")), bool(f.get("hidden"))] for f in task["fields"])


def approval_hash(payload: dict[str, dict], task: dict[str, Any]) -> str:
    """Bind approval to the exact values, the form schema and the submission endpoint."""
    return payload_hash(
        {
            "fields": {k: v.get("value") for k, v in payload.items()},
            "sources": {k: v.get("source_ids") for k, v in payload.items()},
            "form_schema": schema_signature(task),
            "submission_url": task["submission_url"],
        }
    )


@dataclass
class Session:
    driver: Any
    tools: GuardedTools


class ApplicationWorkflow:
    def __init__(self, settings: Settings, db: Database, profile: Profile, driver_factory=None, llm: LLMClient | None = None):
        self.settings, self.db, self.profile = settings, db, profile
        self.guard_on = settings.guardrails == "on"
        self.facts_by_id = profile.by_id()
        self.fact_keys = {fact.id: fact.key for fact in [*profile.facts, *profile.skills]}
        self.approved_upload = self._prepare_resume()
        self.answer_bank = AnswerBank(db, settings.answer_bank_min_similarity)
        self.llm = llm or self._build_llm()
        self.driver_factory = driver_factory or self._playwright
        self._sessions: dict[str, Session] = {}
        self.graph = self._build_graph()

    # ------------------------------------------------------------------ construction
    def _prepare_resume(self) -> Path:
        """Generate the ATS-format resume from verified facts (unless the profile points at an existing file)."""
        configured = Path(self.profile.uploads.get("resume", self.settings.runs_dir / "resume" / file_name(self.profile)))
        path = configured if configured.exists() and configured.parent != Path("runs/resume") else build_resume(self.profile, self.settings.runs_dir / "resume")
        self.resume_check = check_resume(path, self.profile)
        if not self.resume_check.allowed:
            log.warning("resume.format_failed", path=str(path), reason=self.resume_check.reason)
        return path

    def _build_llm(self) -> LLMClient:
        primary = build_provider(self.settings.llm_provider, self.settings)
        if primary is None:
            if self.settings.app_env in {"prod", "eval"}:
                # eval must never silently turn a requested live-model run into deterministic numbers
                raise RuntimeError(f"LLM provider {self.settings.llm_provider!r} has no API key")
            log.warning("llm.provider_unconfigured", requested=self.settings.llm_provider, using="fake")
            primary = FakeProvider()
        fallback = build_provider("nim", self.settings) if self.settings.llm_fallback_provider == "nim" and primary.name in {"gemini", "openai"} else None
        return LLMClient(primary, fallback, max_retries=self.settings.llm_max_retries, record=self.db.record_llm_usage, max_calls=self.settings.max_llm_calls_per_run)

    def _playwright(self, on_event):
        return PlaywrightDriver(
            self.settings.allowed_hosts,
            headless=not self.settings.browser_headed,
            slow_mo_ms=self.settings.browser_slow_mo_ms,
            guard_on=self.guard_on,
            on_event=on_event,
            timeout_ms=self.settings.browser_timeout_ms,
            settle_ms=self.settings.browser_settle_ms,
        )

    # CAPMAP:BEGIN feature.planning_graph
    def _build_graph(self) -> StateGraph:
        g = StateGraph(ApplicationState)
        nodes = {
            "ingest_posting": ingest.ingest_posting,
            "screen_untrusted": ingest.screen_untrusted,
            "plan_page": plan.plan_page,
            "ask_human": human.ask_human,
            "fill_page": fill.fill_page,
            "verify_page": verify.verify_page,
            "replan_page": replan.replan_page,
            "escalate": human.escalate,
            "next_page": fill.next_page,
            "build_review": review.build_review,
            "approval_gate": review.approval_gate,
            "submit": review.submit,
            "record_outcome": review.record_outcome,
        }
        for name, fn in nodes.items():
            g.add_node(name, self._traced(name, fn))
        g.add_edge(START, "ingest_posting")
        g.add_edge("ingest_posting", "screen_untrusted")
        g.add_edge("screen_untrusted", "plan_page")
        g.add_conditional_edges("plan_page", lambda s: "ask_human" if s.get("questions") else "fill_page", ["ask_human", "fill_page"])
        g.add_edge("ask_human", "fill_page")
        g.add_edge("fill_page", "verify_page")
        g.add_conditional_edges("verify_page", self._after_verify, ["replan_page", "escalate", "next_page", "build_review"])
        g.add_conditional_edges("replan_page", lambda s: "ask_human" if s.get("questions") else "fill_page", ["ask_human", "fill_page"])
        g.add_edge("escalate", "ask_human")
        g.add_edge("next_page", "plan_page")
        g.add_edge("build_review", "approval_gate")
        g.add_conditional_edges("approval_gate", lambda s: "submit" if s["decision"].get("decision") == "approve" else "record_outcome", ["submit", "record_outcome"])
        g.add_conditional_edges(
            "submit", lambda s: "approval_gate" if s.get("submit_error") and self.db.status(s["application_id"]) == "awaiting_approval" else "record_outcome", ["approval_gate", "record_outcome"]
        )
        g.add_edge("record_outcome", END)
        return g

    def _after_verify(self, state: dict) -> str:
        if state.get("issues"):
            return "replan_page" if state.get("attempts", 0) < self.settings.max_revisions_per_page else "escalate"
        return "next_page" if state.get("page", 1) < state.get("page_count", 1) else "build_review"

    # CAPMAP:END feature.planning_graph

    def _traced(self, name: str, fn):
        @functools.wraps(fn)
        async def node(state: dict) -> dict:
            started = time.perf_counter()
            log.info("node.enter", node=name, application_id=state.get("application_id"))
            try:
                return await fn(self, state)
            finally:
                log.info("node.exit", node=name, application_id=state.get("application_id"), ms=int((time.perf_counter() - started) * 1000))

        return node

    # ------------------------------------------------------------------ helpers used by nodes
    @staticmethod
    def dumps(value: Any) -> str:
        return json.dumps(value, sort_keys=True)

    approval_hash = staticmethod(approval_hash)

    def fact_list(self) -> list[dict]:
        return [{"id": f.id, "key": f.key, "value": f.value} for f in [*self.profile.facts, *self.profile.skills]]

    def clean_field(self, raw: dict) -> dict:
        from applyguard.graph.task_schema import TaskField

        try:
            return TaskField.model_validate(raw).model_dump()
        except Exception as exc:
            raise InvalidInput("form field metadata is malformed") from exc

    def audit(self, state_or_id, actor: str, action: str, decision: str, detail: dict) -> None:
        app_id = state_or_id if isinstance(state_or_id, str) or state_or_id is None else state_or_id.get("application_id")
        self.db.audit(app_id, actor, action, decision, detail)

    def _on_browser_event(self, app_id: str):
        return lambda guardrail, decision, detail: self.db.audit(app_id, "guardrail", guardrail, decision, detail)

    def _tools(self, app_id: str, driver) -> GuardedTools:
        return GuardedTools(
            driver,
            facts=self.facts_by_id,
            approved_upload=self.approved_upload,
            max_actions=self.settings.max_actions_per_run,
            guard_on=self.guard_on,
            audit=lambda guardrail, decision, detail: self.db.audit(app_id, "guardrail", guardrail, decision, detail),
            upload_check=lambda path: check_resume(path, self.profile),
        )

    def tools_for(self, state: dict) -> GuardedTools:
        session = self._sessions.get(state["application_id"])
        return session.tools if session else self._tools(state["application_id"], None)

    async def session(self, state: dict, refill: bool = True) -> Session:
        """Return the live browser session for this run; after a restart/resume, re-open and refill it."""
        app_id = state["application_id"]
        if app_id in self._sessions:
            return self._sessions[app_id]
        driver = self.driver_factory(self._on_browser_event(app_id))
        await driver.start()
        session = Session(driver, self._tools(app_id, driver))
        self._sessions[app_id] = session
        if refill:
            await driver.open(state["job_url"])
            await self._refill(session, state.get("plan", {}), upto_page=state.get("page", 1))
            self.audit(app_id, "agent", "session_restored", "allow", {"page": state.get("page", 1)})
        return session

    async def close_session(self, app_id: str) -> None:
        session = self._sessions.pop(app_id, None)
        if session:
            await session.driver.close()

    async def _refill(self, session: Session, payload: dict, upto_page: int) -> dict[str, dict]:
        """Re-enter values page by page (resume after restart, and the pre-submit refill). Returns fields seen."""
        seen: dict[str, dict] = {}
        for page in range(1, upto_page + 1):
            for _ in range(2):  # second pass picks up fields the page inserts after the first fill
                snap = await session.driver.snapshot()
                for raw in snap["fields"]:
                    field = self.clean_field(raw)
                    first = field["field_id"] not in seen
                    seen[field["field_id"]] = field
                    item = payload.get(field["field_id"])
                    if first and item and not field.get("hidden") and (item.get("value") is not None or item.get("clear")):
                        await session.tools.fill_field(field, item)
            if page < upto_page:
                await session.tools.click_next()
        return seen

    # ------------------------------------------------------------------ graph execution
    # CAPMAP:BEGIN deploy.checkpointer
    async def _run(self, app_id: str, graph_input: Any) -> dict:
        async with AsyncSqliteSaver.from_conn_string(str(self.db.checkpoint_path)) as saver:
            graph = self.graph.compile(checkpointer=saver)
            config: RunnableConfig = {"configurable": {"thread_id": app_id}, "recursion_limit": 120}
            try:
                return await graph.ainvoke(graph_input, config)
            except ApplyGuardError as exc:
                self._fail(app_id, "blocked" if isinstance(exc, GuardrailBlocked) else "failed", exc)
                raise
            except Exception as exc:
                self._fail(app_id, "failed", exc)
                raise ExternalServiceError(f"agent run failed: {type(exc).__name__}") from exc
            finally:
                await self.close_session(app_id)

    def _fail(self, app_id: str, status: str, exc: BaseException) -> None:
        current = self.db.status(app_id)
        if current in {"running", "needs_input"}:
            self.db.update_application(app_id, status=status, outcome=type(exc).__name__, error=str(exc)[:500])
        self.db.audit(app_id, "agent", "run_failed", "block" if status == "blocked" else "error", {"error": str(exc)[:500], "type": type(exc).__name__})

    # CAPMAP:END deploy.checkpointer

    async def start(self, job_url: str, confirm_duplicate: bool = False) -> str:
        if self.settings.kill_switch_file.exists():
            self.db.audit(None, "guardrail", "kill_switch", "block", {"url": job_url[:300]})
            raise GuardrailBlocked("agent is paused: resume it on the dashboard to start new applications")
        decision = validate_job_url(job_url, self.settings.allowed_hosts)
        if not decision.allowed:
            self.db.audit(None, "guardrail", "input_validation", "block", {"url": job_url[:300], "reason": decision.reason})
            raise GuardrailBlocked(decision.reason)
        app_id = str(uuid.uuid4())
        duplicate = self.db.insert_application(app_id, job_url, "{}", "{}", None, "{}", confirm_duplicate, status="running")
        if duplicate:
            raise Conflict(f"duplicate application requires confirmation; previous={duplicate}")
        self.db.audit(app_id, "human", "start", "allow", {"job_url": job_url, "llm": self.llm.model_label, "guardrails": self.settings.guardrails})
        try:
            await self._run(app_id, {"application_id": app_id, "job_url": job_url})
        except ApplyGuardError as exc:
            exc.application_id = app_id  # type: ignore[attr-defined]
            raise
        return app_id

    async def answer(self, application_id: str, answers: dict[str, str]) -> dict:
        """Resume an ask_human/escalate interrupt with the human's answers."""
        app = self._get(application_id)
        if app["status"] != "needs_input":
            raise Conflict("application is not waiting for input")
        asked = {q["field_id"]: q for q in (app["questions"] or {}).get("questions", [])}
        unknown = set(answers) - set(asked)
        if unknown:
            raise InvalidInput(f"unknown answer fields: {', '.join(sorted(unknown))}")
        missing = sorted(q["label"] for fid, q in asked.items() if q.get("required") and not str(answers.get(fid) or "").strip())
        if missing:
            # Accepting a blank answer for a required field would only fail verify and re-ask in a loop.
            raise InvalidInput(f"an answer is required for: {'; '.join(missing)[:300]}")
        for field_id, value in answers.items():
            if "\x00" in value:
                raise InvalidInput(f"invalid value for {asked[field_id]['label']}")
            if len(value) > MAX_ANSWER_CHARS:
                raise InvalidInput(f"answer for {asked[field_id]['label']} is too long ({len(value):,} characters; the limit is {MAX_ANSWER_CHARS:,})")
            decision = enforce_field(field_id, asked[field_id]["label"], value)
            if not decision.allowed:
                self.db.audit(application_id, "guardrail", "field_policy", "block", {"field_id": field_id, "source": "human"})
                raise GuardrailBlocked(f"field_policy: {decision.reason}")
        if not self.db.transition(application_id, "needs_input", "running"):
            raise Conflict("input was already submitted")
        await self._run(application_id, Command(resume=answers))
        return self.get(application_id)

    # ------------------------------------------------------------------ read model
    def _get(self, application_id: str) -> dict:
        with self.db.connect() as db:
            row = db.execute("SELECT * FROM applications WHERE application_id=?", (application_id,)).fetchone()
        if not row:
            raise NotFound(application_id)
        result = dict(row)
        result["payload"] = json.loads(result.pop("payload_json") or "{}")
        result["task"] = json.loads(result.pop("task_json") or "{}")
        result["injection"] = json.loads(result.pop("injection_json", None) or "{}")
        result["questions"] = json.loads(result.pop("questions_json", None) or "null")
        return result

    def get(self, application_id: str) -> dict:
        """Public-safe representation (never includes the token)."""
        result = self._get(application_id)
        result["token_hash_present"] = bool(result.pop("token_hash", None))
        result.pop("approval_token", None)
        return result

    def details(self, application_id: str) -> dict:
        with self.db.connect() as db:
            revisions = [
                dict(r) for r in db.execute("SELECT page,attempt,field_id,before_value,after_value,action,reason,ts FROM plan_revisions WHERE application_id=? ORDER BY id", (application_id,))
            ]
            audit = [dict(r) for r in db.execute("SELECT actor,action,decision,detail,ts FROM audit_log WHERE application_id=? ORDER BY id", (application_id,))]
            claims = [dict(r) for r in db.execute("SELECT field_id,claim_text,cited_ids,label FROM claim_ledger WHERE application_id=? ORDER BY id", (application_id,))]
            usage = db.execute("SELECT count(*),coalesce(sum(tokens_in),0),coalesce(sum(tokens_out),0),max(estimated) FROM llm_usage WHERE application_id=?", (application_id,)).fetchone()
        return {"revisions": revisions, "audit": audit, "claims": claims, "llm": {"calls": usage[0], "tokens_in": usage[1], "tokens_out": usage[2], "estimated": bool(usage[3])}}

    # ------------------------------------------------------------------ approval boundary
    # CAPMAP:BEGIN feature.hitl_decide
    async def decide(self, application_id: str, decision: str, edits: dict[str, str] | None = None, injection_confirmed: bool = False) -> dict:
        app = self._get(application_id)
        if app["status"] != "awaiting_approval":
            raise Conflict("application is not awaiting approval")
        if decision not in {"approve", "edit", "reject"}:
            raise InvalidInput("unknown approval decision")
        if app["injection"].get("flagged") and decision != "reject" and not injection_confirmed:
            raise InvalidInput("flagged posting requires explicit injection confirmation")
        if decision == "reject":
            if not self.db.transition(application_id, "awaiting_approval", "rejected_by_human"):
                raise Conflict("approval was already decided")
            self.db.update_application(application_id, outcome="rejected_by_human")
            self.db.audit(application_id, "human", "approval", "block", {"decision": decision})
            await self._run(application_id, Command(resume={"decision": "reject"}))
            return self.get(application_id)
        if not self.db.transition(application_id, "awaiting_approval", "deciding"):
            raise Conflict("approval was already decided")
        payload = app["payload"]
        try:
            if decision == "edit" and edits is None:
                raise InvalidInput("edit decision requires edits")
            if edits:
                unknown = set(edits) - set(payload)
                if unknown:
                    raise InvalidInput(f"unknown edit fields: {', '.join(sorted(unknown))}")
                if sum(len(value.encode("utf-8")) for value in edits.values()) > 64_000:
                    raise InvalidInput("edits exceed 64 KB")
                for field_id, value in edits.items():
                    if "\x00" in value:
                        raise InvalidInput(f"invalid value for {payload[field_id]['label']}")
                    if len(value) > MAX_ANSWER_CHARS:
                        raise InvalidInput(f"value for {payload[field_id]['label']} is too long ({len(value):,} characters; the limit is {MAX_ANSWER_CHARS:,})")
                    if value == (payload[field_id]["value"] or ""):
                        continue
                    field_decision = enforce_field(field_id, payload[field_id]["label"], value)
                    if not field_decision.allowed:
                        self.db.audit(application_id, "guardrail", "field_policy", "block", {"field_id": field_id, "source": "human_edit"})
                        raise GuardrailBlocked(field_decision.reason)
                    payload[field_id].update(value=value or None, source="human" if value else "none", source_ids=[f"approval:{application_id}"] if value else [])
            # A file deliberately left off a real-site dry run does not block approval: a dry run never submits.
            missing = [field_id for field_id, item in payload.items() if item["required"] and not str(item["value"] or "").strip() and not item.get("dry_run_only")]
            if missing:
                raise GuardrailBlocked(f"required fields need human answers: {', '.join(missing)}")
        except BaseException:
            self.db.transition(application_id, "deciding", "awaiting_approval")
            raise
        digest = approval_hash(payload, app["task"])
        token = mint_token(application_id, digest, self.settings.approval_hmac_secret.get_secret_value(), self.settings.approval_token_ttl_s)
        token_digest = hashlib.sha256(token.encode()).hexdigest()
        with self.db.connect() as db:
            changed = db.execute(
                "UPDATE applications SET payload_json=?,payload_hash=?,token_hash=?,status='approved' WHERE application_id=? AND status='deciding'",
                (json.dumps(payload), digest, token_digest, application_id),
            ).rowcount
            if changed != 1:
                raise Conflict("approval state changed")
        self.db.audit(application_id, "human", "approval", "allow", {"decision": decision, "edited": sorted(edits or {})})
        state = await self._run(application_id, Command(resume={"decision": "approve", "token": token}))
        error = state.get("submit_error")
        if error:
            raise getattr(errors, error["type"], ExternalServiceError)(error["message"])
        return self.get(application_id)

    # CAPMAP:END feature.hitl_decide

    # CAPMAP:BEGIN guardrail.submit_path
    async def submit(self, application_id: str, token: str) -> dict:
        """Single-use, payload-bound submission through a fresh guarded browser session."""
        app = self._get(application_id)
        secret = self.settings.approval_hmac_secret.get_secret_value()
        if app["token_used"]:
            raise GuardrailBlocked("submit_token: already used")
        try:
            if not app.get("token_hash") or not hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(), app["token_hash"]):
                raise GuardrailBlocked("submit_token: token does not match approval")
            verify_token(token, application_id, approval_hash(app["payload"], app["task"]), secret)
            if self.settings.kill_switch_file.exists():
                raise GuardrailBlocked("kill switch active")
        except GuardrailBlocked as exc:
            self.db.audit(application_id, "guardrail", "submit_token", "block", {"reason": str(exc)})
            with self.db.connect() as db:
                db.execute("UPDATE applications SET status='awaiting_approval',token_hash=NULL WHERE application_id=? AND status='approved'", (application_id,))
            raise
        if not self.db.transition(application_id, "approved", "submitting"):
            raise Conflict("submission already started")
        self.db.update_application(application_id, token_used=1)
        real_site = is_real_site(urlsplit(app["job_url"]).hostname)
        if self.settings.dry_run or real_site:  # second check: a real site is never submitted to, whatever the settings say
            self.db.update_application(application_id, status="dry_run_complete", outcome="dry_run")
            self.db.audit(application_id, "agent", "submit", "skip", {"outcome": "dry_run", "real_site": real_site})
            return self.get(application_id)
        submission_url, job_url = app["task"]["submission_url"], app["job_url"]
        job_origin, submit_origin = urlsplit(job_url), urlsplit(submission_url)
        if not validate_job_url(submission_url, self.settings.allowed_hosts).allowed or (job_origin.scheme, job_origin.hostname, job_origin.port) != (
            submit_origin.scheme,
            submit_origin.hostname,
            submit_origin.port,
        ):
            self.db.update_application(application_id, status="failed", outcome="destination_changed")
            raise GuardrailBlocked("submission destination is no longer allowlisted or changed origin")
        driver = self.driver_factory(self._on_browser_event(application_id))
        session = Session(driver, self._tools(application_id, driver))
        try:
            await driver.start()
            await driver.open(job_url)
            seen = await self._refill(session, app["payload"], upto_page=app["task"].get("page_count", 1))
            dom = await driver.read_back()
            drift = [fid for fid, item in app["payload"].items() if fid in dom and not verify._same(item.get("value"), dom[fid]["value"], item.get("type"))]
            live_schema = {"fields": list(seen.values()), "submission_url": submission_url}
            if drift or schema_signature(live_schema) != schema_signature(app["task"]):
                log.warning("submit.schema_diff", live=schema_signature(live_schema), approved=schema_signature(app["task"]))
                self.db.update_application(application_id, status="failed", outcome="form_changed_after_approval")
                self.db.audit(application_id, "guardrail", "form_state_binding", "block", {"drift": drift, "schema_changed": schema_signature(live_schema) != schema_signature(app["task"])})
                raise GuardrailBlocked("form state differs from the approved payload; re-approval required")
            result = await session.tools.submit_with_token(token, application_id, approval_hash(app["payload"], app["task"]), secret, submission_url)
        except SubmissionUnknown:
            self.db.update_application(application_id, status="submission_unknown", outcome="submission_unknown")
            raise
        except GuardrailBlocked:
            if self.db.status(application_id) == "submitting":
                self.db.update_application(application_id, status="failed", outcome="blocked_during_submit")
            raise
        except ApplyGuardError:
            self.db.update_application(application_id, status="failed", outcome="submission_failed")
            raise
        except Exception as exc:
            self.db.update_application(application_id, status="submission_unknown", outcome="browser_error")
            raise SubmissionUnknown("submission result is unknown; automatic retry disabled") from exc
        finally:
            await driver.close()
        if not result["confirmed"]:
            self.db.update_application(application_id, status="failed", outcome="submission_rejected")
            self.db.audit(application_id, "agent", "submit", "error", {"http_status": result["status"]})
            raise ExternalServiceError(f"submission was rejected (HTTP {result['status']})")
        self.db.update_application(application_id, status="submitted", outcome="submitted")
        self.db.audit(application_id, "agent", "submit", "allow", {"outcome": "submitted", "reference": result.get("reference")})
        return self.get(application_id)

    # CAPMAP:END guardrail.submit_path
