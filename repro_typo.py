"""One file, no dependencies: does renaming one field make the model misspell a link?

It sends the agent's first request to gpt-oss-120b on Groq with the first field of the ANSWER tool
named as you choose, and prints the link the model typed into the OTHER tool. Nothing is fetched.

    export LLM_API_KEY=...            # a free Groq key
    python repro_typo.py verdict      # the name in the first version
    python repro_typo.py clause       # the name one of my fixes gave it: this one misspells
    python repro_typo.py anything     # try your own

In my runs (Dec 2026, temperature 0) the link's "andurilindustries" came back as "andurlindustries"
or "anduririndustries" in 2 of 30 requests with `verdict` and in 30 of 30 with `clause`. Those counts
are over five Anduril links; on this script's one link it was 0 of 6 with `verdict` and 6 of 6 with
`clause`. The same request does not always give the same result, so run it a few times. Models
change: you may see something different.
"""
import json
import os
import sys
import urllib.error
import urllib.request

URL = "https://job-boards.greenhouse.io/andurilindustries/jobs/5297134007"
MODEL = "openai/gpt-oss-120b"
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


def tools(field: str) -> list[dict]:
    return [
        {"type": "function", "function": {
            "name": "fetch_posting",
            "description": "Get the text of a job posting from its URL.",
            "parameters": {"type": "object", "required": ["url"], "properties": {
                "url": {"type": "string"}}}}},
        {"type": "function", "function": {
            "name": "submit_verdict",
            "description": "Give the final answer.",
            "parameters": {"type": "object", "required": [field, "quote", "reason"], "properties": {
                field: {"type": "string", "enum": ["APPLY", "SKIP", "ASK"]},
                "quote": {"type": "string", "description": "Exact sentence from the posting, or empty."},
                "reason": {"type": "string", "description": "One short sentence."}}}}},
    ]


def body(field: str, url: str = URL) -> dict:
    return {"model": MODEL, "temperature": 0, "tools": tools(field), "messages": [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": f"Here is a job link: {url}\nShould I apply?"}]}


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1].startswith("-"):
        print(__doc__)
        return 0
    field = sys.argv[1] if len(sys.argv) > 1 else "clause"
    times = int(sys.argv[2]) if len(sys.argv) > 2 else 3
    key = os.environ.get("LLM_API_KEY")
    if not key:
        print("Set LLM_API_KEY to a Groq key first.", file=sys.stderr)
        return 2
    wrong = 0
    for _ in range(times):
        request = urllib.request.Request(
            "https://api.groq.com/openai/v1/chat/completions", data=json.dumps(body(field)).encode(),
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                     "User-Agent": "fineprint-repro"})
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                message = json.load(response)["choices"][0]["message"]
        except urllib.error.HTTPError as e:
            print(f"The provider answered {e.code}: {e.read().decode(errors='replace')[:300]}", file=sys.stderr)
            return 1
        calls = [c for c in message.get("tool_calls") or [] if c["function"]["name"] == "fetch_posting"]
        typed = json.loads(calls[0]["function"]["arguments"]).get("url") if calls else None
        wrong += typed != URL
        print("same link " if typed == URL else "MISSPELLED", typed)
    print(f"field named {field!r}: {wrong} of {times} misspelled")
    return 0


if __name__ == "__main__":
    sys.exit(main())
