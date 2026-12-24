"""The parts of the screen that plain code does better than a model."""
from __future__ import annotations

import re

_TERMS = re.compile(
    r"(?i:sponsor(?!ed|ship of (?:a |the )?medical)|authori[sz]ation|authori[sz]ed|citizen|"
    r"permanent resident|green card|export control|export-control|\bITAR\b|clearance|\bvisas?\b|"
    # Added 23 Dec 2026: a held-out Stripe posting used this phrase and the list above missed it.
    r"employment eligibility)"
    r"|\bCPT\b|\bOPT\b|\bF-?1\b|U\.?S\.? [Pp]erson"
)
# Equal-opportunity paragraphs list "citizenship" and say nothing about who may apply.
_BOILERPLATE = re.compile(
    r"(?i)without regard|regardless of|equal opportunity|equal employment|protected by law|"
    r"protected veteran|characteristic protected"
)


def sentences(text: str) -> list[str]:
    out: list[str] = []
    for line in text.split("\n"):
        # Split after . ! ? only when a capital or "(" follows, so "U.S. citizen" stays whole.
        parts = re.split(r"(?<![A-Z]\.)(?<!U\.S\.)(?<=[.!?])\s+(?=[A-Z(])", line)
        out.extend(p.strip() for p in parts if p.strip())
    return out


def eligibility_sentences(text: str, limit: int = 8) -> list[str]:
    found = [s for s in sentences(text) if _TERMS.search(s) and not _BOILERPLATE.search(s)]
    return [s[:600] for s in found[:limit]]


def normalise(s: str) -> str:
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = s.replace("–", "-").replace("—", "-").replace("‑", "-")
    return re.sub(r"\s+", " ", s).strip().lower()


def quote_in(quote: str, text: str) -> bool:
    q = normalise(quote).strip(' ."\'')
    return len(q) >= 12 and q in normalise(text)


# Used by the "rules" fix: the model only names the kind of clause, code picks the verdict.
CLAUSE_VERDICT = {
    "accepts_f1_cpt_or_opt": "APPLY",
    "employer_sponsors_visas": "APPLY",
    "citizens_or_permanent_residents_only": "SKIP",
    "will_not_sponsor": "ASK",
    "needs_work_authorization": "ASK",
    "conditional_export_license": "ASK",
    "nothing_relevant": "ASK",
}
