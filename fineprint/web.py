"""A one-page local interface. Binds to 127.0.0.1 only."""
from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import evaluate, evidence, postings, tracing
from .agent import Agent
from .llm import LLMError

PAGE = Path(__file__).resolve().parent / "page.html"


def examples() -> list[dict]:
    wanted = ("airbnb-8360382", "andurilindustries-5297134007", "figma-6143238004")
    return [{"url": c["url"], "label": f"{c['company']}: {c['title'][:34]}"}
            for c in evaluate.load_cases(list(wanted))]


def trace_url(trace_id: str) -> str:
    base = os.environ.get("SENTRY_ORG_URL", "").rstrip("/")
    return f"{base}/explore/traces/trace/{trace_id}/" if base and trace_id else ""


def serve(agent: Agent, port: int) -> None:
    sessions: dict = {}
    lock = threading.Lock()  # one model run at a time: the free tier is small

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes, kind: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, data) -> None:
            self._send(code, json.dumps(data).encode(), "application/json")

        def _local(self) -> bool:
            # Refuse requests that reached us under another host name (DNS rebinding).
            host = (self.headers.get("Host") or "").split(":")[0]
            return host in ("127.0.0.1", "localhost")

        def do_GET(self):  # noqa: N802
            if not self._local():
                return self._json(403, {"error": "local only"})
            if self.path == "/":
                return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            if self.path == "/config":
                return self._json(200, {"model": agent.client.model, "variant": agent.variant,
                                        "examples": examples()})
            self._json(404, {"error": "not found"})

        def do_POST(self):  # noqa: N802
            if not self._local() or "application/json" not in self.headers.get("Content-Type", ""):
                return self._json(403, {"error": "local JSON requests only"})
            try:
                length = min(int(self.headers.get("Content-Length", 0)), 10_000)
                data = json.loads(self.rfile.read(length))
                with lock:
                    if self.path == "/check":
                        return self._check(str(data["url"]))
                    if self.path == "/ask":
                        result = sessions[data["conversation_id"]]
                        answer = agent.ask(result, str(data["question"])[:500])
                        return self._json(200, {"answer": answer})
                self._json(404, {"error": "not found"})
            except LLMError as e:
                self._json(502, {"error": str(e)})
            except (KeyError, ValueError, TypeError):
                self._json(400, {"error": "bad request"})
            finally:
                tracing.flush()

        def _check(self, url: str) -> None:
            result = agent.check(url)
            sessions[result.conversation_id] = result
            found = []
            if result.verdict:
                try:
                    found = evidence.eligibility_sentences(agent.loader(url).text)
                except postings.PostingError:
                    found = []
            self._json(200, {
                "conversation_id": result.conversation_id, "title": result.title,
                "company": result.company, "verdict": result.verdict, "reason": result.reason,
                "quote": result.quote, "quote_verified": result.quote_verified,
                "error": result.error, "sentences": found, "seconds": result.seconds,
                "usage": result.usage, "chars_total": result.chars_total,
                "chars_sent": result.chars_sent, "trace_id": result.trace_id,
                "trace_url": trace_url(result.trace_id),
            })

        def log_message(self, *args):
            pass

    print(f"Fine Print on http://127.0.0.1:{port}")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
