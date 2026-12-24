"""A small OpenAI-compatible chat client where every attempt is its own Sentry span."""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from urllib.parse import urlparse

import httpx

from . import tracing

DEFAULT_BASE = "https://api.groq.com/openai/v1"
DEFAULT_MODEL = "openai/gpt-oss-20b"
# USD per million tokens (input, output). Groq list price, read on 11 Dec 2026.
PRICES = {"openai/gpt-oss-20b": (0.17, 0.36), "openai/gpt-oss-120b": (0.33, 0.71)}
DAILY_AFTER = 120.0  # a longer retry-after than this is a daily cap, not the per-minute one
DAILY_LIMIT = "Daily token limit reached"


class LLMError(Exception):
    pass


class BrokenToolCall(LLMError):
    """The provider rejected the model's tool call before it ever reached our code."""


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    model_calls: int = 0
    rate_limit_waits: int = 0
    wait_seconds: float = 0.0
    broken_tool_calls: int = 0

    def cost(self, model: str) -> float | None:
        if model not in PRICES:
            return None
        pin, pout = PRICES[model]
        return (self.input_tokens * pin + self.output_tokens * pout) / 1_000_000


@dataclass
class Client:
    api_key: str = field(default_factory=lambda: os.environ.get("LLM_API_KEY", ""))
    base_url: str = field(default_factory=lambda: os.environ.get("LLM_BASE_URL") or DEFAULT_BASE)
    model: str = field(default_factory=lambda: os.environ.get("LLM_MODEL") or DEFAULT_MODEL)
    http: httpx.Client | None = None
    sleep = staticmethod(time.sleep)
    max_waits: int = 6

    def __post_init__(self):
        self.http = self.http or httpx.Client(timeout=90)

    @property
    def provider(self) -> str:
        host = urlparse(self.base_url).hostname or ""
        return tracing.PROVIDER_BY_HOST.get(host, host)

    def chat(self, messages: list[dict], tools: list[dict], usage: Usage) -> dict:
        """Return the assistant message. Rate limits are waited out, visibly."""
        system = next((m["content"] for m in messages if m["role"] == "system"), None)
        retried = False  # one short retry for a network error or a 5xx, which are often brief
        for attempt in range(self.max_waits + 1):
            retry_after, again = None, False
            with tracing.span(
                f"chat {self.model}", "gen_ai.chat",
                **{
                    "gen_ai.operation.name": "chat",
                    "gen_ai.provider.name": self.provider,
                    "gen_ai.request.model": self.model,
                    "gen_ai.request.temperature": 0.0,
                    "gen_ai.system_instructions": [{"type": "text", "content": system}] if system else None,
                    "gen_ai.input.messages": tracing.genai_messages(messages),
                    "gen_ai.tool.definitions": [{"type": "function", **t["function"]} for t in tools] or None,
                    "fineprint.attempt": attempt + 1,
                },
            ) as s:
                body = {"model": self.model, "messages": messages, "temperature": 0}
                if tools:
                    body["tools"] = tools
                try:
                    r = self.http.post(
                        f"{self.base_url.rstrip('/')}/chat/completions",
                        json=body, headers={"Authorization": f"Bearer {self.api_key}"},
                    )
                except httpx.HTTPError as e:
                    s.fail("network", type(e).__name__)
                    if retried:
                        raise LLMError(f"Could not reach the model provider ({type(e).__name__}).") from e
                    r, again = None, True
                if r is not None:
                    s.set("http.response.status_code", r.status_code)
                    left = r.headers.get("x-ratelimit-remaining-tokens")
                    s.set("fineprint.ratelimit.tokens_left", int(float(left)) if left else None)

                if r is None:
                    pass
                elif r.status_code == 429:
                    message = _error(r).get("message", "rate limited")
                    raw = _raw_seconds(r.headers.get("retry-after"))
                    if raw > DAILY_AFTER or "per day" in message.lower():
                        # A daily cap does not clear in a minute. Waiting it out six times burnt
                        # 7,363 seconds in one run, so stop at once and say so.
                        s.fail("daily_limit", message)
                        s.set("fineprint.retry_after_seconds", raw)
                        raise LLMError(f"{DAILY_LIMIT} (retry in about {max(1, round(raw / 60))} min).")
                    retry_after = _seconds(r.headers.get("retry-after"))
                    s.fail("rate_limit", message)
                elif r.status_code >= 500 and not retried:
                    s.fail(f"http_{r.status_code}", "server error, retried once")
                    again = True
                elif r.status_code >= 400:
                    err = _error(r)
                    code = err.get("code") or f"http_{r.status_code}"
                    s.fail(code, err.get("message", r.text[:200]))
                    if code == "tool_use_failed":
                        usage.broken_tool_calls += 1
                        s.set("fineprint.failed_generation", str(err.get("failed_generation", ""))[:2000])
                        raise BrokenToolCall(err.get("message", "invalid tool call"))
                    raise LLMError(f"Model request failed: {code} (HTTP {r.status_code}).")
                else:
                    try:
                        return self._record(s, r.json(), usage)
                    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as e:
                        # HTTP 200 with a body that is not a chat completion.
                        s.fail("bad_response", type(e).__name__)
                        raise LLMError("The model provider sent a reply that could not be read.") from e

            if again:
                retried = True
                self.sleep(2.0)
                continue
            if attempt == self.max_waits:
                break
            usage.rate_limit_waits += 1
            usage.wait_seconds += retry_after
            with tracing.span("rate_limit_wait", "function", **{"fineprint.wait_seconds": retry_after}):
                self.sleep(retry_after)
        raise LLMError("Still rate limited after several waits. Try again later.")

    def _record(self, s, data: dict, usage: Usage) -> dict:
        choice = data["choices"][0]
        message = choice["message"]
        u = data.get("usage") or {}
        reasoning = (u.get("completion_tokens_details") or {}).get("reasoning_tokens", 0)
        cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
        usage.model_calls += 1
        usage.input_tokens += u.get("prompt_tokens", 0)
        usage.output_tokens += u.get("completion_tokens", 0)
        usage.reasoning_tokens += reasoning

        parts = []
        if message.get("reasoning"):
            parts.append({"type": "reasoning", "content": message["reasoning"]})
        if message.get("content"):
            parts.append({"type": "text", "content": message["content"]})
        for call in message.get("tool_calls") or []:
            parts.append({"type": "tool_call", "id": call["id"], "name": call["function"]["name"],
                          "arguments": call["function"]["arguments"]})
        s.set("gen_ai.response.model", data.get("model"))
        s.set("gen_ai.response.id", data.get("id"))
        # Sentry's docs ask for a stringified array here.
        s.set("gen_ai.response.finish_reasons",
              [choice["finish_reason"]] if choice.get("finish_reason") else None)
        s.set("gen_ai.output.messages", [{"role": "assistant", "parts": parts}])
        s.set("gen_ai.usage.input_tokens", u.get("prompt_tokens", 0))
        s.set("gen_ai.usage.output_tokens", u.get("completion_tokens", 0))
        s.set("gen_ai.usage.reasoning.output_tokens", reasoning)
        s.set("gen_ai.usage.cache_read.input_tokens", cached)

        # Only send back what the API accepts in a later turn.
        out = {"role": "assistant", "content": message.get("content") or ""}
        if message.get("tool_calls"):
            out["tool_calls"] = message["tool_calls"]
        return out


def _error(r: httpx.Response) -> dict:
    try:
        body = r.json()
        err = body.get("error") if isinstance(body, dict) else body
        return err if isinstance(err, dict) else {"message": str(err)}
    except (json.JSONDecodeError, ValueError):
        return {}


def _raw_seconds(value: str | None) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _seconds(value: str | None) -> float:
    try:
        return min(max(float(value), 1.0), 65.0)
    except (TypeError, ValueError):
        return 20.0
