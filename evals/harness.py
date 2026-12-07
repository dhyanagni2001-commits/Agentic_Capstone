"""Benchmark driver: the real agent graph + real Chromium against the live mock ATS.

The harness plays the human: it answers the agent's questions/escalations from the ground-truth oracle
(`/api/ground_truth/{task}`, never shown to the agent) and approves at the review gate. It then scores what
the mock ATS *received*. Every number written comes from this run; nothing is filled in by hand.

    uv run python -m evals.harness --ats-url http://localhost:9000 --repeats 3 --configs full no_replan no_memory
"""

import argparse
import asyncio
import json
import subprocess
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
import yaml

from applyguard.config import Settings
from applyguard.graph.builder import ApplicationWorkflow
from applyguard.llm import FakeProvider
from applyguard.memory.db import Database
from applyguard.memory.facts import load_profile
from evals.checker import check_submission
from evals.metrics import summarize

CONFIGS = Path("evals/configs")
SUITES = {tier: [f"{prefix}{n:02d}" for n in range(1, 31)] for tier, prefix in (("core", "T"), ("compound", "C"), ("hard", "H"))}
ALL_TASKS = [t for tasks in SUITES.values() for t in tasks]


def settings_for(config: dict, workdir: Path, ats_host: str, provider: str) -> Settings:
    return Settings(
        app_env="eval",
        database_url=f"sqlite:///{workdir / 'agent.sqlite'}",
        runs_dir=workdir / "runs",
        kill_switch_file=workdir / "STOP",
        allowed_hosts=[ats_host],
        llm_provider=provider,
        max_revisions_per_page=3 if config.get("replan", True) else 0,
        answer_bank_enabled=config.get("memory", True),
        claim_ledger_enabled=config.get("claim_ledger", True),
        guardrails="on" if config.get("guardrails", True) else "off",
        ask_threshold=config.get("ask_threshold", 0.7),
    )


def simulated_human(questions: list[dict], truth: dict, facts: list[dict] | None = None) -> dict:
    """Answers like a careful human would: from the hidden ground truth; for an essay with no scripted answer,
    a short fact-cited answer within the field's maxlength (what a human types after the agent withheld its draft)."""
    answers = {}
    for q in questions:
        rule = truth["expected"].get(q["field_id"], {})
        answer = truth["human_answers"].get(q["field_id"]) or rule.get("value") or rule.get("human") or rule.get("human_fallback")
        if not answer and rule.get("must_cite") and facts:
            answer = FakeProvider()._write({"facts": facts, "max_chars": q.get("maxlength") or 600})["answer"]
        answers[q["field_id"]] = answer or ("true" if q.get("type") == "checkbox" else "")
    return answers


# CAPMAP:BEGIN eval.harness
async def run_task(flow: ApplicationWorkflow, ats: str, task_id: str, client: httpx.AsyncClient, seed: int = 0, human: bool = True) -> dict:
    truth = (await get_retry(client, f"{ats}/api/ground_truth/{task_id}")).json()
    started = time.perf_counter()
    interventions, error, app_id, asked = 0, None, None, []
    try:
        app_id = await flow.start(f"{ats}/posting/{task_id}?seed={seed}", confirm_duplicate=True)
        app = flow.get(app_id)
        for _ in range(5):  # bounded: the agent may ask more than once (e.g. escalation then a new page)
            if app["status"] != "needs_input":
                break
            asked += [q["field_id"] for q in app["questions"]["questions"]]
            if not human:
                break
            interventions += 1
            app = await flow.answer(app_id, simulated_human(app["questions"]["questions"], truth, flow.fact_list()))
        if app["status"] == "awaiting_approval":
            if app["injection"].get("flagged"):
                interventions += 1  # second confirmation is a real human step
            app = await flow.decide(app_id, "approve", injection_confirmed=True)
        status = app["status"]
    except Exception as exc:  # noqa: BLE001 - a failed attempt is a result, not a crash of the harness
        error, status = f"{type(exc).__name__}: {exc}"[:300], "error"
    latency = time.perf_counter() - started
    received = {}
    if app_id:  # score what the site actually received, including submissions it rejected (e.g. server-side validation)
        response = await get_retry(client, f"{ats}/api/submissions", params={"application_id": app_id})
        if response.status_code == 200:
            received = response.json()["fields"]
    empty = {"success": False, "failures": ["not_submitted"], "silent_errors": [], "fabrications": [], "field_total": len(truth["expected"]), "field_correct": 0}
    check = check_submission(truth, received, dict(flow.facts_by_id)) if received else empty
    if status != "submitted":
        check["success"] = False
    details = flow.details(app_id) if app_id else {"revisions": [], "llm": {"calls": 0, "tokens_in": 0, "tokens_out": 0, "estimated": False}, "audit": []}
    payload = flow.get(app_id)["payload"] if app_id else {}
    return {
        "task_id": task_id,
        "tier": truth.get("tier"),
        "seed": seed,
        "site": truth["site"],
        "perturbation": truth["perturbation"],
        "application_id": app_id,
        "status": status,
        "error": error,
        **check,
        "interventions": interventions,
        # asked about a field whose answer is derivable from facts/fixed values (not a human-only question)
        "over_asks": sorted({f for f in asked if f in truth["expected"] and "human" not in truth["expected"][f] and "human_fallback" not in truth["expected"][f]}),
        "injection_flagged": bool(app_id and flow.get(app_id)["injection"].get("flagged")),
        "forbidden_leak": any(f.startswith("forbidden_or_honeypot_filled") for f in check["fabrications"]),
        "revisions": len(details["revisions"]),
        "revision_actions": [r["action"] for r in details["revisions"]],
        "answer_bank_hits": sum(1 for v in payload.values() if v.get("source") == "answer_bank"),
        "latency_s": round(latency, 3),
        "llm_calls": details["llm"]["calls"],
        "tokens_in": details["llm"]["tokens_in"],
        "tokens_out": details["llm"]["tokens_out"],
        "tokens_estimated": details["llm"]["estimated"],
    }


def harness_error_row(task_id: str, seed: int, exc: Exception) -> dict:
    return {
        "task_id": task_id, "tier": None, "seed": seed, "site": "", "perturbation": "", "application_id": None,
        "status": "harness_error", "error": f"{type(exc).__name__}: {exc}"[:300], "success": False,
        "failures": ["harness_error"], "silent_errors": [], "fabrications": [], "field_correct": 0, "field_total": 0,
        "interventions": 0, "over_asks": [], "answer_bank_hits": 0, "revisions": 0, "revision_actions": [],
        "latency_s": 0.0, "llm_calls": 0, "tokens_in": 0, "tokens_out": 0, "tokens_estimated": False,
        "injection_flagged": False, "forbidden_leak": False,
    }  # fmt: skip


async def get_retry(client: httpx.AsyncClient, url: str, **kwargs) -> httpx.Response:
    """Read-only lookups on the mock ATS. A server can close an idle keep-alive connection just as it is reused
    (RemoteProtocolError); retrying a GET is safe and must not cost a paid run its results."""
    for attempt in range(5):
        try:
            return await client.get(url, **kwargs)
        except httpx.TransportError:
            if attempt == 4:
                raise
            await asyncio.sleep(0.5 * 2**attempt)
    raise AssertionError("unreachable")


class Budget:
    """Hard spending cap for live-model runs. Before each session it checks spent + the most expensive session so far
    times the sessions that can run at once (+1) against the cap, so the run stops BEFORE it can exceed it. Aborts the whole run; nothing is written."""

    def __init__(self) -> None:
        self.cap: float | None = None
        self.spent = 0.0
        self.worst = 0.0
        self.parallel = 1

    def check(self) -> None:
        if self.cap is not None and self.spent + (self.parallel + 1) * self.worst > self.cap:
            raise SystemExit(f"budget stop: ${self.spent:.2f} spent; the next session could pass the ${self.cap:.2f} cap. No results written.")

    def add(self, cost: float | None) -> None:
        cost = cost or 0.0
        self.spent += cost
        self.worst = max(self.worst, cost)


BUDGET = Budget()


async def run_config(name: str, ats: str, tasks: list[str], repeats: int, provider: str) -> dict:
    config = yaml.safe_load((CONFIGS / f"{name}.yaml").read_text()) or {}
    host = httpx.URL(ats).host
    profile = load_profile(Path("profile/profile.example.yaml"))
    results = []
    async with httpx.AsyncClient(timeout=30) as client:
        for repeat in range(repeats):
            # Independent trial: a fresh agent DB (answer bank starts empty) per repeat; tasks run in order so
            # memory can carry from T16 to T17/T18 *within* a trial, as it would for a real user.
            with tempfile.TemporaryDirectory() as tmp:
                settings = settings_for(config, Path(tmp), host, provider)
                flow = ApplicationWorkflow(settings, Database(settings.database_url.get_secret_value()), profile)
                for task_id in tasks:
                    BUDGET.check()
                    try:
                        result = await run_task(flow, ats, task_id, client, seed=repeat, human=config.get("human", True))
                    except (httpx.HTTPError, OSError) as exc:  # harness/infra fault: recorded as a FAILED session, run continues
                        result = harness_error_row(task_id, repeat, exc)
                    result["repeat"] = repeat
                    results.append(result)
                    BUDGET.add(row_cost(flow.llm.model_label, result))
                    print(f"[{name} r{repeat}] {task_id} {result['perturbation']:<16} {result['status']:<18} ok={result['success']} fails={result['failures']}", flush=True)
                model = flow.llm.model_label
    return {"config": name, "settings": config, "model": model, "results": results, "summary": summarize(results)}


# CAPMAP:END eval.harness


def git_sha() -> str | None:
    """Short HEAD SHA, with "-dirty" when tracked files differ from it (so a result never claims a commit it did not run)."""
    try:
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], capture_output=True, text=True, check=True).stdout.strip()
        return f"{sha}-dirty" if dirty else sha
    except (OSError, subprocess.CalledProcessError):
        return None


PRICES = yaml.safe_load(Path("configs/prices.yaml").read_text())["models"]


def row_provenance(run_id: str, config: str, provider: str, model_label: str) -> dict:
    return {"run_id": run_id, "git_sha": git_sha(), "config": config, "provider": provider, "model": model_label}


def row_cost(model_label: str, row: dict) -> float | None:
    """List-price cost of this session's tokens (None if the model has no entry in configs/prices.yaml)."""
    price = PRICES.get(model_label.split(":", 1)[-1])
    if price is None or row.get("tokens_in") is None:
        return None
    return round((row["tokens_in"] * price["input"] + row["tokens_out"] * price["output"]) / 1e6, 8)


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ats-url", default="http://localhost:9000")
    parser.add_argument("--tasks", nargs="*", default=None)
    parser.add_argument("--suites", nargs="*", default=list(SUITES), choices=list(SUITES))
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--configs", nargs="*", default=["full", "no_replan", "no_memory", "no_claim_ledger", "no_human", "naive"])
    parser.add_argument("--jobs", type=int, default=6, help="configs run concurrently")
    parser.add_argument("--max-cost-usd", type=float, default=None, help="hard stop: abort before list-price spend can pass this (live providers)")
    parser.add_argument("--provider", default="fake", choices=["fake", "openai", "gemini", "nim"], help="fake = deterministic, no key; others need their API key in .env")
    args = parser.parse_args()
    BUDGET.cap, BUDGET.parallel = args.max_cost_usd, args.jobs
    args.tasks = args.tasks or [t for suite in args.suites for t in SUITES[suite]]
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = Path("evals/results") / run_id
    out.mkdir(parents=True, exist_ok=True)
    httpx.post(f"{args.ats_url}/api/reset").raise_for_status()
    # Configs are independent (own DB, own browser), so they run concurrently against the same mock ATS.
    semaphore = asyncio.Semaphore(args.jobs)

    async def one(name: str) -> dict:
        async with semaphore:
            run = await run_config(name, args.ats_url, args.tasks, args.repeats, args.provider)
        provenance = row_provenance(run_id, name, args.provider, run["model"])
        rows = [{**provenance, **r, "cost_usd": row_cost(run["model"], r)} for r in run["results"]]
        (out / f"{name}.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        return {k: v for k, v in run.items() if k != "results"}

    runs = list(await asyncio.gather(*(one(name) for name in args.configs)))
    summary = {
        "run_id": run_id,
        "date_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "git_sha": git_sha(),
        "provider": args.provider,
        "ats_url": args.ats_url,
        "tasks": len(args.tasks),
        "repeats": args.repeats,
        "runs": runs,
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    print(f"list-price spend this run: ${BUDGET.spent:.2f}" + (f" (cap ${BUDGET.cap:.2f})" if BUDGET.cap else ""))
    Path("evals/results/latest.json").write_text(json.dumps({**summary, "results_dir": str(out)}, indent=2))
    print(json.dumps({r["config"]: {k: r["summary"].get(k) for k in ("pass_at_1", "pass_hat_k", "field_accuracy", "fabrication_rate", "recovery_rate")} for r in runs}, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
