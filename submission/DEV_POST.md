---
title: "My agent scored 18/18. Sentry showed it misspelling the URL on every Anduril posting."
published: false
tags: devchallenge, sentrychallenge
---

<!-- Draft of the DEV post. Every number comes from runs/*.jsonl and from traces seen in Sentry on 11-12 Dec 2026. -->

*This is a submission for the [Sentry Agent Tracing Challenge](https://dev.to/challenges/sentry-2026-12-02)*

## What I Built

I am an international student on an F-1 visa. Every internship posting hides the one thing I need to
know in a different sentence. "CPT/OPT is accepted" means I can apply. "Must be a U.S. Person" means
I cannot. "Must be authorized to work in the United States" means I have to ask. Many say nothing.

**Fine Print** takes a Greenhouse job link and answers `APPLY`, `SKIP` or `ASK`, with the exact
sentence from the posting that the answer rests on. Then you can ask a follow-up:

```text
$ python -m fineprint check https://job-boards.greenhouse.io/andurilindustries/jobs/5269977007 \
    --ask "What exactly should I ask the recruiter, in two short questions?"

2027 Finance Data Analyst Intern (Anduril Industries)
  ASK  The posting only requires work authorization and does not specify F-1 CPT/OPT
       eligibility or visa sponsorship, so we need to ask for clarification.
  "Must be authorized to work in the United States"  [found in the posting]

1. Do you accept F-1 students who would be working on CPT or OPT for this internship?
2. If I were hired full-time after graduation, would Anduril sponsor an H-1B for me?
```

It runs open-weight models (`gpt-oss-20b`, `gpt-oss-120b`) on Groq's free tier in a hand-written
tool loop with no agent framework, so every span in Sentry is one I wrote.

**Sentry showed me two things my accuracy score could not: my "fixed" agent was misspelling a URL it
had been handed two lines earlier, and my baseline agent was judging a sentence it had never been
given.**

## Demo

[[VIDEO]]

## Code

https://github.com/Khozhijon/fine-print

## The bug hiding behind 18/18

![Sentry Conversation: fetch_posting fails on a misspelled URL, the model notes it typed andurlindustries, retries, answers, then answers the follow-up](submission/screenshots/05-conversation-model-misspells-url-then-follow-up.jpg)

My improved version got every one of my 18 test postings right, and I nearly stopped there. Then I
opened one run in Sentry's Conversations view and saw a red tool call. The model had retyped the link
as `andurlindustries` instead of `andurilindustries`. Its next thought is in the transcript:
*"The URL seems possibly misspelled... Let's correct."*

One Explore query (`span.op:gen_ai.execute_tool has:error.type`) showed it was not a one-off. Seven
failed `fetch_posting` calls: six in test runs and the demo run above. `andurlindustries` six times,
`datadoc` for Datadog once. With the fixes on, it happened on all five Anduril postings. On the
baseline, same model, same postings, it happened zero times. The first request differs between the
two only in the schema of the *other* tool (it is in the span's `gen_ai.tool.definitions`). I have
not isolated which part of that schema does it.

Every answer was still correct, because the model noticed and retried. So no accuracy number would
ever have shown this. It showed up only as a failed span and an extra model call.

**Fix (`pin`):** the question is about one link, so the tool fetches the link the user gave. If the
model typed something else, the span records `fineprint.url_repaired` and what the model wrote. That
removes the failure by construction, so its "6 errors to 0" on those six postings is a guarantee
being checked, not a discovery.

## The sentence the agent never read

![Sentry waterfall: five fetch_posting calls with rate-limit waits between them. The tool span shows chars_sent 6012, chars_total 12234, clause_reached_model false](submission/screenshots/01-hero-loop-and-clause-never-reached-120b.jpg)

My tool caps a posting at 6,000 characters to stay inside the free tier's 8,000 tokens a minute. That
cap was my choice, and it is the bug. This posting is 12,234 characters and "Must be a U.S.
Person..." sits after the cut.

In test runs I know which sentence decides the answer, so the tool span records whether that sentence
was in what the model received: `fineprint.clause_reached_model`. Here it is `false`. The waterfall
shows the result. The model called `fetch_posting` five times with the same URL, got the same 6,012
characters five times, waited on the rate limiter in between, and answered `ASK` where the posting
says `SKIP`. 19,780 input tokens and 2.5 minutes. A normal posting takes about 1,900 tokens.

The screenshot is `gpt-oss-120b`. I first saw this on `gpt-oss-20b` and blamed the small model. The
larger one did the same thing on the same posting: five fetches, 19,780 tokens, same wrong answer.
A model cannot reason about text it was not given.

That attribute separates "never saw it" from "saw it and judged it wrong". In every baseline run I had
one of each: the truncated posting above, and one or two Pinterest postings where the model read "US
based applicants only", a rule about location, as a rule about citizenship and said `SKIP`. A second truncated posting was answered
correctly, after refetching. From the outside all of these look the same.

## Fixes, and what each one did

`scan`: code finds the eligibility sentences in the full text and puts them first. `rules`: the model
names the kind of clause, code picks the verdict. `gate`: the quote must be word for word in the
posting. `pin`: fetch the user's link, not the model's.

| Version (18 postings) | Model | Correct | Clause never reached | Wrong SKIP | Input tokens | Seconds waiting on rate limits |
|---|---|---|---|---|---|---|
| Baseline, run 1 | 20b | 16 | 2 | 1 | 67,516 | 460 |
| Baseline, run 2 | 20b | 15 | 2 | 2 | 65,864 | 335 |
| `rules` only | 20b | 15 | 2 | 2 | 60,006 | 364 |
| `scan` only | 20b | 15 | **0** | **3** | 21,045 | 88 |
| **All four fixes** | 20b | **18** | 0 | 0 | 22,953 | 112 |
| Baseline | 120b | 16 | 2 | 1 | 54,979 | 330 |
| **`scan` + `rules` + `gate`** | 120b | **18** | 0 | 0 | 24,576 | 120 |

What the rows support:

- `scan` fixed the truncation (clause reached the model every time, 3.2x fewer tokens) and did not
  raise accuracy. With the clause in view, the small model said `SKIP` three times to sentences like
  "Must be authorized to work in the United States", which for a student on CPT is a question to ask.
- `rules` alone fixed nothing. The clause was still missing where it had been missing, and the small
  model still filed "US based applicants only" under "citizens only".
- Together they cover each other. On the larger model: 18/18 with 55% fewer input tokens than its
  baseline. On the small model, with `pin` added: 18/18 with about 65% fewer.
- `gate` never fired: 0 rejections in 66 runs. It is a seat belt.
- `pin` had nothing to do on the small model. It did not misspell a single URL in that run
  (`url_repaired` never set). So far I have seen the typo only from the larger model.

What they do not support: each row is one run, and two baseline runs of the same code differ by one
posting. The combination scoring 18 on both models, where every other row scores 15 or 16, is a
consistent step, not proof. I did not run the single fixes on the larger model.

## Sentry as the scoreboard

![Sentry Explore, all 120b runs, development and held-out together: scan+gate+rules 42 correct; baseline 40 correct, 2 wrong](submission/screenshots/03-sentry-as-eval-board-variant-by-correct.jpg)

Each agent span carries `fineprint.expected` and `fineprint.correct`, and the Sentry environment is
the variant name. So one Explore query, grouped by `environment` and `fineprint.correct`, is the
scoreboard, and each wrong answer is one click from its waterfall.

## Latency, tokens, cost

- **Tokens:** 54,979 to 24,576 input tokens on the 18 postings (120b). The posting in the waterfall
  above: 19,780 with the cap, 1,826 with `scan`, 1,284 once `pin` removed the misspelled fetch.
- **Latency:** a run is about 2 seconds of real work (median 1.7), before and after. In every full run, 76% to
  95% of wall-clock time was `rate_limit_wait` spans. On a tier limited by tokens per minute, tokens
  are latency: waiting fell from 330 s to 120 s because the agent sends less.
- **Cost:** $0.022 before and $0.013 after for the 18 postings at Groq's list prices on the larger
  model, $0.006 after on the small one. Sentry's Agents
  page estimated $0.098 for everything I had run by then, debugging included: 159 agent runs, 337
  tool calls. The red error counts in its conversation list are rate-limited model calls. Each 429 is
  a failed `gen_ai.chat` span on purpose, so the waiting is visible.

![Sentry Agents page: estimated cost per model, agent runs, tool calls, conversations](submission/screenshots/04-sentry-agents-overview-cost-runs-conversations.jpg)

## Postings it had not seen

I drew 24 more postings at random (fixed seed, at most two per company), labelled them before running
anything, and ran each version once. Fixed version 24/24, baseline also 24/24, with 28% fewer tokens.
That shows no regression and nothing more: 17 of the 24 are `ASK`, and the one posting whose deciding
sentence sat past the cut (a Stripe internship) was answered correctly anyway. Sentry still caught two
things there. The baseline shortened a quote with "..." (flagged by `quote_verified`). And on that
same Stripe posting `scan`'s keyword list missed the phrase "employment eligibility", so the sentence
did not reach the model in either version (flagged by `clause_reached_model`). That keyword list is
now my single point of failure.

## Bonus

- **Conversations:** the first screenshot, with the follow-up question in the same conversation.
- **Broken tool calls:** the seven misspelled URLs.
- **Wasted tokens:** the five-fetch loop. And my own code: an early run treated a *daily* limit as a
  per-minute one and spent 7,363 seconds in `rate_limit_wait` spans. A daily limit now fails at once
  with its own error type.

## Limits

42 postings, my own labels, one job board. The fixes and the rubric that `rules` encodes were written
while looking at the 18. `clause_reached_model` exists only where a posting has a deciding sentence
I labelled. One baseline run was resumed after my own proxy bug killed 11 postings, and the very
first run put all 18 postings in one trace before I fixed that. This is not legal advice.

## Copy this

Put one attribute on your tool span that says whether the thing the answer depends on was in the
tool's output. Then read one Conversation of a run that passed.

## How it was made

I led the project from idea to submission and directed an AI pair-programmer (Claude Code) that
helped write the code, propose the labels and draft this post, which I reviewed and tested.
