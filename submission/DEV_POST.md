---
title: "My agent scored 18/18. Sentry showed it misspelling a link it had just been handed."
published: true
tags: devchallenge, sentrychallenge, ai, python
---

*This is a submission for the [Sentry Agent Tracing Challenge](https://dev.to/challenges/sentry-2026-12-02)*

## What I Built

**Fine Print** is a small agent. You give it a link to a job posting, and it tells an international
student whether to apply: `APPLY`, `SKIP` or `ASK`, with the sentence from the posting that the
answer rests on. I am one: on an F-1 visa, whether I may apply often hangs on one sentence in the
posting. It has two tools: `fetch_posting(url)` returns the posting's text, and
`submit_verdict(...)` records the answer. A normal run is two requests to the model: in the first it asks
to fetch the posting, in the second it answers.

I built a first version, found its bugs in Sentry, and fixed them. One fix renamed the first field
of `submit_verdict` from `verdict` to `clause`. The fixed version got all 18 of my development
postings right. Then I opened a run of one of those postings in Sentry's Conversations view and saw
a red tool call. The model had been handed a link and had typed it back with a letter missing.

![Sentry Conversation of a run with the right answer: fetch_posting fails on a misspelled link, the model writes that it typed andurlindustries, tries again and answers](https://raw.githubusercontent.com/Khozhijon/fine-print/main/submission/screenshots/z05-misspelled-link-in-a-passing-run.jpg)

The model noticed, retried and answered correctly, so no accuracy score would ever show this. The
first version had not had one failed tool call in its full runs on this model. Between the two
versions the first request differs in one field, in the schema of the tool the model was *not*
calling yet. My fix had given that field a new name, new allowed values and a description:

```diff
  fetch_posting(url)
  submit_verdict(
-   verdict: "APPLY" | "SKIP" | "ASK",
+   clause:  one of seven kinds of clause, with a description,
    quote, reason)
```

So I sent that first request alone and took the change apart (`gpt-oss-120b`, temperature 0). The
new values under the old name did nothing: 0 of 15 on Anduril's links. The new name with the old
values was enough: 15 of 15. Every test from here on changes only the name. The link in the
screenshot belongs to Anduril, and my 42 postings hold five Anduril links. Over three tests (the
same five links asked six times per name, not 30 different links):

| First field of `submit_verdict` | Anduril link misspelled in `fetch_posting` |
|---|---|
| `verdict` | 2 of 30 requests |
| `clause` | 30 of 30 requests |

The rename did not create the slip. It turned a rare one into one that happens every time. A second
new name, `category`, did the same. Three unrelated edits with the old name kept did not (1, 0 and
0 of 10). On my other 37 postings, from 16 companies, the rename changed nothing.

It is a narrow bug: one model, one company's name, and I do not know why. But I would never have
looked at a tool schema at all without a failed span inside a run that had passed.

**Four things you can take from this post:**

1. Search your traces for failed tool calls and group them by version. In Sentry: Explore > Traces,
   then in "Group By" pick whatever tells your versions apart (I used `environment`). If a tool fails more often in one version,
   compare the tool schemas of the two versions, not only the prompts.

   ```text
   span.op:gen_ai.execute_tool has:error.type
   ```

   (My code sets `error.type` on a failed tool span. If yours does not, filter on the span status.)
2. In your test runs, where you know which text decides the answer, put an attribute on the tool
   span that says whether that text was in the tool's output. Mine is
   `fineprint.clause_reached_model`.
3. Open one Conversation of a run that *passed*.
4. Do not let the model retype what your code already holds, such as a link or an id. Pass it in
   code, and record what the model typed.

**Do your tool errors differ between versions?** Run the query and tell me what you find in the
comments.

### What the agent is for

I am an international student on an F-1 visa. Whether I can apply for an internship often hangs on
one sentence in the posting. "CPT/OPT is accepted" means yes (CPT and OPT are the work permissions
a student gets through the school). "Must be a U.S. Person" means no. "Must be authorized to work in
the United States" means I have to ask.

```text
$ python -m fineprint check https://job-boards.greenhouse.io/airbnb/jobs/8360382

Legal Intern, Tax (Airbnb)
  APPLY  The posting explicitly states that CPT/OPT is
         accepted, so you can apply.
  "Work authorization for employment in the United States
   is required (CPT/OPT is accepted) - visa sponsorship
   and relocation is unavailable"  [found in the posting]
```

It is not legal advice. CPT needs authorization from your school's international office before you
start work, whatever a posting says.

It runs open-weight models on Groq's free tier: `gpt-oss-20b` (the small model) and `gpt-oss-120b`
(the larger one), in a plain Python loop with no agent framework. I tested on 42 real postings from
17 companies: 18 that I developed on, and 24 more that I drew at random and ran once at the end.

The four fixes, by the names I use below:

| Fix | What it does |
|---|---|
| `scan` | code finds the eligibility sentences in the full text and puts them first |
| `rules` | the model names the kind of clause, code picks the verdict. This is the fix that renamed the field |
| `gate` | an `APPLY` or `SKIP` whose quote is not in the posting word for word is rejected |
| `pin` | the tool fetches the link the user gave, not the one the model typed |

## Demo

{% youtube Z9LL1xr12Ks %}

*88 seconds, recorded on 15 Dec. The answers and the Sentry screens are from real runs. The narration
is a synthetic voice. The video is older than the tests in this post: it says seven failed calls,
which was the count on 12 Dec, and it does not show the rename test. Its "55% fewer input tokens"
is for the 18 development postings; on the unseen ones it was 28%.*

## Code

https://github.com/Khozhijon/fine-print

The rename test on one Anduril link, three requests per name. One file, no install, a free Groq key:

```bash
export LLM_API_KEY=...
python3 repro_typo.py verdict
python3 repro_typo.py clause
```

## How I Traced My Agent with Sentry

Python, `sentry-sdk` 3.1, with the automatic integrations switched off. Every span is written by
hand to Sentry's `gen_ai` conventions. A trace is one run of the agent on one posting. A span is one
step inside it:

| Span | What I look at |
|---|---|
| `gen_ai.invoke_agent` | the verdict; in test runs also the expected verdict and whether it matched |
| `gen_ai.chat` | messages and tokens. A rate-limit reply (429) is its own failed span |
| `gen_ai.execute_tool` | arguments, result, and the attributes set below |
| `rate_limit_wait` | time lost to the free tier, so it is never mistaken for a slow model |

The tool span, shortened from `fineprint/agent.py`:

```python
with tracing.span(f"execute_tool {name}", "gen_ai.execute_tool", **{
        "gen_ai.operation.name": "execute_tool",
        "gen_ai.tool.name": name,
        "gen_ai.tool.call.arguments": raw}) as s:
    try:
        if "pin" in self.fixes and not _same_posting(args.get("url"), state["url"]):
            s.set("fineprint.url_from_model", args.get("url"))
            s.set("fineprint.url_repaired", True)
            args = {**args, "url": state["url"]}
        output = self._fetch(args, result, state)
        s.set("fineprint.posting.chars_total", result.chars_total)
        s.set("fineprint.posting.chars_sent", result.chars_sent)
        # test runs only: this needs a labelled clause
        s.set("fineprint.clause_reached_model",
              evidence.quote_in(state["clause"], output))
    except postings.PostingError as e:
        s.fail(type(e).__name__, str(e))   # sets error.type and the span status
```

Three choices did most of the work. **The version is the Sentry environment**, so `baseline` (the
first version) and `scan+gate+rules` can be compared in any view. **The label travels with the
trace**: in test runs the agent span carries `fineprint.expected` and `fineprint.correct`, so a
wrong answer is one click from its waterfall. And there is **one conversation id per posting**,
follow-up included, so Conversations replays the session.

## What the Traces Showed

### How it performs

The 18 development postings on the larger model:

| | First version | `scan` + `rules` + `gate` |
|---|---|---|
| Correct | 16 | 18 |
| Failed tool calls | 0 | 3 |
| Input tokens | 54,979 | 24,576 |
| Cost at list price | $0.022 | $0.013 |
| Waiting on rate limits | 330 s | 120 s |
| Real work per posting (median) | 1.7 s | 1.7 s |

The second row is what this post is about: the fixes made every answer right and made three tool
calls fail. And in every full run, 76% to 95% of wall-clock time was `rate_limit_wait`. On a tier
limited by tokens per minute, the agent got faster because it sends less.

Sentry's Agents page prices the model calls from the model name. One 24-hour window of testing:

![Sentry Agents page, last 24 hours: estimated cost $0.0978, 159 agent runs, 337 tool calls, with charts per model and per tool](https://raw.githubusercontent.com/Khozhijon/fine-print/main/submission/screenshots/z04-agents-page-cost-runs-tools.jpg)

### What went wrong, 1: the sentence the agent never read

![Sentry waterfall of the first version: five fetch_posting calls with rate-limit waits between them, 2.53 minutes. The tool span's attributes: clause_reached_model false, chars_sent 6012, chars_total 12234](https://raw.githubusercontent.com/Khozhijon/fine-print/main/submission/screenshots/z01-five-fetches-sentence-never-sent.jpg)

My tool cut a posting at 6,000 characters to stay inside the free tier's 8,000 tokens a minute. That
cut was my choice, and it is the bug. This posting is 12,234 characters and "Must be a U.S.
Person..." sits after the cut.

In test runs I know which sentence decides the answer, so the tool span records whether the model
received it. Here `fineprint.clause_reached_model` is `false`, and the waterfall shows what
followed. The model fetched the same page five times, got the same 6,012 characters five times,
waited on the rate limiter in between, and answered `ASK` where the posting says `SKIP`: 19,780
input tokens and 2.5 minutes, where a normal posting takes about 1,900 tokens. I blamed the small
model first. The larger one did the same.

The accuracy score did show that something was wrong: 16 of 18. It could not show *what*. On this
posting the model **never received** the sentence. On a Pinterest posting it **received it and
misjudged it**: it answered `SKIP` on "US based applicants only", a rule about where you live, not
about your visa. From outside the two failures look the same. One attribute tells them apart.

### What went wrong, 2: the bug hiding behind 18/18

With `scan`, `rules` and `gate` on, all 18 answers were right, and I nearly stopped there. The red
tool call at the top of this post is a demo run of one of those postings. One Explore query showed
it was not a one-off:

![Sentry Explore: failed fetch_posting calls grouped by environment. Nine, all in scan+gate+rules](https://raw.githubusercontent.com/Khozhijon/fine-print/main/submission/screenshots/z08-failed-tool-calls-by-version.jpg)

Seven by 12 Dec, and two more on 15 Dec, the day I published. Of the seven, five were the five
Anduril postings in my test sets, one was a Datadog posting (`datadoc` for `datadog`) and one was a
demo run.

To find the cause I sent the first request alone and varied only that field (its name, its values,
its description), with Sentry counting
the misspelled links per variant. First on the six postings where a fetch had failed, three times
each: `clause` 15 of 18, `verdict` 2 of 18. All 17 are Anduril links. The Datadog slip needed more
than the rename: it never came back with the name alone, only with the new name and the new values
together (3 of 6).

Six hand-picked postings prove little, so I ran every posting once per name. In the screenshot,
"baseline" is the field named `verdict` and "only the field renamed" is `clause`:

![Sentry Explore: changed links in the test on all 42 postings, grouped by field name and company. andurilindustries 5 and 5 with the two new names; scaleai 1 with each of the three names](https://raw.githubusercontent.com/Khozhijon/fine-print/main/submission/screenshots/z07-all-postings-by-field-and-company.jpg)

Then a control on the five Anduril links, twice each, where the old name stays and something
unrelated changes:

| Variant | Anduril link misspelled |
|---|---|
| `verdict`, nothing changed | 0 of 10 |
| `clause`, nothing else changed | 10 of 10 |
| `verdict`, another field renamed (`reason` to `why`) | 1 of 10 |
| `verdict`, the other tool's description reworded | 0 of 10 |
| `verdict`, one word of the prompt changed | 0 of 10 |

![Sentry Explore: the control grouped by variant and company. clause on andurilindustries 10, clause on the made-up andurilrobotics 1, verdict with reason renamed to why 1](https://raw.githubusercontent.com/Khozhijon/fine-print/main/submission/screenshots/z10-control-rename-against-other-edits.jpg)

What I can and cannot say:

- It is not the word `clause`: `category` does the same. The usual misspelling is
  `andurlindustries`; sometimes it is `anduririndustries`.
- Only `andurilindustries` failed reliably, and five links of one company are really one sample.
  Three made-up names got two requests per field name: `sterilindustries` and `aprilindustries`
  were copied correctly, `andurilrobotics` came back as `andurirrobotics` once with `clause`. I
  cannot say which part of the string matters.
- The Scale AI link is a different failure. Under every name, the old one included, the model wrote
  `scaleAI` for `scaleai`, and twice turned `/jobs/4730845005` into `?job=4730845005`. A full test
  run could not have shown the capital letters: my saved copies are found by file name, on a disk
  that ignores case. This test compares the typed link character by character.
- One model, one provider, December 2026. The small model copied every link in the same control (0
  of 62). The same request does not always give the same result: `verdict` misspelled one link in 2
  of 3 identical requests. I do not know why.

It cost me a failed tool call and one more model call per posting. The worse case did not happen: a
misspelled link that *exists* would make the agent judge the wrong posting with no error at all.

### How I fixed it

`pin` makes the tool fetch the link the user gave. On the six postings where the link had been
misspelled, failed tool calls went from 6 to 0. That is a check and not a discovery: the fix removes
the failure by construction. A rerun of the 18 on the larger model with all four
fixes got 18 of 18 with no failed tool call and 22,950 input tokens; `pin` repaired the link on all
three Anduril postings (run in two parts, 24 and 25 Dec, because of the free tier's daily limit).

A repair like this also silences the alarm: the tool call no longer fails, so the query above stops
finding it. That is why the span keeps what the model typed and counts the repair. The query for
the bug is now `fineprint.url_repaired:true`.

![Sentry waterfall of the same posting with all four fixes: 6 spans, 1.54 seconds. Tool span attributes: url_from_model with andurlindustries, url_repaired true, clause_reached_model true, chars_sent 1797 of 12234](https://raw.githubusercontent.com/Khozhijon/fine-print/main/submission/screenshots/z09-after-all-four-fixes.jpg)

The posting from the first waterfall: 6 spans instead of 25, 1,284 input tokens instead of 19,780,
and the right answer. The model still typed the link wrong, and the span says so.

`scan` and `rules` got one run each alone on the small model (table in the README); I have no
finished run of `gate` or `pin` alone. `scan` alone fixed the cut-off and did not raise accuracy,
`rules` alone fixed nothing, all four together got 18 of 18.
That is a step in the right direction and not proof: on 23 Dec I ran one Pinterest posting again and
got `SKIP` where the 12 Dec run had answered `ASK`.

### Postings it had not seen

The 24 postings I had set aside were labelled before anything was run on them. The AI assistant
proposed the labels and I read them. I ran each version once on the larger model. Both got 24 of
24, the fixed one with 28% fewer tokens. That shows no regression and nothing more: 17 of the 24
are `ASK`.

Sentry still caught two things in runs that passed: a Figma answer whose quote is not in the
posting, and a Stripe posting where the deciding sentence never reached the model in either version
(details in the README).

## Traces and Screenshots

The other screenshots are above, next to what they show. Each is cropped from a larger screenshot,
with a heading and red boxes added, and the originals are in the repo. One more, the scoreboard: a
single Explore query over agent spans, grouped by `environment` and `fineprint.correct`.

![Sentry Explore, larger model, 18 development and 24 unseen postings: scan+gate+rules 42 correct; baseline 40 correct, 2 wrong](https://raw.githubusercontent.com/Khozhijon/fine-print/main/submission/screenshots/z03-scoreboard-in-sentry.jpg)

The whole gap comes from the 18 postings the fixes were written on. On the 24 unseen ones it is 24
against 24.

## Bonus

- **Conversations** is where I found the misspelled link, in a run that had passed.
- **Broken tool calls:** the failed fetches above, found with one query and followed to a schema.
- **Wasted tokens:** the five-fetch loop. And my own code: an early run treated a *daily* limit as a
  per-minute one and spent 7,363 seconds in `rate_limit_wait` spans. A daily limit now fails at once
  with its own error type.

## Limits

42 postings, one job board, and labels that I read but no lawyer did. The fixes were written
while looking at the 18. Four of the 42 postings have closed since, so the numbers cannot be re-run
exactly; the raw rows are in the repo. `clause_reached_model` exists only where I labelled a
deciding sentence. I did not run the single fixes on the larger model. One first-version run was
resumed after my own proxy bug killed 11 postings.

*Revised on 24 Dec. The text of 15 Dec said the cause was "mostly the name of one field". The tests
on all 42 postings and the control are new and narrowed that to one company's name. I also
corrected three sentences about the first bug and replaced the screenshots with cropped ones. The
first text is in the repo's history.*

## How it was made

I led the project from idea to submission and directed an AI pair-programmer (Claude Code) that
helped write the code, propose the labels and draft this post.
