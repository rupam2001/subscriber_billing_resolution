"""OpenAI-compatible adapter: OpenAI, Gemini (its OpenAI-compatible endpoint) and local LM Studio / Ollama.

Differences from Claude handled here: tool calls arrive as `tool_calls` with JSON-string arguments; there is no
is_error flag, so error results are prefixed with "ERROR:"; structured output uses response_format json_schema
(only on calls without tools, because local servers handle the two together poorly; the agent then parses JSON).
"""
import json
from functools import cached_property

import httpx
import openai

import config
from app.llm import LLMError, LLMResponse, ToolCall, Usage, price

BASE_URLS = {
    "openai": None,
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/",
    "local": config.LOCAL_LLM_BASE_URL,
}


class OpenAICompatAdapter:
    def __init__(self, provider: str) -> None:
        if provider not in BASE_URLS:
            raise LLMError(f"unknown LLM_PROVIDER {provider!r} (claude | openai | gemini | local)")
        self.provider = provider
        key = {"openai": config.OPENAI_API_KEY, "gemini": config.GEMINI_API_KEY}.get(provider) or "not-needed"
        self.client = openai.OpenAI(api_key=key, base_url=BASE_URLS[provider],
                                    max_retries=config.LLM_MAX_RETRIES, timeout=config.LLM_TIMEOUT_S)

    @cached_property
    def local_model(self) -> str:
        if config.LOCAL_LLM_MODEL != "auto":
            return config.LOCAL_LLM_MODEL
        try:   # LM Studio's own API says which model is loaded; /v1/models lists every downloaded one
            r = httpx.get(config.LOCAL_LLM_BASE_URL.rsplit("/v1", 1)[0] + "/api/v0/models", timeout=5)
            loaded = [m["id"] for m in r.json()["data"] if m.get("state") == "loaded" and m.get("type") in ("llm", "vlm")]
            if loaded:
                return loaded[0]
        except (httpx.HTTPError, KeyError, ValueError):
            pass
        try:
            ids = [m.id for m in self.client.models.list().data if "embed" not in m.id.lower()]
        except openai.APIConnectionError as e:
            raise LLMError(f"LM Studio not reachable at {config.LOCAL_LLM_BASE_URL}: start its server and load a model") from e
        if not ids:
            raise LLMError("LM Studio is running but no chat model is loaded")
        return ids[0]

    def model(self, tier: str) -> str:
        if self.provider == "local":
            return self.local_model
        return config.MODEL_FAST if tier == "fast" else config.MODEL_MAIN

    def ping(self) -> str:
        return self.model("main")

    @staticmethod
    def _messages(system: str, messages: list[dict]) -> list[dict]:
        out: list[dict] = [{"role": "system", "content": system}]
        for m in messages:
            if m["role"] == "assistant":
                msg: dict = {"role": "assistant", "content": m["content"] or None}
                if m.get("tool_calls"):
                    msg["tool_calls"] = [{"id": c.id, "type": "function",
                                          "function": {"name": c.name, "arguments": json.dumps(c.arguments)},
                                          **({"extra_content": c.extra} if c.extra else {})}
                                         for c in m["tool_calls"]]
                out.append(msg)
            elif m["role"] == "tool":
                content = ("ERROR: " + m["content"]) if m.get("is_error") else m["content"]
                out.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": content})
            else:
                out.append({"role": "user", "content": m["content"]})
        return out

    def chat(self, tier, system, messages, tools, schema, max_tokens, effort) -> LLMResponse:
        model = self.model(tier)
        kwargs: dict = {"model": model, "max_tokens": max_tokens, "messages": self._messages(system, messages)}
        if tools:
            kwargs["tools"] = [{"type": "function", "function": t} for t in tools]
        elif schema:
            kwargs["response_format"] = {"type": "json_schema",
                                         "json_schema": {"name": "output", "schema": schema, "strict": True}}
        try:
            resp = self.client.chat.completions.create(**kwargs)
        except openai.APIConnectionError as e:
            raise LLMError(f"{self.provider} LLM unreachable: {e}") from e
        except openai.APIStatusError as e:
            raise LLMError(f"{self.provider} LLM error {e.status_code}: {str(e.message)[:240]}") from e   # Google 429 bodies are several KB
        msg = resp.choices[0].message
        calls = []
        for c in msg.tool_calls or []:
            try:
                args = json.loads(c.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {"_invalid_json": c.function.arguments}
            # Gemini 3 attaches extra_content.google.thought_signature and rejects the next turn without it
            calls.append(ToolCall(c.id, c.function.name, args, (c.model_extra or {}).get("extra_content")))
        u = resp.usage
        inp, out = (u.prompt_tokens, u.completion_tokens) if u else (0, 0)
        cached = getattr(getattr(u, "prompt_tokens_details", None), "cached_tokens", 0) or 0
        return LLMResponse(text=msg.content or "", tool_calls=calls,
                           usage=Usage(inp - cached, out, cached, 0, price(model, inp - cached, out, cached)),
                           model=resp.model or model, raw=None)   # the exact version served, e.g. behind a -latest alias
