"""Förutsägbar titelmatchning för röriga annonser (från prototypen).

Text normaliseras så att "RTX3080Ti", "rtx-3080 ti" och "RTX 3080 TI" alla blir "rtx 3080 ti". Termer
normaliseras likadant och matchas som hela ordföljder, så "ti" matchar aldrig inuti "optimal".
Prototypens "re:"-termer är borttagna: termer kommer från Discord, och ett dåligt reguljärt uttryck kan
hänga pollningen (ägarens beslut 2026-12-20).
"""
from __future__ import annotations

import re

from .categories import DEFAULT_EXCLUDE, Category
from .models import Watch

_SPLIT_DIGIT_ALPHA = re.compile(r"(?<=\d)(?=[a-zåäöéü])|(?<=[a-zåäöéü])(?=\d)")
_NON_ALNUM = re.compile(r"[^a-z0-9åäöéü]+")


def normalize(text: str) -> str:
    t = text.lower()
    t = _NON_ALNUM.sub(" ", t)
    t = _SPLIT_DIGIT_ALPHA.sub(" ", t)
    return " ".join(t.split())


def contains_term(text_norm: str, term: str) -> bool:
    """True om den normaliserade termen finns som hel ordföljd i texten."""
    term_norm = normalize(term)
    if not term_norm:
        return False
    return f" {term_norm} " in f" {text_norm} "


def matches(title: str, must_include: list[str], exclude: list[str]) -> bool:
    """Alla must_include-termer finns (varje term kan vara "a|b"), ingen exclude-term."""
    t = normalize(title)
    for term in must_include:
        alternatives = [a for a in term.split("|") if a.strip()]
        if alternatives and not any(contains_term(t, a) for a in alternatives):
            return False
    return not any(contains_term(t, x) for x in exclude)


def all_excludes(watch: Watch, category: Category | None) -> list[str]:
    """Bevakningens egna, kategorins och de allmänna uteslutningsorden."""
    return list(watch.exclude) + list(category.exclude if category else ()) + list(DEFAULT_EXCLUDE)


def watch_matches(title: str, watch: Watch, category: Category | None) -> bool:
    """Matchar annonsens titel bevakningen?

    Utan "måste finnas"-termer måste varje ord i någon av sökningarna finnas i titeln, annars matchar en bred
    sökning allt Blocket hittar.
    """
    excludes = all_excludes(watch, category)
    if watch.include:
        return matches(title, watch.include, excludes)
    return any(matches(title, normalize(q).split(), excludes) for q in watch.queries if normalize(q))
