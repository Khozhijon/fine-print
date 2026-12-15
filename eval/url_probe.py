"""Which part of the answer tool's schema makes the model misspell the link in its first call?

With and without the `rules` fix, the first request differs only in submit_verdict's first field.
This probe sends that first request alone and varies the field's name, its allowed values and its
description. No posting is fetched. Usage: python eval/url_probe.py [repeats]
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
    repeats = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    client = Client(model="openai/gpt-oss-120b")
    tracing.init(environment="url-probe")
    cases = [c for f in ("cases", "heldout") for c in json.loads((ROOT / "eval" / f"{f}.json").read_text())]
    urls = {c["id"]: c["url"] for c in cases if c["id"] in IDS}
    assert len(urls) == len(IDS)
    rows = [json.loads(x) for x in OUT.read_text().splitlines()] if OUT.exists() else []
    done = {(r["schema"], r["id"], r["repeat"]) for r in rows}
    for n in range(1, repeats + 1):
        for cid, url in urls.items():
            for name, spec in SCHEMAS.items():
                if (name, cid, n) in done:
                    continue
                tracing.new_trace()
                messages = [{"role": "system", "content": SYSTEM},
                            {"role": "user", "content": f"Here is a job link: {url}\nShould I apply?"}]
                with tracing.span(f"invoke_agent {tracing.AGENT_NAME}", "gen_ai.invoke_agent",
                                  **{"gen_ai.operation.name": "invoke_agent",
                                     "gen_ai.request.model": client.model,
                                     "fineprint.probe.schema": name}) as root:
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
                with OUT.open("a") as f:
                    f.write(json.dumps(row) + "\n")
            tracing.flush()
    total, wrong = Counter(), Counter()
    for r in rows:
        total[r["schema"]] += 1
        wrong[r["schema"]] += not r["exact"]
    for name in SCHEMAS:
        print(f"{name:<26} misspelled {wrong[name]} of {total[name]}")


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    main()
