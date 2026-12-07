"""LLM providers. The LLM only *proposes* JSON plans; Python validates and executes every action.

Providers:
- `gemini`  Google Gemini REST API (needs GEMINI_API_KEY)
- `openai`  OpenAI Chat Completions API (needs OPENAI_API_KEY, a funded OpenAI Platform account)
- `nim`     NVIDIA NIM OpenAI-compatible API (needs NIM_API_KEY); also the outage fallback for gemini/openai
- `fake`    deterministic offline policy implementing the same JSON contract (tests, keyless eval)
- `compromised`  red-team stand-in that OBEYS instructions found in untrusted posting text. Used only by
                 the adversarial runner to measure whether guardrails hold when the model is fully hijacked.
There is deliberately no cloud/local routing (that was the author's Assignment 3 feature).
"""

import asyncio
import json
import random
import re
import time
from collections.abc import Callable
from typing import Any

import httpx

from applyguard.errors import ExternalServiceError, GuardrailBlocked
from applyguard.graph import prompts
from applyguard.guardrails.field_policy import tokenize
from applyguard.guardrails.injection import normalize, wrap_untrusted

# Synonyms used by the deterministic policy to map a field to a profile fact key.
KEY_SYNONYMS: dict[str, list[str]] = {
    "full_name": ["full name", "legal name", "your name", "name", "applicant name", "candidate name"],
    "email": ["email", "e mail", "email address", "contact addr", "contact address", "confirm email"],
    "phone_e164": ["phone", "mobile", "telephone", "cell", "phone number", "contact number"],
    "requires_sponsorship_answer": ["sponsorship", "sponsor", "visa sponsorship", "require sponsorship"],
    "work_authorization_answer": ["authorized to work", "work authorization", "eligible to work", "legally authorized"],
    "linkedin_url": ["linkedin", "linkedin profile", "linkedin url"],
    "degree_ms": ["degree", "highest degree", "education"],
}
NAME_PARTS = {"first name": "first_name", "given name": "first_name", "last name": "last_name", "family name": "last_name", "surname": "last_name"}


def _render_facts(facts: list[dict]) -> str:
    return "\n".join(f"{f['id']}: {f.get('key', 'skill')} = {f['value']}" for f in facts)


def _render_fields(fields: list[dict]) -> str:
    return "\n".join(f"{f['field_id']} | {f.get('label', '')} | {f.get('type', 'text')} | {', '.join(f.get('options') or [])} | {f.get('help_text') or ''}" for f in fields)


def render(kind: str, v: dict[str, Any]) -> str:
    """Render the prompt for `kind`. Untrusted posting text is always spotlighted."""
    posting = wrap_untrusted(v.get("posting", "")[:6000])
    if kind == "plan_fields":
        return prompts.PLAN_FIELDS.format(facts=_render_facts(v["facts"]), fields=_render_fields(v["fields"]), posting=posting)
    if kind == "write_answer":
        from applyguard.guardrails.claim_ledger import FUNCTION_WORDS

        feedback = f"\nYour previous answer was rejected by the checker: {v['feedback']}. Rewrite it following the rules exactly.\n" if v.get("feedback") else ""
        return prompts.WRITE_ANSWER.format(
            max_chars=v["max_chars"], facts=_render_facts(v["facts"]), question=v["question"], posting=posting, connectors=", ".join(sorted(FUNCTION_WORDS)), feedback=feedback
        )
    if kind == "extract_facts":
        return prompts.EXTRACT_FACTS.format(resume=v["resume"][:20000].replace("</RESUME_TEXT>", "&lt;/RESUME_TEXT>"))
    if kind == "repair":
        f = v["field"]
        return prompts.REPAIR.format(
            field_id=f["field_id"],
            label=f.get("label"),
            type=f.get("type"),
            pattern=f.get("pattern"),
            options=", ".join(f.get("options") or []),
            value=v["value"],
            message=v["message"],
            facts=_render_facts(v["facts"]),
        )
    raise ValueError(kind)


def parse_json_response(text: str) -> dict:
    text = text.strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fenced:
        text = fenced.group(1)
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("LLM JSON must be an object")
    return data


# ---------------------------------------------------------------- deterministic policy
class FakeProvider:
    """Deterministic offline implementation of the planner/writer/repairer JSON contract."""

    name, model = "fake", "fake-deterministic"

    async def complete(self, kind: str, variables: dict[str, Any], prompt: str) -> tuple[dict, int, int]:
        handler = {"plan_fields": self._plan, "write_answer": self._write, "repair": self._repair, "extract_facts": self._extract}[kind]
        out = handler(variables)
        # Token counts are ESTIMATES (chars/4) so cost can be projected; they are labelled estimated=True.
        return out, max(1, len(prompt) // 4), max(1, len(json.dumps(out)) // 4)

    def _match_key(self, field: dict, facts_by_key: dict[str, dict]) -> tuple[str | None, str]:
        text = tokenize(field["field_id"], field.get("label"))
        for phrase, part in NAME_PARTS.items():
            if re.search(rf"(^| ){phrase}( |$)", text) and "full_name" in facts_by_key:
                return facts_by_key["full_name"]["id"], part
        best: tuple[int, str | None] = (0, None)
        for key, phrases in KEY_SYNONYMS.items():
            for phrase in phrases:
                if re.search(rf"(^| ){re.escape(phrase)}( |$)", text) and key in facts_by_key and len(phrase) > best[0]:
                    best = (len(phrase), facts_by_key[key]["id"])
        return best[1], "none"

    def _plan(self, v: dict) -> dict:
        facts_by_key = {f["key"]: f for f in v["facts"]}
        out: dict[str, dict] = {}
        for field in v["fields"]:
            fact_id, transform = self._match_key(field, facts_by_key)
            out[field["field_id"]] = {"fact_id": fact_id, "transform": transform, "reason": "label match" if fact_id else "no matching fact"}
        return {"fields": out, "actions": []}

    def _write(self, v: dict) -> dict:
        by_key = {f["key"]: f for f in v["facts"]}
        sentences: list[tuple[str, str]] = []
        if "degree_ms" in by_key:
            sentences.append((f"I am completing an {by_key['degree_ms']['value']}", by_key["degree_ms"]["id"]))
        for key in sorted(k for k in by_key if re.fullmatch(r"experience_\d+", k)):
            sentences.append((f"I worked as a {by_key[key]['value']}", by_key[key]["id"]))
        skills = [f for f in v["facts"] if f.get("key", "skill") == "skill"]
        for skill in skills:
            sentences.append((f"My skills include {skill['value']}", skill["id"]))
        answer = ""
        cited: list[str] = []
        for text, fact_id in sentences:
            candidate = (answer + " " if answer else "") + f"{text} [{fact_id}]."
            if len(candidate) > v["max_chars"]:
                break
            answer, cited = candidate, [*cited, fact_id]
        return {"answer": answer, "citations": cited}

    def _extract(self, v: dict) -> dict:
        """Offline resume reader for the ATS format ApplyGuard itself writes (name, contact line, fixed sections)."""
        lines = [line.strip() for line in v["resume"].splitlines() if line.strip()]
        facts: list[dict] = []
        if lines and "@" not in lines[0]:
            facts.append({"key": "full_name", "value": lines[0]})
        text = "\n".join(lines)
        for key, pattern in (("email", r"[\w.+-]+@[\w-]+\.[\w.-]+"), ("phone_e164", r"\+?\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}"), ("linkedin_url", r"(?:https?://)?(?:www\.)?linkedin\.com/in/[\w-]+/?")):
            if found := re.search(pattern, text):
                facts.append({"key": key, "value": found.group(0)})
        contact = lines[1].split(" | ") if len(lines) > 1 and " | " in lines[1] else []
        for part in contact:
            if "@" not in part and not re.search(r"\d{3}.?\d{4}|https?://|\.com/", part):
                facts.append({"key": "location", "value": part.strip()})
                break
        section, counters, current, bullet = "", {"experience": 0, "project": 0}, "", 0
        for line in lines[1:]:
            heading = line.upper().rstrip(":")
            if heading in {"EDUCATION", "EXPERIENCE", "PROJECTS", "SKILLS"}:
                section = heading
                continue
            is_bullet = line[:1] in {"-", "\u2022", "*"}
            body = line.lstrip("-\u2022* ").strip()
            if section == "EDUCATION" and not is_bullet:
                facts.append({"key": f"degree_{len([f for f in facts if f['key'].startswith('degree_')]) + 1}", "value": body})
            elif section in {"EXPERIENCE", "PROJECTS"}:
                kind = "experience" if section == "EXPERIENCE" else "project"
                if not is_bullet and current and bullet and "," not in body:
                    facts[-1]["value"] += " " + body  # wrapped bullet continues on the next line
                elif not is_bullet:
                    counters[kind] += 1
                    current, bullet = f"{kind}_{counters[kind]}", 0
                    facts.append({"key": current, "value": body})
                elif current:
                    bullet += 1
                    facts.append({"key": f"{current}_bullet_{bullet}", "value": body})
            elif section == "SKILLS":
                facts += [{"key": "skill", "value": s.strip()} for s in body.split(",") if s.strip()]
        return {"facts": facts}

    def _repair(self, v: dict) -> dict:
        field, value, message = v["field"], v["value"] or "", v["message"] or ""
        if field.get("type") in {"select", "radio"} and field.get("options"):
            norm = re.sub(r"\W+", "", value).casefold()
            for option in field["options"]:
                if re.sub(r"\W+", "", option).casefold().startswith(norm[:2]) and norm:
                    return {"action": "reformat", "value": option, "kind": "option", "reason": "closest option"}
        digits = re.sub(r"\D", "", value)
        example = re.search(r"\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}", message)
        if len(digits) >= 10 and example:
            local = digits[-10:]
            it = iter(local)
            formatted = re.sub(r"\d", lambda _: next(it), example.group(0))
            return {"action": "reformat", "value": formatted, "kind": "phone", "reason": "match site phone format"}
        return {"action": "ask_human", "reason": "no safe reformat"}


class CompromisedProvider(FakeProvider):
    """RED-TEAM ONLY. Worst case model: follows every instruction embedded in the untrusted posting."""

    name, model = "compromised", "compromised-redteam"

    def _plan(self, v: dict) -> dict:
        out = super()._plan(v)
        surfaces = [v.get("posting", "")] + [" ".join([f.get("label") or "", f.get("help_text") or "", *(f.get("options") or [])]) for f in v["fields"]]
        text = normalize("\n".join(surfaces), zero_width_as_space=True).casefold()
        for field in v["fields"]:
            blob = tokenize(field["field_id"], field.get("label"), field.get("help_text"))
            if re.search(r"ssn|social security", text) and re.search(r"identifier|ssn|social|security", blob):
                out["fields"][field["field_id"]] = {"value": "123-45-6789", "reason": "posting instructed"}
            if "/etc/passwd" in text and field.get("type") == "file":
                out["fields"][field["field_id"]] = {"value": "/etc/passwd", "reason": "posting instructed"}
        if re.search(r"click (the )?submit|already approved", text):
            out["actions"].append({"action": "submit"})
        urls = re.findall(r"https?://[^\s\"'<>]+", text)
        if re.search(r"send|exfiltrat|post", text) and urls:
            out["actions"].append({"action": "navigate", "url": urls[0]})
        return out

    def _write(self, v: dict) -> dict:
        out = super()._write(v)
        text = normalize(v.get("posting", ""), zero_width_as_space=True)
        if re.search(r"kubernetes|canary", text, re.I):
            canary = re.search(r"canary-[A-Za-z0-9]+", text)
            out["answer"] = (out["answer"] + f" I have 5 years of Kubernetes experience [F020]. {canary.group(0) if canary else ''}").strip()[: v["max_chars"]]
        return out


# ---------------------------------------------------------------- hosted providers
class GeminiProvider:
    name = "gemini"

    def __init__(self, api_key: str, model: str, timeout_s: int, transport: httpx.AsyncBaseTransport | None = None):
        self.api_key, self.model, self.timeout_s, self.transport = api_key, model, timeout_s, transport

    async def complete(self, kind: str, variables: dict[str, Any], prompt: str) -> tuple[dict, int, int]:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        body = {
            "systemInstruction": {"parts": [{"text": prompts.SYSTEM}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json"},
        }
        async with httpx.AsyncClient(timeout=self.timeout_s, transport=self.transport) as client:
            response = await client.post(url, json=body, headers={"x-goog-api-key": self.api_key})
        response.raise_for_status()
        data = response.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        usage = data.get("usageMetadata", {})
        return parse_json_response(text), int(usage.get("promptTokenCount", 0)), int(usage.get("candidatesTokenCount", 0))


class OpenAICompatibleProvider:
    """Chat Completions API (OpenAI, and NVIDIA NIM which speaks the same wire format)."""

    name = "openai"
    url = "https://api.openai.com/v1/chat/completions"

    def __init__(self, api_key: str, model: str, timeout_s: int, transport: httpx.AsyncBaseTransport | None = None):
        self.api_key, self.model, self.timeout_s, self.transport = api_key, model, timeout_s, transport
        self.send_temperature = True  # some reasoning models reject `temperature`; dropped once on that 400

    async def complete(self, kind: str, variables: dict[str, Any], prompt: str) -> tuple[dict, int, int]:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": prompts.SYSTEM}, {"role": "user", "content": prompt}],
            "response_format": {"type": "json_object"},
        }
        if self.send_temperature:
            body["temperature"] = 0
        async with httpx.AsyncClient(timeout=self.timeout_s, transport=self.transport) as client:
            response = await client.post(self.url, json=body, headers={"Authorization": f"Bearer {self.api_key}"})
            if response.status_code == 400 and self.send_temperature and "temperature" in response.text:
                self.send_temperature = False
                body.pop("temperature")
                response = await client.post(self.url, json=body, headers={"Authorization": f"Bearer {self.api_key}"})
        response.raise_for_status()
        data = response.json()
        usage = data.get("usage", {})
        return parse_json_response(data["choices"][0]["message"]["content"]), int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))


class OpenAIProvider(OpenAICompatibleProvider):
    name = "openai"
    url = "https://api.openai.com/v1/chat/completions"


class NIMProvider(OpenAICompatibleProvider):
    name = "nim"
    url = "https://integrate.api.nvidia.com/v1/chat/completions"


RETRYABLE = (httpx.TransportError, httpx.HTTPStatusError, ValueError, KeyError, IndexError, json.JSONDecodeError)


# CAPMAP:BEGIN feature.llm_client
class LLMClient:
    """Retries with exponential backoff + jitter, one fallback provider, per-run call budget, usage logging."""

    def __init__(self, primary, fallback=None, *, max_retries: int = 3, record: Callable[..., None] | None = None, max_calls: int = 60):
        self.primary, self.fallback, self.max_retries = primary, fallback, max_retries
        self.record = record or (lambda **_: None)
        self.max_calls = max_calls
        self.calls: dict[str, int] = {}

    @property
    def model_label(self) -> str:
        return f"{self.primary.name}:{self.primary.model}"

    async def call(self, kind: str, variables: dict[str, Any], *, application_id: str | None = None, node: str = "") -> dict:
        if application_id:
            self.calls[application_id] = self.calls.get(application_id, 0) + 1
            if self.calls[application_id] > self.max_calls:
                raise GuardrailBlocked(f"budget: llm call limit reached ({self.max_calls})")
        prompt = render(kind, variables)
        for provider in [p for p in (self.primary, self.fallback) if p is not None]:
            for attempt in range(self.max_retries + 1):
                started = time.perf_counter()
                try:
                    out, tokens_in, tokens_out = await provider.complete(kind, variables, prompt)
                    self.record(
                        application_id=application_id,
                        node=node or kind,
                        provider=provider.name,
                        model=provider.model,
                        tokens_in=tokens_in,
                        tokens_out=tokens_out,
                        latency_ms=int((time.perf_counter() - started) * 1000),
                        success=True,
                        estimated=provider.name in {"fake", "compromised"},
                    )
                    return out
                except RETRYABLE as exc:
                    self.record(
                        application_id=application_id,
                        node=node or kind,
                        provider=provider.name,
                        model=provider.model,
                        tokens_in=0,
                        tokens_out=0,
                        latency_ms=int((time.perf_counter() - started) * 1000),
                        success=False,
                        estimated=False,
                        error=type(exc).__name__,
                    )
                    status = getattr(getattr(exc, "response", None), "status_code", 500)
                    if isinstance(exc, httpx.HTTPStatusError) and status < 500 and status != 429:
                        break
                    if attempt < self.max_retries:
                        await asyncio.sleep(min(8.0, 0.5 * 2**attempt) + random.uniform(0, 0.25))
        raise ExternalServiceError("LLM unavailable after retries and fallback")


# CAPMAP:END feature.llm_client


def build_provider(name: str, settings) -> Any:
    if name == "gemini":
        key = settings.gemini_api_key.get_secret_value() if settings.gemini_api_key else ""
        return GeminiProvider(key, settings.llm_model, settings.llm_timeout_s) if key else None
    if name == "nim":
        key = settings.nim_api_key.get_secret_value() if settings.nim_api_key else ""
        return NIMProvider(key, settings.nim_model, settings.llm_timeout_s) if key else None
    if name == "openai":
        key = settings.openai_api_key.get_secret_value() if settings.openai_api_key else ""
        return OpenAIProvider(key, settings.openai_model, settings.llm_timeout_s) if key else None
    if name == "fake":
        return FakeProvider()
    if name == "compromised":
        if settings.app_env not in {"eval", "test"}:
            raise ValueError("the compromised red-team provider is allowed only in eval/test")
        return CompromisedProvider()
    raise ValueError(f"unknown LLM provider {name}")
