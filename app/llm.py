"""Provider-agnostic LLM interface (TRD §6). The agent loop only sees these types, never SDK objects.

Internal messages:
    {"role": "user", "content": str}
    {"role": "assistant", "content": str, "tool_calls": [ToolCall], "raw": <provider-native message, replayed as is>}
    {"role": "tool", "tool_call_id": str, "name": str, "content": str, "is_error": bool}

Adapters: llm_claude.ClaudeAdapter (Anthropic SDK) and llm_openai.OpenAICompatAdapter (OpenAI, Gemini, LM Studio).
Retries on 429/529/503 and timeouts are done by each SDK (max_retries = LLM_MAX_RETRIES, exponential backoff with jitter).
"""
import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Literal

import config

Tier = Literal["fast", "main"]


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict
    extra: dict | None = None   # provider data to echo back, e.g. Gemini's thought_signature


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0        # cache reads
    cache_write_tokens: int = 0
    cost_usd: float = 0.0

    def add(self, o: "Usage") -> None:
        for f in ("input_tokens", "output_tokens", "cached_tokens", "cache_write_tokens", "cost_usd"):
            setattr(self, f, getattr(self, f) + getattr(o, f))

    @property
    def prompt_tokens(self) -> int:
        return self.input_tokens + self.cached_tokens + self.cache_write_tokens


@dataclass
class LLMResponse:
    text: str
    tool_calls: list[ToolCall]
    usage: Usage
    model: str
    raw: Any = None
    flags: list[str] = field(default_factory=list)


class LLMError(RuntimeError):
    """The provider failed after retries (or is not configured). Callers take their fallback path."""


class LLMRefusal(LLMError):
    """The model declined (Claude stop_reason = refusal)."""


def price(model: str, inp: int, out: int, cache_read: int = 0, cache_write: int = 0) -> float:
    p = config.PRICES.get(model)
    if not p:
        return 0.0
    return (inp * p[0] + out * p[1] + cache_read * p[2] + cache_write * p[3]) / 1_000_000


def parse_json(text: str) -> dict:
    """JSON from model text: strips <think> blocks and code fences, takes the outermost {...}."""
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in model output")
    return json.loads(text[start:end + 1])


@lru_cache
def get_adapter():
    if config.LLM_PROVIDER == "claude":
        from app.llm_claude import ClaudeAdapter
        return ClaudeAdapter()
    from app.llm_openai import OpenAICompatAdapter
    return OpenAICompatAdapter(config.LLM_PROVIDER)


def chat(tier: Tier, system: str, messages: list[dict], tools: list[dict] | None = None,
         schema: dict | None = None, max_tokens: int = 4000, effort: str | None = None) -> LLMResponse:
    """One model call. `schema` asks for JSON matching it (structured output where the provider supports it)."""
    return get_adapter().chat(tier, system, messages, tools, schema, max_tokens, effort)


def provider_info() -> dict:
    a = get_adapter()
    return {"provider": config.LLM_PROVIDER, "model_fast": a.model("fast"), "model_main": a.model("main")}
