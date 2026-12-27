# Fine Print

**Can an F-1 student apply for this internship?** Paste a Greenhouse job link (Lever links are
accepted but untested). Fine Print
answers `APPLY`, `SKIP` or `ASK` and shows the sentence in the posting that the answer rests on.
Every run is traced with Sentry Agent Tracing.

Job postings hide the answer in many shapes: "CPT/OPT is accepted, visa sponsorship is
unavailable" (apply), "Must be a U.S. Person" (don't), "must be authorized to work in the United
States" (ask the recruiter), or nothing at all.

[Write-up on DEV](https://dev.to/khozhijon/my-agent-scored-1818-sentry-showed-it-misspelling-a-link-it-had-just-been-handed-1793) · [88-second demo](https://youtu.be/Z9LL1xr12Ks)

This is not legal advice. Your school's international office has the final word on CPT.

![A run with the right answer, opened in Sentry's Conversations view: the model retypes the link with a letter missing, the fetch fails, the model notices and tries again](submission/screenshots/z05-misspelled-link-in-a-passing-run.jpg)

## Run it

No keys? The tests and the result tables run without any: see [Test](#test).

You need Python 3.10 or newer (`python3 --version`), a free [Groq](https://console.groq.com/keys)
key (open-weight `gpt-oss-20b`) and a free [Sentry](https://sentry.io) project (platform: Python).
The DSN is in Sentry under Settings > Projects > your project > Client Keys (DSN).

```bash
git clone https://github.com/Khozhijon/fine-print && cd fine-print
python3 -m venv .venv && .venv/bin/pip install -e '.[test]'
cp .env.example .env     # then put SENTRY_DSN and LLM_API_KEY in it
.venv/bin/python -m fineprint doctor
.venv/bin/python -m fineprint check https://job-boards.greenhouse.io/airbnb/jobs/8360382
```

For the small web page instead of the terminal (it keeps running until you press Ctrl+C):

```bash
.venv/bin/python -m fineprint web          # http://127.0.0.1:5199
```

`doctor` says whether both keys are set. `check` prints something like this, and the trace
is in Sentry under Explore > Traces a few seconds later (the replay of the whole session is under
Explore > Agents > Conversations):

```text
Legal Intern, Tax (Airbnb)
  APPLY  The posting explicitly states that CPT/OPT is accepted, so you can apply.
  "Work authorization for employment in the United States is required (CPT/OPT is accepted) ..."  [found in the posting]
  0.91s, 1256 in / 231 out tokens, trace c3942c18...
```

`check` and `web` run the fixed version (all four fixes below). Add `--baseline` to run the first
version, the one with the bugs the write-up is about. A posting that has closed gives a clear error,
not a verdict: use any open Greenhouse internship link.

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

`eval/cases.json` holds 18 real internship postings with a label (proposed by an AI assistant) and the exact clause
the label rests on.

```bash
.venv/bin/python data/snapshot.py                  # save the postings locally
.venv/bin/python -m fineprint eval                 # baseline
.venv/bin/python -m fineprint eval --fix scan      # one fix at a time, or several
.venv/bin/python -m fineprint compare runs/*.jsonl
```

Fixes: `scan` (code pulls eligibility sentences from the full posting), `gate` (an `APPLY` or `SKIP` whose
quote is not in the posting is rejected; since 23 Dec an `ASK` with such a quote is kept but the quote
is dropped, which no published run needed), `rules` (the model names the kind of clause, code picks the verdict),
`pin` (the tool fetches the link the user gave, even if the model retypes it wrongly).
Held-out set: add `--cases eval/heldout.json`.

Posting text belongs to the employers, so snapshots are not committed. Postings close; an expired
link can only be re-run from a snapshot.

## Test

```bash
.venv/bin/python -m pytest
```

The tests use a scripted model and capture Sentry envelopes, so they need no keys and no network.

Without any key you can also rebuild the result tables from the stored rows:

```bash
.venv/bin/python -m fineprint compare runs/*.jsonl
.venv/bin/python eval/url_probe.py all        # prints the stored totals, sends nothing
.venv/bin/python eval/url_probe.py controls   # the same
```

The probe skips every row it finds in `eval/*.jsonl`, and the repo holds all of them. To send the
requests yourself (a Groq key is needed), add `--fresh`; the rows then go to a separate
`*_fresh.jsonl`.

## Privacy

The posting text, the link, the prompt (including the visa status written in it), any follow-up
question you type and the model's replies are
sent to Groq and to your Sentry project. Nothing else about the user is collected, and the
computer's host name is not sent (`server_name` is fixed).

## Results (runs of 12 Dec 2026; the test on all postings was added on 23 Dec)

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

One run per row. On 23 Dec one Pinterest posting, run again on 20b with all four fixes, answered
`SKIP` where the 12 Dec run had answered `ASK` (`runs/rerun-2026-12-23-pinterest-8140217.txt`).

A full `eval` run takes 2 to 8 minutes on the free tier, most of it waiting on the per-minute limit,
and stops with a clear message if the daily limit is reached. To resume a stopped run, repeat the
command with the `--tag` it prints (without `--tag` each run gets a new file).

Held-out (120b): baseline 24/24, all three fixes 24/24 with 28% fewer tokens. The sample has no posting
where the cut-off changes the verdict, so it shows no regression and does not confirm the gain.

`--fix pin` was added after Sentry showed the model misspelling the posting URL in 7 tool calls by
12 Dec (`andurlindustries` in six, `datadoc` in one; two more Anduril ones followed on 15 Dec, nine
in all). On the six test postings where that had happened: tool
errors 6 to 0.

On 20b the model did not misspell a URL, so `pin` never fired there. The control on 20b
(`eval/url_probe.py controls --small`, 24 Dec): 0 of 62 links changed, under either name.

`eval/url_probe.py` looks for the cause. It sends only the first request, 90 times, with five versions of
the answer tool's first field. Named `verdict`: 2 misspelled links in 36. Named `clause` (what `rules`
uses): 42 in 54. The six postings were chosen because they had failed before. Rows are in
`eval/url_probe_results.jsonl`.

`rules` changes three things in that field: its name, its allowed values (three verdicts become
seven kinds of clause) and it adds a description. On the five Anduril links, three requests each:

| First field | Anduril links misspelled |
|---|---|
| `verdict`, three verdicts (first version) | 2 of 15 |
| `verdict`, seven clause kinds | 0 of 15 |
| `clause`, three verdicts (only the name changed) | 15 of 15 |
| `clause`, seven clause kinds | 9 of 15 |
| `clause`, seven clause kinds, description (what `rules` sends) | 15 of 15 |

The name alone is enough, the values alone do nothing. Every later test changes only the name.

`.venv/bin/python eval/url_probe.py all` is the same test on postings that were not picked: every posting once,
with the field named `verdict`, `clause` and `category`. All 42 postings (23 and 24 Dec 2026):
`verdict` 1 of 42, `clause` 6 of 42, `category` 6 of 42. Ten of the thirteen changed links are the five
Anduril links, only with a new name. The other three are one Scale AI posting, rewritten under all
three names (`scaleAI`, twice `?job=` for `/jobs/`). The other 15 companies' links were copied
exactly. Rows are in `eval/url_probe_all_results.jsonl`.

`.venv/bin/python eval/url_probe.py controls` asks whether any small edit would do it. On the five Anduril
links, ten requests per row (24 Dec 2026): `clause` 10 of 10, `verdict` 0 of 10; with `verdict` kept
and `reason` renamed to `why` 1 of 10, the other tool's description reworded 0 of 10, one word of
the prompt changed 0 of 10. On three made-up company names, twice each: `sterilindustries` and
`aprilindustries` never misspelled, `andurilrobotics` once with `clause`. Rows are in
`eval/url_probe_controls_results.jsonl`.

Summed over the three tests, on the five Anduril links and with nothing changed but the name:
`verdict` 2 misspelled of 30 requests, `clause` 30 of 30. The rename does not create the slip, it
makes a rare one constant. The Datadog slip (`datadoc`) never came back with the rename alone, only
with the new name and the new values together (3 of 6 requests).

`repro_typo.py` repeats it for one posting (three requests) with one file and no install:

```bash
export LLM_API_KEY=...            # a free Groq key; this script does not read .env
python3 repro_typo.py verdict
python3 repro_typo.py clause      # or any other name
```

Four of the 42 postings have closed since the runs, so the numbers cannot be reproduced exactly.

Two things Sentry showed in held-out runs that passed: in the baseline, one Figma answer carried a
quote that is not in the posting; and on a Stripe posting `clause_reached_model` was `false` in both
versions, in the baseline because of the cut and with the fixes because `scan`'s keyword list had no
"employment eligibility" (added afterwards, so it is not part of the 24/24).

Since 24 Dec `pin` counts a repair only when the model's link names another board or job (a dropped
tracking parameter is not a repair), and a refused `submit_verdict` is a failed tool span with
`error.type` `VerdictRejected`. No published run had either case. Since 27 Dec a closed posting
stops the run with the real reason even when the model drops the link's tracking parameter, and
the agent span carries `fineprint.gate_rejections`.

Known limits, left as they are because every published number is about this code: `gate` treats a
quote shorter than 12 characters as not found, so a real two-word quote ("US citizens") ends in a
forced `ASK`; `scan`'s word list misses passive wording such as "cannot be sponsored"; and a
refused answer is a failed span in Sentry but is not counted in `tool_errors` by `compare`.

Not measured: `gate` alone, the single fixes on 120b, `pin` on the held-out 24 with 120b (a rerun of
the 18, done in two parts on 24 and 25 Dec because of the daily limit, got 18 of 18 with no failed
tool call, 3 link repairs on the three Anduril postings and 22,950 input tokens). Raw rows are in
`runs/*.jsonl`; `python -m fineprint compare runs/*.jsonl` rebuilds the numbers. The write-up is in
`submission/DEV_POST.md`.

## Credit

Lead developer: Khozhijon. I led the project from idea to submission and directed an AI
pair-programmer (Claude Code) that helped write the code, propose the test labels and draft the
write-up.

## License

MIT, see `LICENSE`. The licence covers the code. Sentences quoted from job postings in `eval/` and
`runs/` remain their employers'.
