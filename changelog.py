"""Patch notes för boten och hemsidan: läser CHANGELOG.md. Känner inte till Discord.

Varje `## Rubrik` är en post, nyast överst i filen. Rubriken är postens nyckel: cogs/changelog.py sparar postade
rubriker i meta (`changelog_posted`) och postar bara nya.
"""
import json
import re
from pathlib import Path

import stats

PATH = Path(__file__).with_name("CHANGELOG.md")
META_KEY = "changelog_posted"
_DATE = re.compile(r"^(\d{4}-\d{2}-\d{2})\s*[:–-]?\s*(.*)$")


def parse(text: str) -> list[dict]:
    """[{key, date, title, body}] i filens ordning (nyast först). Text före första rubriken är en inledning."""
    entries, current = [], None
    for line in text.splitlines():
        if line.startswith("## "):
            key = line[3:].strip()
            m = _DATE.match(key)
            current = {"key": key, "date": m.group(1) if m else None, "title": (m.group(2) if m else key) or key,
                       "lines": []}
            entries.append(current)
        elif current is not None:
            current["lines"].append(line)
    for e in entries:
        e["body"] = "\n".join(e.pop("lines")).strip()
    return [e for e in entries if e["body"]]


def load(path: Path = PATH) -> list[dict]:
    try:
        return parse(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []


def unposted(entries: list[dict]) -> list[dict]:
    """Poster som inte är postade, äldst först (postningsordning).

    Första gången (inget sparat) räknas bara den senaste posten som ny, så att en ny kanal inte översvämmas av
    hela historiken.
    """
    raw = stats.get_meta(META_KEY)
    if raw is None:
        return entries[:1]
    posted = set(json.loads(raw))
    return [e for e in reversed(entries) if e["key"] not in posted]


def mark_posted(entries: list[dict], all_entries: list[dict]) -> None:
    """Sparar postade rubriker. Första gången räknas även äldre poster som postade."""
    raw = stats.get_meta(META_KEY)
    posted = set(json.loads(raw)) if raw is not None else {e["key"] for e in all_entries}
    posted |= {e["key"] for e in entries}
    stats.set_meta(META_KEY, json.dumps(sorted(posted), ensure_ascii=False))
