"""Save local copies of public job postings so every agent version is run on identical text.

Snapshots are git-ignored: the posting text belongs to the employers.
"""
import json
import re
import sys
from pathlib import Path

import httpx

OUT = Path(__file__).parent / "snapshots"
BOARDS = ["stripe", "databricks", "figma", "cloudflare", "datadog", "robinhood", "coinbase",
          "scaleai", "verkada", "samsara", "spacex", "anduril", "andurilindustries", "relativity",
          "rocketlab", "astspacemobile", "shieldai", "reddit", "pinterest", "lyft", "airbnb",
          "duolingo", "klaviyo", "hubspot", "toast", "wayfair", "flexport", "gleanwork"]


def main() -> None:
    OUT.mkdir(exist_ok=True)
    for board in BOARDS:
        try:
            r = httpx.get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs",
                          params={"content": "true"}, timeout=40)
            r.raise_for_status()
            jobs = r.json()["jobs"]
        except Exception as e:  # a missing board is normal, report and move on
            print(board, "skip", type(e).__name__, file=sys.stderr)
            continue
        interns = [j for j in jobs if re.search(r"\bintern(ship)?\b", j["title"], re.I)]
        for j in interns:
            (OUT / f"{board}-{j['id']}.json").write_text(json.dumps(j))
        print(board, len(interns))


if __name__ == "__main__":
    main()
