"""Which part of the answer tool's schema makes the model misspell the link in its first call?

With and without the `rules` fix, the first request differs only in submit_verdict's first field.
This probe sends that first request alone and varies the field's name, its allowed values and its
description. No posting is fetched. Usage: python eval/url_probe.py [repeats]

`python eval/url_probe.py all` is the check on postings that were NOT picked for failing: every
posting of both test sets, once each, with the field named `verdict`, `clause` and (as a second
new name) `category`. Same allowed values in all three. It writes url_probe_all_results.jsonl.

`python eval/url_probe.py controls` is described at `controls` below.

The result files in the repo already hold every row, and a run skips rows it finds there. So on a
fresh clone all three commands only print the stored totals and send nothing. To send the requests
yourself add `--fresh` (rows go to a separate *_fresh.jsonl). `--small` asks gpt-oss-20b instead of
gpt-oss-120b (rows go to *_20b.jsonl).
"""
import json
import os
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from fineprint import evidence, tracing  # noqa: E402
from fineprint.__main__ import load_env  # noqa: E402
from fineprint.agent import _FETCH, SYSTEM, VERDICTS, _submit_tool  # noqa: E402
from fineprint.llm import Client, LLMError, Usage  # noqa: E402

SHORT, LONG = list(VERDICTS), list(evidence.CLAUSE_VERDICT)
TEXT = "What the posting says about who may work there."
# name: (field, allowed values, description)
SCHEMAS = {
    "baseline": ("verdict", SHORT, None),
    "rules": ("clause", LONG, TEXT),
    "rules, no description": ("clause", LONG, None),
    "only the field renamed": ("clause", SHORT, None),
    "only the long values": ("verdict", LONG, None),
}
# Every posting whose link was misspelled in a test run.
IDS = ("andurilindustries-5148079007", "andurilindustries-5297134007", "andurilindustries-5269977007",
       "andurilindustries-5265097007", "andurilindustries-5261731007", "datadog-8114186")
OUT = ROOT / "eval" / "url_probe_results.jsonl"
# The unselected check: one field, three names, the same short values.
ALL_SCHEMAS = {
    "baseline": SCHEMAS["baseline"],
    "only the field renamed": SCHEMAS["only the field renamed"],
    "field renamed to category": ("category", SHORT, None),
}
ALL_OUT = ROOT / "eval" / "url_probe_all_results.jsonl"


FLAGS = {a for a in sys.argv[1:] if a.startswith("-")}
ARGS = [a for a in sys.argv[1:] if not a.startswith("-")]
MODEL = "openai/gpt-oss-20b" if "--small" in FLAGS else "openai/gpt-oss-120b"


def results_file(path: Path) -> Path:
    for flag, suffix in (("--small", "_20b"), ("--fresh", "_fresh")):
        if flag in FLAGS:
            path = path.with_name(path.stem + suffix + path.suffix)
    return path


def announce(stored: int, to_send: int) -> None:
    print(f"{stored} stored rows, {to_send} requests to send to {MODEL}.")
    if not to_send:
        print("Nothing is sent: the totals below are the stored results. Add --fresh to send them yourself.")


def tool(field, values, description):
    t = json.loads(json.dumps(_submit_tool(frozenset())))
    p = t["function"]["parameters"]
    first = {"type": "string", "enum": values, **({"description": description} if description else {})}
    p["properties"] = {field: first, **{k: v for k, v in p["properties"].items() if k != "verdict"}}
    p["required"] = [field, "quote", "reason"]
    return t


def main():
    load_env()
    assert tool(*SCHEMAS["baseline"]) == _submit_tool(frozenset())
    assert tool(*SCHEMAS["rules"]) == _submit_tool(frozenset({"rules"}))
    everything = ARGS[:1] == ["all"]
    schemas, out = (ALL_SCHEMAS, ALL_OUT) if everything else (SCHEMAS, OUT)
    out = results_file(out)
    repeats = 1 if everything else int(ARGS[0]) if ARGS else 3
    client = Client(model=MODEL)
    tracing.init(environment="url-probe")
    cases = [c for f in ("cases", "heldout") for c in json.loads((ROOT / "eval" / f"{f}.json").read_text())]
    urls = {c["id"]: c["url"] for c in cases if everything or c["id"] in IDS}
    assert everything or len(urls) == len(IDS)
    rows = [json.loads(x) for x in out.read_text().splitlines()] if out.exists() else []
    done = {(r["schema"], r["id"], r["repeat"]) for r in rows}
    announce(len(rows), sum((name, cid, n) not in done
                            for n in range(1, repeats + 1) for cid in urls for name in schemas))
    for n in range(1, repeats + 1):
        for cid, url in urls.items():
            for name, spec in schemas.items():
                if (name, cid, n) in done:
                    continue
                tracing.new_trace()
                messages = [{"role": "system", "content": SYSTEM},
                            {"role": "user", "content": f"Here is a job link: {url}\nShould I apply?"}]
                with tracing.span(f"invoke_agent {tracing.AGENT_NAME}", "gen_ai.invoke_agent",
                                  **{"gen_ai.operation.name": "invoke_agent",
                                     "gen_ai.request.model": client.model,
                                     "fineprint.probe.schema": name,
                                     "fineprint.probe.set": "all postings" if everything else "failed before",
                                     "fineprint.probe.company": cid.rsplit("-", 1)[0]}) as root:
                    try:
                        reply = client.chat(messages, [_FETCH, tool(*spec)], Usage())
                    except LLMError as e:
                        root.fail(type(e).__name__, str(e))
                        print("stopped:", e)
                        return
                    calls = [c for c in reply.get("tool_calls") or [] if c["function"]["name"] == "fetch_posting"]
                    typed = json.loads(calls[0]["function"]["arguments"]).get("url") if calls else None
                    root.set("fineprint.probe.url_exact", typed == url)
                row = {"schema": name, "id": cid, "repeat": n, "typed": typed, "exact": typed == url,
                       "trace_id": root.trace_id}
                rows.append(row)
                with out.open("a") as f:
                    f.write(json.dumps(row) + "\n")
            tracing.flush()
    total, wrong = Counter(), Counter()
    for r in rows:
        total[r["schema"]] += 1
        wrong[r["schema"]] += not r["exact"]
    for name in schemas:
        print(f"{name:<26} misspelled {wrong[name]} of {total[name]}")


CONTROLS_OUT = ROOT / "eval" / "url_probe_controls_results.jsonl"
MADE_UP = ("sterilindustries", "aprilindustries", "andurilrobotics")  # no such boards; nothing is fetched


def controls(repeats=2):
    """Is it the rename, or would any small edit do it? `python eval/url_probe.py controls`

    On the five Anduril links: the field keeps the name `verdict` and something else changes
    (another field's name, the other tool's description, one word of the prompt), next to `verdict`
    and `clause` unchanged on the same day. Then `verdict` and `clause` on three made-up company
    names, to see whether other links are misspelled too.
    """
    load_env()
    client = Client(model=MODEL)
    out = results_file(CONTROLS_OUT)
    tracing.init(environment="url-probe")
    cases = [c for f in ("cases", "heldout") for c in json.loads((ROOT / "eval" / f"{f}.json").read_text())]
    anduril = {c["id"]: c["url"] for c in cases if c["id"] in IDS and c["id"].startswith("anduril")}
    base, renamed = tool(*SCHEMAS["baseline"]), tool(*SCHEMAS["only the field renamed"])
    why = json.loads(json.dumps(base))
    props = why["function"]["parameters"]["properties"]
    why["function"]["parameters"]["properties"] = {("why" if k == "reason" else k): v for k, v in props.items()}
    why["function"]["parameters"]["required"] = ["verdict", "quote", "why"]
    fetch2 = json.loads(json.dumps(_FETCH))
    fetch2["function"]["description"] = "Download the text of a job posting, given its link."
    assert "Verdicts:" in SYSTEM
    # variant: (system prompt, fetch tool, answer tool)
    variants = {
        "verdict, nothing changed": (SYSTEM, _FETCH, base),
        "clause, nothing else changed": (SYSTEM, _FETCH, renamed),
        "verdict, reason renamed to why": (SYSTEM, _FETCH, why),
        "verdict, fetch description reworded": (SYSTEM, fetch2, base),
        "verdict, prompt says Answers": (SYSTEM.replace("Verdicts:", "Answers:"), _FETCH, base),
    }
    jobs = [(v, cid, url) for v in variants for cid, url in anduril.items()]
    jobs += [(v, f"madeup-{slug}", f"https://job-boards.greenhouse.io/{slug}/jobs/5297134007")
             for v in ("verdict, nothing changed", "clause, nothing else changed") for slug in MADE_UP]
    rows = [json.loads(x) for x in out.read_text().splitlines()] if out.exists() else []
    done = {(r["variant"], r["id"], r["repeat"]) for r in rows}
    announce(len(rows), sum((v, cid, n) not in done for n in range(1, repeats + 1) for v, cid, _ in jobs))
    for n in range(1, repeats + 1):
        for variant, cid, url in jobs:
            if (variant, cid, n) in done:
                continue
            system, fetch, submit = variants[variant]
            tracing.new_trace()
            messages = [{"role": "system", "content": system},
                        {"role": "user", "content": f"Here is a job link: {url}\nShould I apply?"}]
            with tracing.span(f"invoke_agent {tracing.AGENT_NAME}", "gen_ai.invoke_agent",
                              **{"gen_ai.operation.name": "invoke_agent", "gen_ai.request.model": client.model,
                                 "fineprint.probe.schema": variant, "fineprint.probe.set": "controls",
                                 "fineprint.probe.company": cid.rsplit("-", 1)[0 if cid[0] != "m" else 1]}) as root:
                try:
                    reply = client.chat(messages, [fetch, submit], Usage())
                except LLMError as e:
                    root.fail(type(e).__name__, str(e))
                    print("stopped:", e)
                    return
                calls = [c for c in reply.get("tool_calls") or [] if c["function"]["name"] == "fetch_posting"]
                typed = json.loads(calls[0]["function"]["arguments"]).get("url") if calls else None
                root.set("fineprint.probe.url_exact", typed == url)
            row = {"variant": variant, "id": cid, "repeat": n, "typed": typed, "exact": typed == url,
                   "trace_id": root.trace_id}
            rows.append(row)
            with out.open("a") as f:
                f.write(json.dumps(row) + "\n")
        tracing.flush()
    total, wrong = Counter(), Counter()
    for r in rows:
        key = (r["variant"], "made-up names" if r["id"].startswith("madeup") else "Anduril links")
        total[key] += 1
        wrong[key] += not r["exact"]
    for key in total:
        print(f"{key[1]:<14} {key[0]:<38} misspelled {wrong[key]} of {total[key]}")


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    if FLAGS - {"--fresh", "--small"} or ARGS[1:] or (ARGS and ARGS[0] not in ("all", "controls") and not ARGS[0].isdigit()):
        sys.exit(__doc__)
    controls() if ARGS[:1] == ["controls"] else main()
