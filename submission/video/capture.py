"""Run the real agent on three postings and save what the web page would receive from /check and /ask."""
import json, os, sys
from pathlib import Path
from fineprint import evaluate, evidence, tracing
from fineprint.__main__ import load_env
from fineprint.agent import Agent, FIXES
from fineprint.llm import Client
load_env(); os.environ["LLM_MODEL"] = "openai/gpt-oss-120b"
agent = Agent(Client(), fixes=FIXES) if "fixes" in Agent.__init__.__code__.co_varnames else Agent(Client(), FIXES)
tracing.init(environment=agent.variant)
out = {}
for cid in sys.argv[1:]:
    case = evaluate.load_cases([cid])[0]
    r = agent.check(case["url"])
    found = evidence.eligibility_sentences(agent.loader(case["url"]).text) if r.verdict else []
    d = {k: getattr(r, k) for k in ("conversation_id","title","company","verdict","reason","quote","quote_verified",
         "error","seconds","usage","chars_total","chars_sent","trace_id")}
    d.update(sentences=found, trace_url="", url=case["url"], expected=case.get("expected") or case.get("label"))
    if r.verdict == "ASK":
        d["question"] = "What exactly should I ask the recruiter, in two short questions?"
        d["answer"] = agent.ask(r, d["question"])
    out[cid] = d
    print(cid, d["expected"], d["verdict"], "|", d["quote"][:90], "|", d["seconds"], "s", d["usage"]["input_tokens"], d["chars_sent"], d["chars_total"])
    print(d.get("answer", ""))
tracing.flush()
Path("submission/video/work/results.json").write_text(json.dumps(out, indent=1))
