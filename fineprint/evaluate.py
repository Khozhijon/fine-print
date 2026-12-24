"""Run the labelled postings through one variant of the agent and summarise what happened."""
from __future__ import annotations

import json
import statistics
import time
from dataclasses import asdict
from pathlib import Path

from . import tracing
from .agent import Agent
from .llm import DAILY_LIMIT

ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "eval" / "cases.json"
RUNS = ROOT / "runs"


def load_cases(only: list[str] | None = None, path: Path | None = None) -> list[dict]:
    cases = json.loads((path or CASES).read_text())
    if only:
        cases = [c for c in cases if c["id"] in only]
    return cases


def run(agent: Agent, cases: list[dict], out: Path, log=print) -> list[dict]:
    """Append one JSON line per case, so a run stopped by a daily limit can be resumed."""
    out.parent.mkdir(parents=True, exist_ok=True)
    rows = read(out) if out.exists() else []
    done = {r["id"] for r in rows if not r["error"]}
    rows = [r for r in rows if r["id"] in done]
    for case in cases:
        if case["id"] in done:
            continue
        result = agent.check(case["url"], expected=case["expected"], clause=case["clause"] or None)
        row = asdict(result)
        row.pop("history")
        row.update(id=case["id"], expected=case["expected"], variant=agent.variant,
                   model=agent.client.model, correct=result.verdict == case["expected"],
                   made_up_quote=bool(result.quote) and not result.quote_verified,
                   at=time.strftime("%Y-%m-%d %H:%M:%S"))
        rows.append(row)
        with out.open("a") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        log(f"{case['id']:<32} expected {case['expected']:<5} got {result.verdict or '-':<5} "
            f"{result.seconds:6.1f}s {result.usage.get('input_tokens', 0):6d} in  "
            f"trace {result.trace_id}" + (f"  ERROR {result.error}" if result.error else ""))
        tracing.flush()
        if result.error and result.error.startswith(DAILY_LIMIT):
            log("stopped: daily limit. To resume later, run the same command with "
                f"--tag {out.stem.rsplit('__', 1)[-1]}")
            break
    return rows


def read(path: Path) -> list[dict]:
    latest: dict[str, dict] = {}
    for line in path.read_text().splitlines():
        if line.strip():
            row = json.loads(line)
            latest[row["id"]] = row
    return list(latest.values())


def summary(rows: list[dict]) -> dict:
    n = len(rows)
    total = lambda key: sum(r["usage"].get(key) or 0 for r in rows)  # noqa: E731
    return {
        "cases": n,
        "correct": sum(r["correct"] for r in rows),
        # The two mistakes cost different things: a wasted application vs a missed one.
        "wrong_apply": sum(r["verdict"] == "APPLY" and r["expected"] != "APPLY" for r in rows),
        "wrong_skip": sum(r["verdict"] == "SKIP" and r["expected"] != "SKIP" for r in rows),
        "missed_restriction": sum(r["expected"] == "SKIP" and r["verdict"] != "SKIP" for r in rows),
        "made_up_quotes": sum(r["made_up_quote"] for r in rows),
        "clause_never_reached_model": sum(r["clause_reached_model"] is False for r in rows),
        "no_answer": sum(r["verdict"] is None for r in rows),
        # Postings that have closed since they were labelled: not an answer, right or wrong.
        "posting_unavailable": sum(bool(r.get("unavailable")) for r in rows),
        "model_calls": total("model_calls"),
        "input_tokens": total("input_tokens"),
        "output_tokens": total("output_tokens"),
        "cost_usd": round(total("cost_usd"), 5),
        "median_seconds": round(statistics.median(r["seconds"] for r in rows), 2) if n else 0,
        # Wall clock minus time spent waiting on the provider's rate limiter.
        "median_work_seconds": round(statistics.median(
            max(r["seconds"] - (r["usage"].get("wait_seconds") or 0), 0) for r in rows), 2) if n else 0,
        "extra_steps": sum(max(r.get("steps", 2) - 2, 0) for r in rows),
        "rate_limit_waits": total("rate_limit_waits"),
        "wait_seconds": round(total("wait_seconds"), 1),
        "broken_tool_calls": total("broken_tool_calls"),
        "tool_errors": sum(r["tool_errors"] for r in rows),
        "gate_rejections": sum(r["gate_rejections"] for r in rows),
        "url_repairs": sum(r.get("url_repairs", 0) for r in rows),
    }


def compare(files: list[Path]) -> str:
    columns = {p.stem: summary(read(p)) for p in files}
    keys = list(next(iter(columns.values())))
    width = max(len(k) for k in keys)
    # File names are long (variant__model__tag), so each run gets a letter and a legend.
    letters = [chr(ord("A") + i) if i < 26 else f"#{i + 1}" for i in range(len(columns))]
    legend = [f"{letter}  {name}" for letter, name in zip(letters, columns)]
    head = " " * width + "".join(f"  {letter:>9}" for letter in letters)
    body = [k.ljust(width) + "".join(f"  {c[k]:>9}" for c in columns.values()) for k in keys]
    return "\n".join([*legend, "", head, *body])
