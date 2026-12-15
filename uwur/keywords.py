"""Keyword handling.

Rules reference keywords in a few textual shapes, all normalised here:
  * ``INFANTRY``                -> unit has INFANTRY
  * ``MONSTER/VEHICLE``         -> unit has MONSTER *or* VEHICLE
  * ``non-MONSTER/VEHICLE``     -> unit has neither MONSTER nor VEHICLE
Multi-word keywords are atomic: COMMISSAR does not match COMMISSAR GRAVES (02.05 FAQ).
"""
from collections.abc import Iterable


def norm(keyword: str) -> str:
    return " ".join(keyword.replace("’", "'").split()).upper()


def keyword_set(keywords: Iterable[str]) -> frozenset[str]:
    return frozenset(norm(k) for k in keywords)


def matches(expr: str | None, keywords: Iterable[str]) -> bool:
    """True if a unit with `keywords` satisfies the keyword expression `expr`.

    ``None`` / empty expression always matches (an unrestricted ability)."""
    if not expr:
        return True
    kws = keywords if isinstance(keywords, frozenset) else keyword_set(keywords)
    text = norm(expr)
    negate = text.startswith("NON-")
    if negate:
        text = text[4:]
    hit = any(norm(alt) in kws for alt in text.split("/"))
    return not hit if negate else hit
