import json

import httpx
import pytest

from applyguard.llm import LLMClient, NIMProvider, OpenAIProvider


def _reply(content: dict, tokens=(12, 5)):
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(content)}}], "usage": {"prompt_tokens": tokens[0], "completion_tokens": tokens[1]}})


@pytest.mark.asyncio
async def test_openai_provider_sends_chat_completions_and_reads_usage():
    seen = []

    def handler(request: httpx.Request):
        seen.append((str(request.url), request.headers["authorization"], json.loads(request.content)))
        return _reply({"ok": True})

    p = OpenAIProvider("sk-test", "gpt-test", 5, transport=httpx.MockTransport(handler))
    out, tin, tout = await p.complete("plan", {}, "prompt")
    assert out == {"ok": True} and (tin, tout) == (12, 5)
    url, auth, body = seen[0]
    assert url == "https://api.openai.com/v1/chat/completions" and auth == "Bearer sk-test"
    assert body["model"] == "gpt-test" and body["response_format"] == {"type": "json_object"} and body["temperature"] == 0


@pytest.mark.asyncio
async def test_openai_provider_drops_temperature_when_model_rejects_it():
    bodies = []

    def handler(request: httpx.Request):
        body = json.loads(request.content)
        bodies.append(body)
        if "temperature" in body:
            return httpx.Response(400, json={"error": {"message": "Unsupported parameter: 'temperature'"}})
        return _reply({"ok": 1})

    p = OpenAIProvider("k", "reasoning-model", 5, transport=httpx.MockTransport(handler))
    assert (await p.complete("plan", {}, "x"))[0] == {"ok": 1}
    assert (await p.complete("plan", {}, "x"))[0] == {"ok": 1}
    assert len(bodies) == 3  # one rejected call, then every later call omits temperature


@pytest.mark.asyncio
async def test_nim_uses_same_wire_format_on_nvidia_host():
    urls = []
    p = NIMProvider("nvapi-x", "meta/llama", 5, transport=httpx.MockTransport(lambda r: (urls.append(str(r.url)), _reply({"a": 1}))[1]))
    assert (await p.complete("plan", {}, "x"))[0] == {"a": 1}
    assert urls == ["https://integrate.api.nvidia.com/v1/chat/completions"]


@pytest.mark.asyncio
async def test_client_falls_back_when_openai_is_down(monkeypatch):
    monkeypatch.setattr("applyguard.llm.asyncio.sleep", lambda *_: _noop())
    down = OpenAIProvider("k", "m", 5, transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    up = NIMProvider("k", "n", 5, transport=httpx.MockTransport(lambda r: _reply({"plan": []})))
    used = []
    client = LLMClient(down, up, max_retries=1, record=lambda **kw: used.append((kw["provider"], kw["success"])))
    monkeypatch.setattr("applyguard.llm.render", lambda kind, variables: "prompt")
    assert await client.call("plan", {}) == {"plan": []}
    assert used == [("openai", False), ("openai", False), ("nim", True)]


async def _noop():
    return None


def test_eval_refuses_to_silently_replace_a_keyless_live_provider(tmp_path):
    from tests.conftest import make_workflow
    from tests.fakes import DEFAULT_FIELDS, form

    with pytest.raises(RuntimeError, match="no API key"):
        make_workflow(tmp_path, form(DEFAULT_FIELDS), llm_provider="openai", openai_api_key=None, app_env="eval")
