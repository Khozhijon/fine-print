# Fine Print

**Can an F-1 student apply for this internship?** Paste a Greenhouse or Lever job link. Fine Print
answers `APPLY`, `SKIP` or `ASK` and shows the sentence in the posting that the answer rests on.
Every run is traced with Sentry Agent Tracing.

Job postings hide the answer in many shapes: "CPT/OPT is accepted, visa sponsorship is
unavailable" (apply), "Must be a U.S. Person" (don't), "must be authorized to work in the United
States" (ask the recruiter), or nothing at all.

[Write-up on DEV](https://dev.to/khozhijon/my-agent-scored-1818-sentry-showed-it-misspelling-a-link-it-had-just-been-handed-1793) · [88-second demo](https://youtu.be/Z9LL1xr12Ks)

This is not legal advice. Your school's international office has the final word on CPT.

## Run it

Python 3.10+, a free [Groq](https://console.groq.com/keys) key (open-weight `gpt-oss-20b`) and a
free [Sentry](https://sentry.io) project (platform: Python).

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[test]'
cp .env.example .env     # then put SENTRY_DSN and LLM_API_KEY in it
.venv/bin/python -m fineprint doctor
.venv/bin/python -m fineprint web          # http://127.0.0.1:5199
.venv/bin/python -m fineprint check https://job-boards.greenhouse.io/<company>/jobs/<id>
```

Any OpenAI-compatible endpoint works (`LLM_BASE_URL`, `LLM_MODEL`).

## What is in a trace

| Span | `sentry.op` | Worth looking at |
|---|---|---|
| `invoke_agent Fine Print` | `gen_ai.invoke_agent` | `fineprint.verdict`, `fineprint.expected`, `fineprint.correct`, `fineprint.variant` |
| `chat openai/gpt-oss-20b` | `gen_ai.chat` | messages, tokens (input, output, reasoning, cached), tokens left this minute |
| `execute_tool fetch_posting` | `gen_ai.execute_tool` | characters in the posting vs sent, `fineprint.clause_reached_model` |
| `execute_tool submit_verdict` | `gen_ai.execute_tool` | the arguments the model chose |
| `evidence_gate` | `function` | quotes that were not in the posting |
| `rate_limit_wait` | `function` | time lost to the free tier's tokens-per-minute limit |

All spans of one posting, follow-up questions included, share a `gen_ai.conversation.id`, so the
Conversations view replays the session. `environment` in Sentry is the variant name, so two
variants can be compared side by side.

## Evaluate

`eval/cases.json` holds 18 real internship postings with a label (proposed by an AI assistant, reviewed by the author) and the exact clause
the label rests on.

```bash
.venv/bin/python data/snapshot.py                  # save the postings locally
.venv/bin/python -m fineprint eval                 # baseline
.venv/bin/python -m fineprint eval --fix scan      # one fix at a time, or several
.venv/bin/python -m fineprint compare runs/*.jsonl
```

Fixes: `scan` (code pulls eligibility sentences from the full posting), `gate` (a quote that is not
in the posting is rejected), `rules` (the model names the kind of clause, code picks the verdict),
`pin` (the tool fetches the link the user gave, even if the model retypes it wrongly).
Held-out set: add `--cases eval/heldout.json`.

Posting text belongs to the employers, so snapshots are not committed. Postings close; an expired
link can only be re-run from a snapshot.

## Test

```bash
.venv/bin/python -m pytest
```

The tests use a scripted model and capture Sentry envelopes, so they need no keys and no network.

## Privacy

The posting text, the prompt (including the visa status written in it) and the model's replies are
sent to Groq and to your Sentry project. Nothing else about the user is collected.

## Credit

Lead developer: Khozhijon. I led the project from idea to submission and directed an AI
pair-programmer (Claude Code) that helped write the code, which I reviewed and tested.

## Results (12 Dec 2026)

18 labelled Greenhouse postings (`eval/cases.json`) plus 24 held-out ones (`eval/heldout.json`, seeded
random sample, labelled before any run). Models: `gpt-oss-20b` and `gpt-oss-120b` on Groq's free tier.

| Version (18 postings) | Model | Correct | Clause never reached model | Input tokens |
|---|---|---|---|---|
| baseline (2 runs) | 20b | 16, 15 | 2 | 67.5K, 65.9K |
| `--fix rules` | 20b | 15 | 2 | 60.0K |
| `--fix scan` | 20b | 15 | 0 | 21.0K |
| `--fix scan --fix rules --fix gate --fix pin` | 20b | 18 | 0 | 23.0K |
| baseline | 120b | 16 | 2 | 55.0K |
| `--fix scan --fix rules --fix gate` | 120b | 18 | 0 | 24.6K |

Held-out (120b): baseline 24/24, all three fixes 24/24 with 28% fewer tokens. The sample has no posting
where the cut-off changes the verdict, so it shows no regression and does not confirm the gain.

`--fix pin` was added after Sentry showed the model misspelling the posting URL (`andurlindustries`)
in 7 tool calls. On the six test postings where that had happened: tool errors 6 to 0.

On 20b the model did not misspell a URL, so `pin` never fired there.

`eval/url_probe.py` looks for the cause. It sends only the first request, 90 times, with five versions of
the answer tool's first field. Named `verdict`: 2 misspelled links in 36. Named `clause` (what `rules`
uses): 42 in 54. The six postings were chosen because they had failed before. Rows are in
`eval/url_probe_results.jsonl`.

Not measured: `gate` alone, the single fixes on 120b, `pin` on the full sets with 120b. Raw rows are in
`runs/*.jsonl`; `python -m fineprint compare runs/*.jsonl` rebuilds the numbers. The write-up is in
`submission/DEV_POST.md`.
