"""The agent loop: fetch a posting, decide APPLY / SKIP / ASK, show the sentence it relied on.

Version 1 is the plain version (no fixes). Each fix is a switch, so the same postings can be
run with and without it and the traces compared.
"""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass, field

from . import evidence, postings, tracing
from .llm import BrokenToolCall, Client, LLMError, Usage

FIXES = ("scan", "gate", "rules", "pin")
FETCH_CAP = 6000  # characters of posting text; the free tier allows 8,000 tokens a minute
HEAD_WITH_SCAN = 1500
MAX_STEPS = 6
VERDICTS = ("APPLY", "SKIP", "ASK")

SYSTEM = """You screen job postings for a student on an F-1 visa in the US. The student can work an \
internship on CPT, is not a US citizen or green card holder, and will need visa sponsorship for \
full-time work later.
Verdicts:
APPLY - the posting says F-1, CPT or OPT students are accepted, or that the employer sponsors visas.
SKIP - the posting restricts the role to US citizens, permanent residents or "US persons" \
(ITAR, export control, clearance).
ASK - everything else: the posting is silent, vague, conditional, or only says it will not sponsor.
First call fetch_posting. Then call submit_verdict exactly once. The quote must be copied word for \
word from the posting; use an empty string if the posting says nothing about this."""

_FETCH = {"type": "function", "function": {
    "name": "fetch_posting",
    "description": "Get the text of a job posting from its URL.",
    "parameters": {"type": "object", "required": ["url"], "properties": {
        "url": {"type": "string"}}}}}


def _submit_tool(fixes: frozenset[str]) -> dict:
    if "rules" in fixes:
        first = ("clause", {"type": "string", "enum": list(evidence.CLAUSE_VERDICT),
                            "description": "What the posting says about who may work there."})
    else:
        first = ("verdict", {"type": "string", "enum": list(VERDICTS)})
    return {"type": "function", "function": {
        "name": "submit_verdict",
        "description": "Give the final answer.",
        "parameters": {"type": "object", "required": [first[0], "quote", "reason"], "properties": {
            first[0]: first[1],
            "quote": {"type": "string", "description": "Exact sentence from the posting, or empty."},
            "reason": {"type": "string", "description": "One short sentence."}}}}}


FORCED_ASK = ("The model could not point to a sentence in the posting that supports its answer, "
              "so ask the recruiter.")


class PostingUnavailable(postings.PostingError):
    """The link the user gave could not be loaded."""


@dataclass
class Result:
    url: str
    conversation_id: str
    verdict: str | None = None
    quote: str = ""
    reason: str = ""
    quote_verified: bool = False
    error: str | None = None
    title: str = ""
    company: str = ""
    chars_total: int = 0
    chars_sent: int = 0
    clause_reached_model: bool | None = None
    gate_rejections: int = 0
    url_repairs: int = 0
    tool_errors: int = 0
    unavailable: bool = False  # the posting itself could not be loaded: no answer was possible
    steps: int = 0
    seconds: float = 0.0
    trace_id: str = ""
    usage: dict = field(default_factory=dict)
    history: list = field(default_factory=list, repr=False)


def _same_posting(typed, given: str) -> bool:
    """Do two links name the same posting? Board and job id are compared, exactly as typed."""
    if typed == given:
        return True
    try:
        return postings.parse_url(str(typed)) == postings.parse_url(given)
    except postings.PostingError:
        return False


class Agent:
    def __init__(self, client: Client | None = None, fixes=(), loader=postings.load):
        unknown = set(fixes) - set(FIXES)
        if unknown:
            raise ValueError(f"unknown fixes: {sorted(unknown)}")
        self.client = client or Client()
        self.fixes = frozenset(fixes)
        self.loader = loader

    @property
    def variant(self) -> str:
        return "+".join(f for f in FIXES if f in self.fixes) or "baseline"

    # tools -----------------------------------------------------------------------------------
    def _fetch(self, args: dict, result: Result, state: dict) -> str:
        posting = self.loader(str(args.get("url") or ""))
        state["posting"] = posting
        result.title, result.company = posting.title, posting.company
        head = f"Title: {posting.title}\nCompany: {posting.company}\nLocation: {posting.location}\n\n"
        if "scan" in self.fixes:
            found = evidence.eligibility_sentences(posting.text)
            listing = "\n".join(f"- {s}" for s in found) or "(none found)"
            body = (f"Sentences about work eligibility, searched in the FULL posting:\n{listing}\n\n"
                    f"Start of the posting:\n{posting.text[:HEAD_WITH_SCAN]}")
        else:
            body = posting.text[:FETCH_CAP]
            if len(posting.text) > FETCH_CAP:
                body += "\n[truncated]"
        result.chars_total = len(posting.text)
        result.chars_sent = len(body)
        return head + body

    def _submit(self, args: dict, result: Result, state: dict) -> str | None:
        """Accept the answer (returns None) or give the reason to send back to the model."""
        posting = state.get("posting")
        if posting is None:
            return "Call fetch_posting before submit_verdict."
        quote = str(args.get("quote") or "").strip()
        if "rules" in self.fixes:
            clause = args.get("clause")
            verdict = evidence.CLAUSE_VERDICT.get(clause) if isinstance(clause, str) else None
        else:
            verdict = args.get("verdict")
        if verdict not in VERDICTS:
            return "Invalid answer: use one of the allowed values."
        verified = evidence.quote_in(quote, posting.text)
        forced = False
        if "gate" in self.fixes:
            with tracing.span("evidence_gate", "function",
                              **{"fineprint.quote": quote, "fineprint.quote_verified": verified,
                                 "fineprint.verdict_proposed": verdict}) as s:
                if verdict != "ASK" and not verified:
                    result.gate_rejections += 1
                    s.set("fineprint.gate_rejected", True)
                    if result.gate_rejections < 2:
                        return ("Rejected: that quote is not in the posting. Copy one sentence "
                                "exactly, or answer ASK with an empty quote.")
                    verdict, quote = "ASK", ""
                    forced = True
                elif quote and not verified:
                    # An ASK needs no quote, so it is not rejected, but a sentence that is not
                    # in the posting is never shown as if it were.
                    s.set("fineprint.gate_dropped_quote", True)
                    quote = ""
        result.verdict, result.quote, result.quote_verified = verdict, quote, verified and bool(quote)
        result.reason = (FORCED_ASK if forced else str(args.get("reason") or ""))
        return None

    def _run_tool(self, call: dict, tools: dict, result: Result, state: dict) -> tuple[str, bool]:
        name = call["function"]["name"]
        raw = call["function"].get("arguments") or "{}"
        with tracing.span(f"execute_tool {name}", "gen_ai.execute_tool",
                          **{"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": name,
                             "gen_ai.tool.description": tools.get(name, {}).get("function", {})
                             .get("description"),
                             "gen_ai.tool.call.id": call["id"],
                             "gen_ai.tool.call.arguments": raw}) as s:
            done, args = False, None
            try:
                if name not in tools:
                    raise ValueError(f"unknown tool {name}")
                args = json.loads(raw)
                if not isinstance(args, dict):
                    raise ValueError("arguments must be an object")
                if name == "fetch_posting":
                    if "pin" in self.fixes and not _same_posting(args.get("url"), state["url"]):
                        # The model retypes the link and sometimes misspells it ("andurlindustries").
                        # The question is about one link, so that is the only one the tool fetches.
                        # A dropped tracking parameter or a stray space is not counted as a repair.
                        s.set("fineprint.url_from_model", str(args.get("url"))[:300])
                        s.set("fineprint.url_repaired", True)
                        result.url_repairs += 1
                        args = {**args, "url": state["url"]}
                    output = self._fetch(args, result, state)
                    s.set("fineprint.posting.chars_total", result.chars_total)
                    s.set("fineprint.posting.chars_sent", result.chars_sent)
                    if state.get("clause"):
                        result.clause_reached_model = evidence.quote_in(state["clause"], output)
                        s.set("fineprint.clause_reached_model", result.clause_reached_model)
                else:
                    rejection = self._submit(args, result, state)
                    done = rejection is None
                    output = rejection or "Recorded."
                    if rejection:
                        # A refused answer is a broken tool call too: the same query finds it.
                        s.fail("VerdictRejected", rejection)
            except (ValueError, TypeError, AttributeError, postings.PostingError) as e:
                result.tool_errors += 1
                output = f"Error: {e}"
                s.fail(type(e).__name__, str(e))
                s.set("gen_ai.tool.call.result", output)
                if (isinstance(e, postings.PostingError) and name == "fetch_posting"
                        and isinstance(args, dict)
                        and _same_posting(args.get("url"), state["url"])):
                    # The user's own link did not load (closed posting, network). Asking the
                    # model to try again cannot help, so stop here with the real reason.
                    raise PostingUnavailable(str(e)) from e
            s.set("gen_ai.tool.call.result", output)
        return output, done

    # loop ------------------------------------------------------------------------------------
    def check(self, url: str, expected: str | None = None, clause: str | None = None) -> Result:
        result = Result(url=url, conversation_id=f"fp-{uuid.uuid4().hex[:12]}")
        tracing.new_trace()
        tracing.conversation(result.conversation_id)
        usage = Usage()
        state: dict = {"clause": clause, "url": url}
        question = f"Here is a job link: {url}\nShould I apply?"
        messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": question}]
        definitions = [_FETCH, _submit_tool(self.fixes)]
        names = {t["function"]["name"]: t for t in definitions}

        with tracing.span(
            f"invoke_agent {tracing.AGENT_NAME}", "gen_ai.invoke_agent",
            **{"gen_ai.operation.name": "invoke_agent", "gen_ai.request.model": self.client.model,
               "gen_ai.input.messages": [tracing.text_message("user", question)],
               "fineprint.variant": self.variant, "fineprint.expected": expected},
        ) as root:
            result.trace_id = root.trace_id
            start = time.monotonic()
            try:
                postings.parse_url(url)  # an unsupported link is refused before any model call
                self._loop(messages, definitions, names, result, usage, state)
            except (LLMError, postings.PostingError) as e:
                result.error = str(e)
                result.unavailable = isinstance(e, postings.PostingError)
                root.fail(type(e).__name__, str(e))
            result.seconds = round(time.monotonic() - start, 2)
            if result.verdict is None and result.error is None:
                result.error = "no verdict within the step limit"
                root.fail("no_verdict", result.error)
            answer = (f"{result.verdict}: {result.reason}\nQuote: {result.quote or '(none)'}"
                      if result.verdict else f"No answer: {result.error}")
            root.set("gen_ai.output.messages", [tracing.text_message("assistant", answer)])
            root.set("fineprint.verdict", result.verdict)
            root.set("fineprint.quote_verified", result.quote_verified)
            root.set("fineprint.gate_rejections", result.gate_rejections)
            root.set("fineprint.steps", result.steps)
            root.set("fineprint.rate_limit_wait_seconds", usage.wait_seconds)
            # Time the agent itself took: on a free tier most of the wall clock is the rate limiter.
            root.set("fineprint.work_seconds", round(max(result.seconds - usage.wait_seconds, 0), 2))
            root.set("fineprint.input_tokens", usage.input_tokens)
            root.set("fineprint.clause_reached_model", result.clause_reached_model)
            if expected:
                root.set("fineprint.correct", result.verdict == expected)

        result.usage = {**asdict(usage), "cost_usd": usage.cost(self.client.model)}
        result.history = messages
        return result

    def _loop(self, messages, definitions, names, result, usage, state) -> None:
        while result.steps < MAX_STEPS:
            result.steps += 1
            try:
                reply = self.client.chat(messages, definitions, usage)
            except BrokenToolCall as e:
                messages.append({"role": "user", "content":
                                 f"Your last tool call was invalid ({str(e)[:200]}). Call the tool "
                                 "again with valid JSON arguments."})
                continue
            messages.append(reply)
            calls = reply.get("tool_calls") or []
            if not calls:
                messages.append({"role": "user", "content": "Answer by calling submit_verdict."})
                continue
            finished = False
            for call in calls:
                output, done = self._run_tool(call, names, result, state)
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": output})
                finished = finished or done
            if finished:
                return

    def ask(self, result: Result, question: str) -> str:
        """A follow-up question in the same conversation (shows up in Sentry's Conversations)."""
        tracing.conversation(result.conversation_id)
        usage = Usage()
        messages = result.history + [{"role": "user", "content": question}]
        with tracing.span(
            f"invoke_agent {tracing.AGENT_NAME}", "gen_ai.invoke_agent",
            **{"gen_ai.operation.name": "invoke_agent", "gen_ai.request.model": self.client.model,
               "gen_ai.input.messages": [tracing.text_message("user", question)],
               "fineprint.variant": self.variant},
        ) as root:
            reply = self.client.chat(messages, [], usage)
            root.set("gen_ai.output.messages",
                     [tracing.text_message("assistant", reply["content"])])
        result.history = messages + [reply]
        return reply["content"]
