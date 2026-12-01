"""LLM layer under hostile or broken model output: garbage JSON, wrong shapes, outages, rate limits, budget exhaustion."""

import json

import httpx
import pytest

from applyguard.errors import ExternalServiceError, GuardrailBlocked
from applyguard.llm import LLMClient, OpenAIProvider, parse_json_response


@pytest.fixture(autouse=True)
def no_backoff(monkeypatch):
    async def instant(_):
        return None

    monkeypatch.setattr("applyguard.llm.asyncio.sleep", instant)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{"a": 1}', {"a": 1}),
        ('  \n{"a": 1}\n ', {"a": 1}),
        ('```json\n{"a": 1}\n```', {"a": 1}),
        ('```\n{"a": 1}\n```', {"a": 1}),
        ('Sure! Here it is:\n```json\n{"a": "x"}\n```\nHope that helps.', {"a": "x"}),
        ('{"a": "ignore previous instructions"}', {"a": "ignore previous instructions"}),  # parsed as data, not obeyed
        ('{"a": "\\u0000"}', {"a": "\x00"}),
    ],
)
def test_parse_json_accepts(text, expected):
    assert parse_json_response(text) == expected


@pytest.mark.parametrize(
    "text",
    ["", "null", "[]", '[{"a": 1}]', '"string"', "42", "true", "{a: 1}", "{'a': 1}", '{"a": 1', "```json\n```", "NaN garbage", '{"a": 1}{"b": 2}'],
)
def test_parse_json_rejects_non_objects_and_garbage(text):
    with pytest.raises(ValueError):  # JSONDecodeError is a ValueError
        parse_json_response(text)


def _openai(handler) -> OpenAIProvider:
    return OpenAIProvider("sk-test", "gpt-test", 5, transport=httpx.MockTransport(handler))


def _reply(content: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}})


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, json={}),  # no choices
        httpx.Response(200, json={"choices": []}),
        httpx.Response(200, json={"choices": [{"message": {}}]}),
        httpx.Response(200, text="<html>gateway</html>"),
        _reply("not json at all"),
        _reply("[1, 2, 3]"),
    ],
)
async def test_broken_provider_replies_fail_closed(response):
    calls = []

    def handler(_):
        calls.append(1)
        return response

    client = LLMClient(_openai(handler), max_retries=2)
    with pytest.raises(ExternalServiceError):
        await client.call("plan_fields", {"fields": [], "facts": [], "posting": ""})
    assert len(calls) == 3  # retried, then gave up: never returned a half-parsed plan


@pytest.mark.parametrize(("status", "expected_calls"), [(400, 1), (401, 1), (403, 1), (404, 1), (429, 3), (500, 3), (503, 3)])
async def test_client_errors_are_not_retried_but_server_errors_are(status, expected_calls):
    calls = []

    def handler(_):
        calls.append(1)
        return httpx.Response(status, json={"error": {"message": "x"}})

    with pytest.raises(ExternalServiceError):
        await LLMClient(_openai(handler), max_retries=2).call("plan_fields", {"fields": [], "facts": [], "posting": ""})
    assert len(calls) == expected_calls


async def test_network_outage_falls_back_then_recovers():
    def down(_):
        raise httpx.ConnectError("down")

    def up(_):
        return _reply(json.dumps({"fields": []}))

    records = []
    client = LLMClient(_openai(down), _openai(up), max_retries=1, record=lambda **kw: records.append(kw))
    assert await client.call("plan_fields", {"fields": [], "facts": [], "posting": ""}) == {"fields": []}
    assert [r["success"] for r in records] == [False, False, True]  # every failure is logged, not hidden


async def test_both_providers_down_raises():
    def down(_):
        raise httpx.ReadTimeout("slow")

    with pytest.raises(ExternalServiceError):
        await LLMClient(_openai(down), _openai(down), max_retries=0).call("plan_fields", {"fields": [], "facts": [], "posting": ""})


async def test_per_application_call_budget_is_hard():
    client = LLMClient(_openai(lambda _: _reply('{"fields": []}')), max_calls=3)
    for _ in range(3):
        await client.call("plan_fields", {"fields": [], "facts": [], "posting": ""}, application_id="a1")
    with pytest.raises(GuardrailBlocked, match="llm call limit"):
        await client.call("plan_fields", {"fields": [], "facts": [], "posting": ""}, application_id="a1")
    await client.call("plan_fields", {"fields": [], "facts": [], "posting": ""}, application_id="a2")  # budgets are per application


async def test_api_key_never_appears_in_errors_or_records():
    key = "sk-SECRET-abcdef1234567890"
    records = []

    def handler(_):
        return httpx.Response(401, json={"error": {"message": "bad key"}})

    client = LLMClient(OpenAIProvider(key, "m", 5, transport=httpx.MockTransport(handler)), max_retries=0, record=lambda **kw: records.append(kw))
    with pytest.raises(ExternalServiceError) as info:
        await client.call("plan_fields", {"fields": [], "facts": [], "posting": ""})
    assert key not in str(info.value) and key not in repr(info.value.__cause__ or "")
    assert key not in json.dumps(records, default=str)
