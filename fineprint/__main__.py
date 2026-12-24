"""Command line: check one posting, run the eval, compare runs, or open the web page."""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from . import evaluate, postings, tracing
from .agent import FIXES, Agent
from .llm import Client, LLMError

ROOT = Path(__file__).resolve().parent.parent


def load_env(path: Path = ROOT / ".env") -> None:
    """Read KEY=value lines. Values already in the environment win."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and not key.startswith("#") and value.strip():
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fineprint", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "eval", "web", "doctor"):
        p = sub.add_parser(name)
        p.add_argument("--fix", action="append", choices=FIXES, default=[],
                       help="switch one fix on (repeatable). With no --fix, check and web use all four "
                            "and eval uses none")
        p.add_argument("--model")
        if name in ("check", "web"):
            p.add_argument("--baseline", action="store_true",
                           help="run the first version, with none of the fixes (the one with the bugs)")
        if name == "check":
            p.add_argument("url")
            p.add_argument("--ask", help="a follow-up question in the same conversation")
        if name == "eval":
            p.add_argument("--only", action="append")
            p.add_argument("--tag", default="")
            p.add_argument("--cases", type=Path, help="another labelled set (default eval/cases.json)")
        if name == "web":
            p.add_argument("--port", type=int, default=5199)
    sub.add_parser("compare").add_argument("files", nargs="+", type=Path)
    args = parser.parse_args(argv)

    if args.command == "compare":
        print(evaluate.compare(args.files))
        return 0

    load_env()
    client = Client()
    if args.model:
        client.model = args.model
    # check and web are what a person uses, so they run the fixed agent unless told otherwise.
    # eval keeps "no --fix means baseline", so every published run file means what its name says.
    fixes = args.fix
    if args.command in ("check", "web") and not fixes and not args.baseline:
        fixes = FIXES
    if args.command in ("check", "web") and args.fix and args.baseline:
        parser.error("--baseline means no fixes: do not combine it with --fix")
    # Test runs read saved copies of the postings when there are any; check and web read the live page.
    agent = Agent(client, fixes=fixes, loader=postings.load if args.command == "eval" else postings.load_live)
    traced = tracing.init(environment=agent.variant)

    if args.command == "doctor":
        print(f"model       {client.model} via {client.provider}")
        print(f"LLM key     {'set' if client.api_key else 'MISSING (LLM_API_KEY in .env)'}")
        print(f"Sentry DSN  {'set' if traced else 'MISSING (SENTRY_DSN in .env)'}")
        return 0 if traced and client.api_key else 1
    if not client.api_key:
        print("LLM_API_KEY is not set. Copy .env.example to .env and fill it in.", file=sys.stderr)
        return 2
    if not traced:
        print("note: SENTRY_DSN is not set, this run will not be traced.", file=sys.stderr)

    try:
        if args.command == "web":
            from .web import serve

            serve(agent, args.port)
        elif args.command == "check":
            result = agent.check(args.url)
            print(f"{result.title} ({result.company})")
            print(f"  {result.verdict or 'NO ANSWER'}  {result.reason or result.error}")
            if result.quote:
                mark = "found in the posting" if result.quote_verified else "NOT in the posting"
                print(f'  "{result.quote}"  [{mark}]')
            print(f"  {result.seconds}s, {result.usage['input_tokens']} in / "
                  f"{result.usage['output_tokens']} out tokens, trace {result.trace_id}")
            if args.ask and result.verdict:
                print(f"\n> {args.ask}\n{agent.ask(result, args.ask)}")
            if not result.verdict:
                return 1
        else:
            tag = args.tag or time.strftime("%m%d-%H%M")
            out = evaluate.RUNS / f"{agent.variant}__{client.model.split('/')[-1]}__{tag}.jsonl"
            rows = evaluate.run(agent, evaluate.load_cases(args.only, args.cases), out)
            for key, value in evaluate.summary(rows).items():
                print(f"{key:<28}{value}")
            print(f"saved to {out}")
    except LLMError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    finally:
        tracing.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
