"""Sentry setup and the three span types Agent Tracing reads."""
from __future__ import annotations

import json
import os
from contextlib import contextmanager

import sentry_sdk
import sentry_sdk.ai

from . import __version__

AGENT_NAME = "Fine Print"
PROVIDER_BY_HOST = {
    "api.groq.com": "groq",
    "generativelanguage.googleapis.com": "gcp.gemini",
    "openrouter.ai": "openrouter",
    "localhost": "ollama",
}


def _proxy_headers() -> dict | None:
    """urllib3 (used by the Sentry SDK) ignores a user:password in the proxy URL; httpx does not."""
    import base64
    from urllib.parse import unquote, urlparse

    url = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    u = urlparse(url) if url else None
    if not u or not u.username:
        return None
    token = base64.b64encode(f"{unquote(u.username)}:{unquote(u.password or '')}".encode()).decode()
    return {"Proxy-Authorization": f"Basic {token}"}


def init(environment: str, dsn: str | None = None, transport=None) -> bool:
    """Start Sentry. Without a DSN the agent still runs, spans just go nowhere."""
    dsn = dsn or os.environ.get("SENTRY_DSN")
    if not dsn:
        return False
    sentry_sdk.init(
        dsn=dsn,
        transport=transport,
        environment=environment,
        release=f"fineprint@{__version__}",
        server_name="fineprint",  # do not send this machine's host name
        traces_sample_rate=1.0,
        data_collection={"user_info": False},
        proxy_headers=_proxy_headers(),
        debug=bool(os.environ.get("SENTRY_DEBUG")),
        # The spans below are written by hand; automatic HTTP spans would only add noise.
        default_integrations=False,
        auto_enabling_integrations=False,
    )
    return True


def _clean(attributes: dict) -> dict:
    # Span attributes only take primitives; messages and tool data travel as JSON strings.
    return {
        k: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v
        for k, v in attributes.items()
        if v is not None
    }


@contextmanager
def span(name: str, op: str, **attributes):
    attrs = _clean({"sentry.op": op, "gen_ai.agent.name": AGENT_NAME, **attributes})
    with sentry_sdk.start_span(name=name, attributes=attrs) as s:
        yield Handle(s)


class Handle:
    def __init__(self, raw):
        self.raw = raw

    def set(self, key: str, value) -> None:
        for k, v in _clean({key: value}).items():
            self.raw.set_attribute(k, v)

    def fail(self, error_type: str, message: str) -> None:
        self.raw.status = "error"
        self.set("error.type", error_type)
        self.set("sentry.status.message", message[:300])

    @property
    def trace_id(self) -> str:
        return getattr(self.raw, "trace_id", "") or ""


def new_trace() -> None:
    """One trace per posting. Without this every run in a process lands in the same trace."""
    sentry_sdk.new_trace()


def conversation(conversation_id: str) -> None:
    sentry_sdk.ai.set_conversation_id(conversation_id)


def flush() -> None:
    sentry_sdk.flush(timeout=10)


def text_message(role: str, content: str) -> dict:
    return {"role": role, "parts": [{"type": "text", "content": content}]}


def genai_messages(messages: list[dict]) -> list[dict]:
    """OpenAI chat messages -> the {role, parts} shape Sentry's Conversations view reads."""
    out = []
    names: dict[str, str] = {}
    for m in messages:
        if m["role"] == "system":
            continue
        if m["role"] == "tool":
            out.append({"role": "tool", "parts": [{
                "type": "tool_call_response", "id": m["tool_call_id"],
                "name": names.get(m["tool_call_id"], ""), "content": m["content"]}]})
            continue
        parts = []
        if m.get("content"):
            parts.append({"type": "text", "content": m["content"]})
        for call in m.get("tool_calls") or []:
            names[call["id"]] = call["function"]["name"]
            parts.append({"type": "tool_call", "id": call["id"], "name": call["function"]["name"],
                          "arguments": call["function"]["arguments"]})
        out.append({"role": m["role"], "parts": parts})
    return out
