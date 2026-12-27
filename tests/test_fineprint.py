import json

import httpx
import pytest
import sentry_sdk
from sentry_sdk.transport import Transport

from fineprint import evaluate, evidence, postings, tracing
from fineprint.agent import Agent
from fineprint.llm import Client

URL = "https://job-boards.greenhouse.io/acme/jobs/1"
CLAUSE = "Must be a U.S. Person due to export-controlled information."
POSTING = postings.Posting(
    key="acme-1", url=URL, company="Acme", title="Intern", location="US",
    text="We build things.\n" + "Filler sentence about snacks. " * 300 + "\n" + CLAUSE
    + "\nWe are an equal opportunity employer regardless of citizenship.",
)


class Capture(Transport):
    spans: list = []

    def capture_envelope(self, envelope):
        for item in envelope.items:
            if item.type == "span":
                Capture.spans += json.loads(item.payload.get_bytes())["items"]


@pytest.fixture
def spans():
    Capture.spans = []
    assert tracing.init("test", dsn="https://key@o0.ingest.sentry.io/1", transport=Capture())

    def read():
        sentry_sdk.flush()
        return [{"trace_id": s["trace_id"], "name": s["name"], "status": s["status"], "id": s["span_id"],
                 "parent": s.get("parent_span_id"),
                 **{k: v["value"] for k, v in s["attributes"].items()}} for s in Capture.spans]

    return read


def tool_call(name, args, call_id="c1"):
    return {"role": "assistant", "content": None, "tool_calls": [
        {"id": call_id, "type": "function",
         "function": {"name": name, "arguments": args if isinstance(args, str) else json.dumps(args)}}]}


def reply(message, prompt=100, completion=10):
    return httpx.Response(200, json={
        "id": "r1", "model": "openai/gpt-oss-20b",
        "choices": [{"message": message, "finish_reason": "tool_calls"}],
        "usage": {"prompt_tokens": prompt, "completion_tokens": completion}})


def make_agent(responses, fixes=()):
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return responses.pop(0)

    client = Client(api_key="k", base_url="https://api.groq.com/openai/v1",
                    model="openai/gpt-oss-20b",
                    http=httpx.Client(transport=httpx.MockTransport(handler)))
    client.sleep = lambda seconds: None
    return Agent(client, fixes=fixes, loader=lambda url: POSTING), seen


def fetch():
    return reply(tool_call("fetch_posting", {"url": URL}))


def submit(**args):
    return reply(tool_call("submit_verdict", {"reason": "because", "quote": "", **args}, "c2"))


def test_run_produces_agent_model_and_tool_spans(spans):
    agent, _ = make_agent([fetch(), submit(verdict="SKIP", quote=CLAUSE)])
    result = agent.check(URL, expected="SKIP", clause=CLAUSE)
    assert (result.verdict, result.quote_verified, result.error) == ("SKIP", True, None)
    got = spans()
    ops = [s["sentry.op"] for s in got]
    assert ops.count("gen_ai.chat") == 2 and ops.count("gen_ai.execute_tool") == 2
    root = next(s for s in got if s["sentry.op"] == "gen_ai.invoke_agent")
    assert all(s["parent"] == root["id"] for s in got if s is not root)
    assert root["fineprint.correct"] is True and root["fineprint.variant"] == "baseline"
    assert {s["gen_ai.conversation.id"] for s in got} == {result.conversation_id}
    chat = next(s for s in got if s["sentry.op"] == "gen_ai.chat")
    assert chat["gen_ai.usage.input_tokens"] == 100 and chat["gen_ai.provider.name"] == "groq"
    assert result.usage["input_tokens"] == 200 and result.usage["cost_usd"] > 0


def test_cap_hides_the_clause_and_the_trace_says_so(spans):
    agent, seen = make_agent([fetch(), submit(verdict="ASK")])
    result = agent.check(URL, expected="SKIP", clause=CLAUSE)
    assert result.clause_reached_model is False and result.chars_sent < result.chars_total
    assert CLAUSE not in seen[1]["messages"][-1]["content"]
    tool = next(s for s in spans() if s["name"] == "execute_tool fetch_posting")
    assert tool["fineprint.clause_reached_model"] is False


def test_scan_fix_finds_the_clause_and_sends_less(spans):
    agent, seen = make_agent([fetch(), submit(verdict="SKIP", quote=CLAUSE)], fixes=["scan"])
    result = agent.check(URL, expected="SKIP", clause=CLAUSE)
    assert result.clause_reached_model is True and result.chars_sent < 2500
    assert "equal opportunity" not in seen[1]["messages"][-1]["content"]


def test_gate_rejects_a_made_up_quote_then_falls_back_to_ask(spans):
    fake = "We happily accept every visa under the sun."
    agent, _ = make_agent(
        [fetch(), submit(verdict="APPLY", quote=fake), submit(verdict="APPLY", quote=fake)],
        fixes=["gate"])
    result = agent.check(URL)
    assert (result.verdict, result.quote, result.gate_rejections) == ("ASK", "", 2)
    assert [s["fineprint.gate_rejected"] for s in spans() if s["name"] == "evidence_gate"] == [True, True]


def test_rules_fix_lets_code_choose_the_verdict(spans):
    agent, seen = make_agent(
        [fetch(), submit(clause="will_not_sponsor", quote=CLAUSE)], fixes=["rules"])
    assert agent.check(URL).verdict == "ASK"
    assert "clause" in seen[0]["tools"][1]["function"]["parameters"]["required"]


def test_rate_limit_is_a_failed_span_and_a_visible_wait(spans):
    limited = httpx.Response(429, headers={"retry-after": "7"}, json={"error": {"message": "TPM"}})
    agent, _ = make_agent([limited, fetch(), submit(verdict="ASK")])
    result = agent.check(URL)
    assert result.usage["rate_limit_waits"] == 1 and result.usage["wait_seconds"] == 7
    got = spans()
    assert [s["error.type"] for s in got if s["status"] == "error"] == ["rate_limit"]
    assert any(s["name"] == "rate_limit_wait" for s in got)


def test_broken_tool_calls_are_recorded_and_recovered(spans):
    rejected = httpx.Response(400, json={"error": {
        "code": "tool_use_failed", "message": "bad call", "failed_generation": "<oops>"}})
    garbled = reply(tool_call("submit_verdict", "{not json"))
    agent, _ = make_agent([rejected, fetch(), garbled, submit(verdict="ASK")])
    result = agent.check(URL)
    assert result.verdict == "ASK" and result.tool_errors == 1
    assert result.usage["broken_tool_calls"] == 1
    failed = [s["error.type"] for s in spans() if s["status"] == "error"]
    assert sorted(failed) == ["JSONDecodeError", "tool_use_failed"]


def test_follow_up_stays_in_the_same_conversation(spans):
    agent, seen = make_agent([fetch(), submit(verdict="ASK"),
                              reply({"role": "assistant", "content": "Ask about CPT."})])
    result = agent.check(URL)
    assert agent.ask(result, "And now?") == "Ask about CPT."
    assert "tools" not in seen[-1]
    assert {s["gen_ai.conversation.id"] for s in spans()} == {result.conversation_id}


def test_step_limit_ends_a_loop(spans):
    agent, _ = make_agent([fetch() for _ in range(6)])
    result = agent.check(URL)
    assert result.verdict is None and result.steps == 6 and "step limit" in result.error


@pytest.mark.parametrize("url", [
    "http://job-boards.greenhouse.io/acme/jobs/1",
    "https://job-boards.greenhouse.io.evil.example/acme/jobs/1",
    "https://127.0.0.1/acme/jobs/1",
    "file:///etc/passwd",
    "https://job-boards.greenhouse.io/../jobs/1",
])
def test_only_the_two_job_boards_are_ever_fetched(url):
    with pytest.raises(postings.PostingError):
        postings.parse_url(url)


def test_sentence_splitting_keeps_us_abbreviations_whole():
    text = "Must be a (i) U.S. citizen or national. We have snacks."
    assert evidence.eligibility_sentences(text) == ["Must be a (i) U.S. citizen or national."]


def test_quote_matching_ignores_typography_but_not_words():
    assert evidence.quote_in("we don’t sponsor — sorry", "Note: We don't sponsor - sorry.")
    assert not evidence.quote_in("we do sponsor - sorry", "We don't sponsor - sorry.")
    assert not evidence.quote_in("sorry", "We don't sponsor - sorry.")


def test_summary_counts_the_two_kinds_of_mistake():
    row = {"usage": {}, "seconds": 1, "made_up_quote": False, "clause_reached_model": None,
           "tool_errors": 0, "gate_rejections": 0}
    rows = [{**row, "verdict": "APPLY", "expected": "SKIP", "correct": False},
            {**row, "verdict": "SKIP", "expected": "APPLY", "correct": False}]
    s = evaluate.summary(rows)
    assert (s["wrong_apply"], s["wrong_skip"], s["missed_restriction"]) == (1, 1, 1)


@pytest.mark.skipif(not postings.SNAPSHOTS.exists(), reason="posting snapshots are not shipped")
def test_every_labelled_clause_is_really_in_its_posting():
    for case in evaluate.load_cases():
        posting = postings.load(case["url"])
        if case["clause"]:
            assert evidence.quote_in(case["clause"], posting.text), case["id"]


def test_web_server_answers_and_refuses_foreign_hosts(monkeypatch):
    import threading
    from http.server import ThreadingHTTPServer

    from fineprint import web

    import socket

    try:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
    except PermissionError:
        pytest.skip("this sandbox does not allow listening on a port")
    started = {}

    class Recording(ThreadingHTTPServer):
        def __init__(self, address, handler):
            super().__init__(("127.0.0.1", 0), handler)
            started["server"] = self

    monkeypatch.setattr(web, "ThreadingHTTPServer", Recording)
    agent, _ = make_agent([fetch(), submit(verdict="SKIP", quote=CLAUSE)])
    thread = threading.Thread(target=lambda: web.serve(agent, 0), daemon=True)
    thread.start()
    for _ in range(200):
        if "server" in started or not thread.is_alive():
            break
        thread.join(0.01)
    base = f"http://127.0.0.1:{started['server'].server_address[1]}"
    try:
        with httpx.Client(trust_env=False) as c:
            assert "Fine Print" in c.get(base + "/").text
            assert c.get(base + "/", headers={"Host": "evil.example"}).status_code == 403
            assert c.post(base + "/check", content="url=x").status_code == 403
            body = c.post(base + "/check", json={"url": URL}).json()
            assert body["verdict"] == "SKIP" and body["sentences"] == [CLAUSE]
            assert c.post(base + "/ask", json={"conversation_id": "no"}).status_code == 400
    finally:
        started["server"].shutdown()


def test_every_posting_gets_its_own_trace(spans):
    agent, _ = make_agent([fetch(), submit(verdict="ASK"), fetch(), submit(verdict="ASK")])
    first, second = agent.check(URL), agent.check(URL)
    assert first.trace_id != second.trace_id
    assert {s["trace_id"] for s in spans() if s["sentry.op"] == "gen_ai.invoke_agent"} == {
        first.trace_id, second.trace_id}


def test_a_daily_limit_stops_at_once_instead_of_waiting(spans):
    daily = httpx.Response(429, headers={"retry-after": "1740"}, json={"error": {
        "message": "Rate limit reached on tokens per day (TPD): Limit 200000."}})
    agent, seen = make_agent([daily])
    result = agent.check(URL)
    assert result.verdict is None and result.error.startswith("Daily token limit reached")
    assert len(seen) == 1 and result.usage["rate_limit_waits"] == 0
    chat = [s for s in spans() if s["sentry.op"] == "gen_ai.chat"][0]
    assert chat["status"] == "error" and chat["error.type"] == "daily_limit"


def test_pin_fix_fetches_the_users_link_when_the_model_misspells_it(spans):
    typo = reply(tool_call("fetch_posting", {"url": URL.replace("acme", "acmee")}))
    agent, _ = make_agent([typo, submit(verdict="ASK")], fixes=("pin",))
    seen_urls = []
    agent.loader = lambda url: seen_urls.append(url) or POSTING
    result = agent.check(URL)
    assert seen_urls == [URL] and result.url_repairs == 1 and result.tool_errors == 0
    tool = [s for s in spans() if s["name"] == "execute_tool fetch_posting"][0]
    assert tool["fineprint.url_repaired"] is True and "acmee" in tool["fineprint.url_from_model"]


def test_spans_follow_sentrys_documented_shapes(spans):
    agent, _ = make_agent([fetch(), submit(verdict="ASK")])
    agent.check(URL)
    chats = [s for s in spans() if s["sentry.op"] == "gen_ai.chat"]
    assert chats[0]["gen_ai.response.finish_reasons"] == '["tool_calls"]'
    assert chats[0]["gen_ai.request.temperature"] == 0.0
    tool_part = json.loads(chats[1]["gen_ai.input.messages"])[-1]["parts"][0]
    assert tool_part["type"] == "tool_call_response" and tool_part["content"].startswith("Title: Intern")
    tool = next(s for s in spans() if s["name"] == "execute_tool fetch_posting")
    assert tool["gen_ai.tool.description"].startswith("Get the text")


def test_an_unsupported_link_is_refused_before_any_model_call(spans):
    agent, seen = make_agent([])
    result = agent.check("https://jobs.ashbyhq.com/acme/123")
    assert seen == [] and result.unavailable and result.error.startswith("Unsupported link")
    root = next(s for s in spans() if s["sentry.op"] == "gen_ai.invoke_agent")
    assert root["status"] == "error" and root["error.type"] == "PostingError"


def test_a_closed_posting_stops_the_run_with_the_real_reason(spans):
    agent, seen = make_agent([fetch(), fetch()])

    def closed(url):
        raise postings.PostingError("Could not load the posting (HTTPStatusError).")

    agent.loader = closed
    result = agent.check(URL)
    assert len(seen) == 1 and result.unavailable and result.tool_errors == 1
    assert "Could not load the posting" in result.error
    assert evaluate.summary([{**vars(result), "correct": False, "expected": "ASK",
                              "made_up_quote": False}])["posting_unavailable"] == 1


def test_malformed_tool_arguments_become_tool_errors_not_crashes(spans):
    null_url = reply(tool_call("fetch_posting", {"url": None}))
    listy = reply(tool_call("submit_verdict", {"clause": ["will_not_sponsor"], "quote": "", "reason": "x"}, "c2"))
    agent, _ = make_agent([null_url, fetch(), listy, submit(clause="will_not_sponsor")],
                          fixes=("rules",))
    agent.loader = lambda url: postings.parse_url(url) and POSTING
    result = agent.check(URL)
    assert result.verdict == "ASK" and result.tool_errors == 1 and result.error is None


def test_an_unreadable_reply_and_a_server_error_end_cleanly(spans):
    agent, seen = make_agent([httpx.Response(200, text="<html>gateway</html>")])
    result = agent.check(URL)
    assert result.verdict is None and "could not be read" in result.error
    agent, seen = make_agent([httpx.Response(503, text="busy"), fetch(), submit(verdict="ASK")])
    result = agent.check(URL)
    assert result.verdict == "ASK" and len(seen) == 3
    failed = [s for s in spans() if s.get("error.type") == "http_503"]
    assert len(failed) == 1


def test_check_and_web_use_the_fixes_unless_told_not_to(monkeypatch, capsys):
    from fineprint import __main__ as cli

    made = []

    class Stop(Exception):
        pass

    def fake_agent(client, fixes=(), loader=None):
        made.append(tuple(fixes))
        raise Stop

    monkeypatch.setattr(cli, "Agent", fake_agent)
    monkeypatch.setattr(cli, "load_env", lambda: None)
    for argv in (["check", URL], ["check", URL, "--baseline"], ["eval"], ["eval", "--fix", "scan"]):
        with pytest.raises(Stop):
            cli.main(argv)
    assert made == [cli.FIXES, (), (), ("scan",)]


def test_compare_keeps_long_run_names_readable(tmp_path):
    row = {"id": "a", "correct": True, "verdict": "ASK", "expected": "ASK", "made_up_quote": False,
           "clause_reached_model": None, "seconds": 1.0, "usage": {}, "tool_errors": 0,
           "gate_rejections": 0}
    names = ["scan+gate+rules+pin__gpt-oss-120b__run1", "scan+gate+rules+pin__gpt-oss-120b__heldout"]
    files = []
    for name in names:
        p = tmp_path / f"{name}.jsonl"
        p.write_text(json.dumps(row) + "\n")
        files.append(p)
    text = evaluate.compare(files)
    assert all(name in text for name in names)


def test_the_one_file_repro_sends_the_same_first_request_as_the_agent():
    import repro_typo
    from fineprint import agent as a

    assert repro_typo.SYSTEM == a.SYSTEM
    assert repro_typo.tools("verdict") == [a._FETCH, a._submit_tool(frozenset())]
    sent = repro_typo.body("verdict", URL)["messages"][1]["content"]
    assert sent == f"Here is a job link: {URL}\nShould I apply?"


def test_gate_never_shows_a_made_up_quote_even_for_ask(spans):
    agent, _ = make_agent([fetch(), submit(verdict="ASK", quote="We sponsor every visa.", reason="unclear")],
                          fixes=("gate",))
    result = agent.check(URL)
    assert (result.verdict, result.quote, result.quote_verified) == ("ASK", "", False)
    assert result.gate_rejections == 0  # an ASK is kept, only the quote is dropped


def test_a_forced_ask_does_not_keep_the_rejected_reason(spans):
    bad = dict(verdict="APPLY", quote="We sponsor every visa.", reason="The posting says CPT is accepted.")
    agent, _ = make_agent([fetch(), submit(**bad), submit(**bad)], fixes=("gate",))
    result = agent.check(URL)
    assert (result.verdict, result.quote, result.gate_rejections) == ("ASK", "", 2)
    assert "CPT is accepted" not in result.reason and "ask the recruiter" in result.reason


def test_check_and_web_never_answer_from_a_saved_copy(tmp_path, monkeypatch):
    from fineprint import postings

    (tmp_path / "airbnb-1.json").write_text(json.dumps({"title": "Saved", "content": "old text"}))
    asked = []
    monkeypatch.setattr(postings, "_get_json", lambda url: asked.append(url) or {"title": "Live", "content": "x"})
    assert postings.load("https://job-boards.greenhouse.io/airbnb/jobs/1", snapshots=tmp_path).title == "Saved"
    monkeypatch.setattr(postings, "SNAPSHOTS", tmp_path)
    assert postings.load_live("https://job-boards.greenhouse.io/airbnb/jobs/1").title == "Live" and asked


def test_pin_does_not_count_a_dropped_tracking_parameter_as_a_repair(spans):
    given = URL + "?gh_src=abc"
    agent, _ = make_agent([fetch(), submit(verdict="ASK")], fixes=("pin",))
    result = agent.check(given)
    assert result.url_repairs == 0
    tool = [s for s in spans() if s["name"] == "execute_tool fetch_posting"][0]
    assert "fineprint.url_repaired" not in tool


def test_a_refused_answer_is_a_failed_tool_span(spans):
    agent, _ = make_agent([fetch(), submit(verdict="MAYBE"), submit(verdict="ASK")])
    result = agent.check(URL)
    assert result.verdict == "ASK"
    first, second = [s for s in spans() if s["name"] == "execute_tool submit_verdict"]
    assert (first["status"], first["error.type"]) == ("error", "VerdictRejected")
    assert second["status"] == "ok" and "error.type" not in second


def test_a_closed_posting_stops_the_run_even_when_the_model_drops_a_tracking_parameter(spans):
    agent, seen = make_agent([fetch(), fetch(), fetch()], fixes=("pin",))

    def closed(url):
        raise postings.PostingError("Could not load the posting (HTTPStatusError).")

    agent.loader = closed
    result = agent.check(URL + "?gh_src=abc")
    assert len(seen) == 1 and result.unavailable


def test_the_agent_span_counts_gate_rejections(spans):
    agent, _ = make_agent([fetch(), submit(verdict="SKIP", quote="invented sentence about visas"),
                           submit(verdict="SKIP", quote="another invented sentence here")],
                          fixes=("gate",))
    result = agent.check(URL)
    root = [s for s in spans() if s["name"].startswith("invoke_agent")
            and s["trace_id"] == result.trace_id][0]
    assert root["fineprint.gate_rejections"] == result.gate_rejections == 2

