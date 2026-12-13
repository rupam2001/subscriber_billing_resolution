"""429 handling in the OpenAI-compatible adapter: wait short delays, fail fast on exhausted daily quotas."""
import httpx
import openai
import pytest

import config
from app import llm_openai
from app.llm import LLMError


def rate_limit_error(body: str, retry_after: str | None = None) -> openai.RateLimitError:
    req = httpx.Request("POST", "https://example.test/v1/chat/completions")
    resp = httpx.Response(429, request=req, headers={"retry-after": retry_after} if retry_after else {})
    return openai.RateLimitError(body, response=resp, body=body)


@pytest.mark.parametrize("body, header, expected", [
    ("quota", "7", 7.0),
    ("[{'@type': 'type.googleapis.com/google.rpc.RetryInfo', 'retryDelay': '53s'}]", None, 53.0),
    ("Please retry in 14h48m52.75s.", None, 14 * 3600 + 48 * 60 + 52.75),
    ("Please retry in 12.5s.", None, 12.5),
    ("no hint at all", None, None),
])
def test_retry_delay(body, header, expected):
    assert llm_openai.retry_delay(rate_limit_error(body, header)) == expected


class FakeCompletions:
    def __init__(self, errors):
        self.errors, self.calls = list(errors), 0

    def create(self, **kw):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        msg = type("M", (), {"content": "{}", "tool_calls": None})()
        return type("R", (), {"choices": [type("C", (), {"message": msg})()], "usage": None, "model": kw["model"]})()


def adapter_with(errors, monkeypatch):
    a = llm_openai.OpenAICompatAdapter("gemini")
    fake = FakeCompletions(errors)
    a.client = type("Client", (), {"chat": type("Chat", (), {"completions": fake})()})()
    monkeypatch.setattr(llm_openai.time, "sleep", lambda s: None)
    return a, fake


def test_waits_then_succeeds(monkeypatch):
    a, fake = adapter_with([rate_limit_error("retryDelay': '20s'"), rate_limit_error("retryDelay': '20s'")], monkeypatch)
    r = a.chat("main", "sys", [{"role": "user", "content": "hi"}], None, None, 10, "low")
    assert fake.calls == 3 and r.text == "{}"


def test_daily_quota_fails_fast(monkeypatch):
    a, fake = adapter_with([rate_limit_error("Please retry in 14h48m52s.")], monkeypatch)
    with pytest.raises(LLMError, match="quota used up"):
        a.chat("main", "sys", [{"role": "user", "content": "hi"}], None, None, 10, "low")
    assert fake.calls == 1


def test_gives_up_after_max_retries(monkeypatch):
    errs = [rate_limit_error("retryDelay': '5s'") for _ in range(config.LLM_RATE_LIMIT_RETRIES + 1)]
    a, fake = adapter_with(errs, monkeypatch)
    with pytest.raises(LLMError, match="still rate-limited"):
        a.chat("main", "sys", [{"role": "user", "content": "hi"}], None, None, 10, "low")
    assert fake.calls == config.LLM_RATE_LIMIT_RETRIES + 1


def test_retries_connection_errors(monkeypatch):
    req = httpx.Request("POST", "https://example.test/v1/chat/completions")
    a, fake = adapter_with([openai.APITimeoutError(req), openai.APIConnectionError(request=req)], monkeypatch)
    r = a.chat("main", "sys", [{"role": "user", "content": "hi"}], None, None, 10, "low")
    assert fake.calls == 3 and r.text == "{}"


def test_connection_errors_give_up(monkeypatch):
    req = httpx.Request("POST", "https://example.test/v1/chat/completions")
    a, fake = adapter_with([openai.APITimeoutError(req) for _ in range(config.LLM_MAX_RETRIES + 1)], monkeypatch)
    with pytest.raises(LLMError, match="unreachable"):
        a.chat("main", "sys", [{"role": "user", "content": "hi"}], None, None, 10, "low")


def test_retries_overloaded_503(monkeypatch):
    req = httpx.Request("POST", "https://example.test/v1/chat/completions")
    busy = openai.InternalServerError("overloaded", response=httpx.Response(503, request=req), body=None)
    a, fake = adapter_with([busy], monkeypatch)
    assert a.chat("main", "sys", [{"role": "user", "content": "hi"}], None, None, 10, "low").text == "{}"
    assert fake.calls == 2


def test_output_schema_keeps_field_named_title():
    from pydantic import BaseModel
    from app.schemas import output_schema

    class Doc(BaseModel):
        title: str
        body: str
    s = output_schema(Doc)
    assert set(s["properties"]) == {"title", "body"} and "title" not in s["properties"]["title"]
