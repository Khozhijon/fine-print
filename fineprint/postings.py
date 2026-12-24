"""Load a public job posting (Greenhouse or Lever) as plain text."""
from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass
from pathlib import Path

import httpx

SNAPSHOTS = Path(__file__).resolve().parent.parent / "data" / "snapshots"

# Only these two public job-board APIs are ever contacted: the URL comes from a model, so
# anything else is refused instead of fetched.
_GREENHOUSE = re.compile(
    r"^https://(?:boards|job-boards)\.greenhouse\.io/([A-Za-z0-9_-]+)/jobs/(\d+)(?:[/?#].*)?$"
)
_LEVER = re.compile(
    r"^https://jobs\.lever\.co/([A-Za-z0-9_-]+)/([0-9a-f-]{36})(?:[/?#].*)?$"
)


class PostingError(Exception):
    pass


@dataclass(frozen=True)
class Posting:
    key: str
    url: str
    company: str
    title: str
    location: str
    text: str


def parse_url(url: str) -> tuple[str, str, str]:
    for source, pattern in (("greenhouse", _GREENHOUSE), ("lever", _LEVER)):
        m = pattern.match(url.strip())
        if m:
            return source, m.group(1), m.group(2)
    raise PostingError(
        "Unsupported link. Use a job-boards.greenhouse.io/<company>/jobs/<id> "
        "or jobs.lever.co/<company>/<id> URL."
    )


def to_text(raw: str) -> str:
    t = html.unescape(raw)
    t = re.sub(r"</(p|li|h\d|div|ul|ol)>|<br\s*/?>", "\n", t)
    t = re.sub(r"<[^>]+>", " ", t)
    t = html.unescape(t)
    t = re.sub(r"\n\s*\n+", "\n", t)
    return re.sub(r"[ \t\xa0]+", " ", t).strip()


def _get_json(url: str) -> dict:
    try:
        r = httpx.get(url, timeout=30)
        r.raise_for_status()
        return r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise PostingError(f"Could not load the posting ({type(e).__name__}).") from e


def load(url: str, snapshots: Path | None = SNAPSHOTS) -> Posting:
    source, board, job_id = parse_url(url)
    key = f"{board}-{job_id}"
    # Saved copies are for repeatable test runs. Pass snapshots=None to always read the live posting.
    cached = snapshots / f"{key}.json" if snapshots else Path("/nonexistent/none.json")
    if source == "greenhouse":
        data = (
            json.loads(cached.read_text())
            if cached.exists()
            else _get_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}")
        )
        return Posting(
            key=key,
            url=url,
            company=data.get("company_name") or board,
            title=data.get("title", ""),
            location=(data.get("location") or {}).get("name", ""),
            text=to_text(data.get("content", "")),
        )
    data = (
        json.loads(cached.read_text())
        if cached.exists()
        else _get_json(f"https://api.lever.co/v0/postings/{board}/{job_id}")
    )
    body = [data.get("description", "")]
    body += [f"<p>{x.get('text', '')}</p><ul>{x.get('content', '')}</ul>" for x in data.get("lists", [])]
    body.append(data.get("additional", ""))
    return Posting(
        key=key,
        url=url,
        company=board,
        title=data.get("text", ""),
        location=(data.get("categories") or {}).get("location", ""),
        text=to_text("\n".join(body)),
    )


def load_live(url: str) -> Posting:
    """What `check` and `web` use: never a saved copy, so a closed posting is reported as closed."""
    return load(url, snapshots=None)
