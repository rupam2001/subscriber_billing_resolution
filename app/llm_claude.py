"""Claude adapter (Anthropic Python SDK, Messages API).

- Tools: strict JSON Schema tools; tool errors go back as tool_result with is_error = true.
- Parallel tool calls: all tool_result blocks for one assistant turn are sent in a single user message.
- Prompt caching: a cache_control breakpoint on the system prompt caches tools + system (render order tools → system).
- Structured output: output_config.format = json_schema.
- Assistant turns are replayed exactly as returned (thinking blocks included).
- Server-side refusal fallback on the main model (CLAUDE_FALLBACKS); a final refusal raises LLMRefusal.
- Retries: the SDK retries 429 / 529 / 5xx / timeouts with backoff (max_retries = LLM_MAX_RETRIES).
"""
import anthropic

import config
from app.llm import LLMError, LLMRefusal, LLMResponse, ToolCall, Usage, price

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ClaudeAdapter:
    def __init__(self) -> None:
        if not config.ANTHROPIC_API_KEY:
            raise LLMError("LLM_PROVIDER=claude but ANTHROPIC_API_KEY is not set in .env")
        self.client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY,
                                          max_retries=config.LLM_MAX_RETRIES, timeout=config.LLM_TIMEOUT_S)

    def model(self, tier: str) -> str:
        return config.MODEL_FAST if tier == "fast" else config.MODEL_MAIN

    def ping(self) -> str:
        return self.client.models.retrieve(config.MODEL_MAIN).id

    @staticmethod
    def _messages(messages: list[dict]) -> list[dict]:
        out: list[dict] = []
        for m in messages:
            if m["role"] == "assistant":
                out.append({"role": "assistant", "content": m["raw"]})
                continue
            if m["role"] == "tool":
                block = {"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": m["content"]}
                if m.get("is_error"):
                    block["is_error"] = True
            else:
                block = {"type": "text", "text": m["content"]}
            if out and out[-1]["role"] == "user":       # tool results (+ a follow-up note) share one user turn
                out[-1]["content"].append(block)
            else:
                out.append({"role": "user", "content": [block]})
        return out

    def chat(self, tier, system, messages, tools, schema, max_tokens, effort) -> LLMResponse:
        model = self.model(tier)
        kwargs: dict = {
            "model": model, "max_tokens": max_tokens,
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "messages": self._messages(messages),
        }
        if tools:
            kwargs["tools"] = [{"name": t["name"], "description": t["description"],
                                "input_schema": t["parameters"], "strict": True} for t in tools]
        output_config: dict = {}
        if effort:
            output_config["effort"] = effort
        if schema:
            output_config["format"] = {"type": "json_schema", "schema": schema}
        if output_config:
            kwargs["output_config"] = output_config
        try:
            if config.CLAUDE_FALLBACKS and "haiku" not in model:
                resp = self.client.beta.messages.create(betas=[FALLBACK_BETA], fallbacks="default", **kwargs)
            else:
                resp = self.client.messages.create(**kwargs)
        except anthropic.APIStatusError as e:
            raise LLMError(f"Claude API {e.status_code}: {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise LLMError(f"Claude API unreachable: {e}") from e

        if resp.stop_reason == "refusal":
            raise LLMRefusal(f"model declined ({getattr(resp.stop_details, 'category', None)})")
        u = resp.usage
        cache_read = u.cache_read_input_tokens or 0
        cache_write = u.cache_creation_input_tokens or 0
        usage = Usage(u.input_tokens, u.output_tokens, cache_read, cache_write,
                      price(resp.model, u.input_tokens, u.output_tokens, cache_read, cache_write))
        flags = ["fallback_model"] if any(b.type == "fallback" for b in resp.content) else []
        if resp.stop_reason == "max_tokens":
            flags.append("max_tokens")
        return LLMResponse(
            text="".join(b.text for b in resp.content if b.type == "text"),
            tool_calls=[ToolCall(b.id, b.name, dict(b.input)) for b in resp.content if b.type == "tool_use"],
            usage=usage, model=resp.model, raw=resp.content, flags=flags,
        )
