---
title: "My agent scored 18/18. Sentry showed it misspelling a link it had just been handed."
published: true
tags: devchallenge, sentrychallenge
---

<!-- Published on DEV on 15 Dec 2026. Every number comes from runs/*.jsonl and from traces seen in Sentry on 11-15 Dec 2026. -->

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

It runs open-weight models (`gpt-oss-20b`, `gpt-oss-120b`) on Groq's free tier, in a tool loop written
by hand with no agent framework.

**Sentry showed me two bugs that my accuracy score could not. The first version was judging a sentence
it had never been given. The version that scored 18/18 was misspelling a link it had been handed two
lines earlier, mostly because of the name of one field in a *different* tool.**

If you take one thing from this post: put an attribute on your tool span that says whether the thing
the answer depends on was in the tool's output. Then read one Conversation of a run that *passed*.

## Demo

{% youtube Z9LL1xr12Ks %}

*88 seconds. The answers and the Sentry screens are from real runs. The narration is a synthetic voice.*

## Code

https://github.com/Khozhijon/fine-print

## How I Traced My Agent with Sentry

Python, `sentry-sdk` 3.1, with the automatic integrations switched off. There is no framework to
instrument, so every span is written by hand to Sentry's `gen_ai` conventions. One posting is one trace:

| Span | What I look at |
|---|---|
| `gen_ai.invoke_agent` | the verdict, and in test runs `fineprint.expected` and `fineprint.correct` |
| `gen_ai.chat` (one per attempt) | messages, input, output, reasoning and cached tokens. A 429 is its own failed span |
| `gen_ai.execute_tool` | arguments, result, characters in the posting and characters sent, `fineprint.clause_reached_model` |
| `rate_limit_wait` | time lost to the free tier, so it is never mistaken for a slow model |

Three choices did most of the work:

- **The variant is the Sentry environment.** `baseline` and `scan+gate+rules` can be compared in any view.
- **The label travels with the trace.** A wrong answer is one click from its waterfall.
- **One conversation id per posting**, follow-up included, so Conversations replays the session.

Model calls and tokens show up on the Agents page, which also prices them from the model name:

![Sentry Agents page: estimated cost per model, agent runs, tool calls, conversations](https://raw.githubusercontent.com/Khozhijon/fine-print/main/submission/screenshots/04-sentry-agents-overview-cost-runs-conversations.jpg)

## What the Traces Showed

### How it performs

On the 18 test postings, larger model, before and after the fixes below:

| | Before | After |
|---|---|---|
| Correct | 16 | 18 |
| Input tokens | 54,979 | 24,576 |
| Cost at list price | $0.022 | $0.013 |
| Waiting on rate limits | 330 s | 120 s |
| Real work per posting (median, unchanged) | 1.7 s | 1.7 s |

In every full run, 76% to 95% of wall-clock time was `rate_limit_wait`. On a tier limited by tokens
per minute, tokens are latency: the agent got faster because it sends less.

### What went wrong, 1: the sentence the agent never read

![Sentry waterfall: five fetch_posting calls with rate-limit waits between them. The tool span shows chars_sent 6012, chars_total 12234, clause_reached_model false](https://raw.githubusercontent.com/Khozhijon/fine-print/main/submission/screenshots/01-hero-loop-and-clause-never-reached-120b.jpg)

My tool caps a posting at 6,000 characters to stay inside the free tier's 8,000 tokens a minute. That
cap was my choice, and it is the bug. This posting is 12,234 characters, and "Must be a U.S.
Person..." sits after the cut.

In test runs I know which sentence decides the answer, so the tool span records whether the model
received it: `fineprint.clause_reached_model`. Here it is `false`, and the waterfall shows the result.
The model fetched the same page five times, got the same 6,012 characters five times, waited on the
rate limiter in between, and answered `ASK` where the posting says `SKIP`. 19,780 input tokens and
2.5 minutes. A normal posting takes about 1,900 tokens.

I first saw this on `gpt-oss-20b` and blamed the small model. The larger one did exactly the same:
five fetches, 19,780 tokens, same wrong answer. A model cannot reason about text it was not given.

The attribute matters because the baseline failed in two ways that look the same from outside. On
the truncated posting the model **never saw** the sentence. On Pinterest it **saw it and misjudged
it**: it read "US based applicants only", a rule about location, as a rule about citizenship.

### What went wrong, 2: the bug hiding behind 18/18

With the first bug fixed, the agent got all 18 postings right, and I nearly stopped there. Then I opened
one run in Conversations and saw a red tool call.

![Sentry Conversation: fetch_posting fails on a misspelled URL, the model notes it typed andurlindustries, retries, answers, then answers the follow-up](https://raw.githubusercontent.com/Khozhijon/fine-print/main/submission/screenshots/05-conversation-model-misspells-url-then-follow-up.jpg)

The model had retyped the link as `andurlindustries` instead of `andurilindustries`. Its next thought
is in the transcript: *"The URL seems possibly misspelled... Let's correct."*

One Explore query (`span.op:gen_ai.execute_tool has:error.type`) showed it was not a one-off: seven
failed `fetch_posting` calls. Five were the five Anduril postings in my two test sets, one was a
Datadog posting (`datadoc`), one was this demo run. The baseline, same model and same postings, did
not do it once in its 42 test runs. Every answer was still correct, because the model noticed and retried. No accuracy number would
have shown this. It was only a failed span and an extra model call.

**Why?** The first request of the two versions differs in one place: the first field of the *other* tool,
`submit_verdict`. So I sent that first request alone, 90 times: five schemas, the six postings where it
had failed, three repeats, temperature 0.

| First field of `submit_verdict` | Link misspelled |
|---|---|
| `verdict`, short values (baseline) | 2 of 18 |
| `verdict`, long values | 0 of 18 |
| `clause`, short values | 15 of 18 |
| `clause`, long values | 10 of 18 |
| `clause`, long values and a description (my fix) | 17 of 18 |

![Sentry Explore: misspelled links grouped by schema. rules 17, only the field renamed 15, rules without description 10, baseline 2](https://raw.githubusercontent.com/Khozhijon/fine-print/main/submission/screenshots/06-which-schema-causes-the-typo.jpg)

The main driver is the field's **name**. With the values held the same, renaming `verdict` to `clause`
took the typo from 2 to 15 of 18 (short values) and from 0 to 10 of 18 (long values). The description
added some more. That is a field in a tool the model was not calling yet, spoiling the argument of a
different tool.

How far this goes: one model, and repeats at temperature 0 are close to copies, so read it as six cases,
not ninety. I also picked those six because they had failed. Over all 42 postings the rate was 6 with
`clause` and 0 with `verdict`. I can't say why that word does it. But I would never have suspected the
schema without a failed span to start from.

### How I fixed it

`scan`: code finds the eligibility sentences in the full text and puts them first. `rules`: the model
names the kind of clause, code picks the verdict. `gate`: the quote must be word for word in the
posting. `pin`: the tool fetches the link the user gave, not the one the model typed, and the span
records `fineprint.url_repaired`.

The same posting as in the waterfall above, after `scan`, `rules` and `gate`: 10 seconds instead of
2.5 minutes, 1,826 input tokens instead of 19,780, and the right answer. It still fetches twice. The
first of the two is the misspelled link. `pin` removed that one too: 1,284 tokens.

![Sentry waterfall of the same posting after the fixes: 12 spans, 10.37 seconds, two fetch_posting calls](https://raw.githubusercontent.com/Khozhijon/fine-print/main/submission/screenshots/02-same-posting-all-fixes-12-spans-120b.jpg)

| Version (18 postings) | Model | Correct | Clause never reached | Wrong SKIP | Input tokens |
|---|---|---|---|---|---|
| Baseline, two runs | 20b | 16, 15 | 2 | 1, 2 | 67,516, 65,864 |
| `rules` only | 20b | 15 | 2 | 2 | 60,006 |
| `scan` only | 20b | 15 | **0** | **3** | 21,045 |
| **All four** | 20b | **18** | 0 | 0 | 22,953 |
| Baseline | 120b | 16 | 2 | 1 | 54,979 |
| **`scan` + `rules` + `gate`** | 120b | **18** | 0 | 0 | 24,576 |

- `scan` fixed the truncation and **did not raise accuracy**. With the clause in view, the small model
  said `SKIP` three times to sentences that only ask for US work authorization, which for a student
  on CPT is a question to ask.
- `rules` alone fixed nothing: the clause was still missing where it had been missing.
- Together they cover each other.
- `gate` never fired: 0 rejections in 66 runs. It is a seat belt.
- `pin` removes its failure by construction, so "6 errors to 0" on those six postings is a check, not
  a discovery.

Each row is one run, and two baseline runs of the same code differ by one posting. 18 on both models,
where every other row scores 15 or 16, is a consistent step, not proof.

### Postings it had not seen

I drew 24 more postings at random (fixed seed, at most two per company), labelled them before running
anything, and ran each version once. Both versions got 24/24, the fixed one
with 28% fewer tokens. That
shows no regression and nothing more: 17 of the 24 are `ASK`. Sentry still caught something. On a Stripe
posting `clause_reached_model` was `false` in *both* versions, because `scan`'s keyword list missed the
phrase "employment eligibility". The answer happened to be right. That list is now my single point of
failure.

## Traces and Screenshots

The other screenshots are above, next to what they prove. This one is the scoreboard: one Explore
query over agent spans, grouped by `environment` and `fineprint.correct` (larger model, 18 test and 24
unseen postings together).

![Sentry Explore, all 120b runs, development and held-out together: scan+gate+rules 42 correct; baseline 40 correct, 2 wrong](https://raw.githubusercontent.com/Khozhijon/fine-print/main/submission/screenshots/03-sentry-as-eval-board-variant-by-correct.jpg)

## Bonus

- **Conversations** is where I found the misspelled link, in a run that had passed.
- **Broken tool calls:** those seven fetches.
- **Wasted tokens:** the five-fetch loop. And my own code: an early run treated a *daily* limit as a
  per-minute one and spent 7,363 seconds in `rate_limit_wait` spans. A daily limit now fails at once
  with its own error type.

## Limits

42 postings, one job board, and labels that I checked but no lawyer did. The fixes and the rubric in
`rules` were written while looking at the 18. `clause_reached_model` exists only where I labelled a deciding sentence. I did not run the
single fixes on the larger model. One baseline run was resumed after my own proxy bug killed 11 postings,
and the very first run put all 18 postings in one trace before I fixed that. This is not legal advice.

## How it was made

I led the project from idea to submission and directed an AI pair-programmer (Claude Code) that
helped write the code, propose the labels and draft this post. I reviewed the code and the labels, and
tested the agent.
