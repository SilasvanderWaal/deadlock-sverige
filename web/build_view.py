"""Gör om builds (sparade, ur länkar eller optimala) till vad build-sidorna visar."""
import stats
from web import build_code

PHASE_TITLES = {key: name for key, (name, _, _) in zip(stats.BUILD_PHASES, build_code.PHASES)}
SLOTS = (("weapon", "Weapon"), ("vitality", "Vitality"), ("spirit", "Spirit"))


def view(build: dict, heroes: dict[int, dict], items: dict[int, dict], description: str = "",
         extra: dict[int, dict] | None = None) -> dict:
    """{hero_id, name, phases: [{key, title, items, cost, total}], cost, slots, code, params}.

    `extra` lägger till fält per item (optimal build: winrate och edge).
    """
    phases, running = [], 0
    for key in stats.BUILD_PHASES:
        rows = [{**items[i], **(extra or {}).get(i, {})} for i in build["phases"].get(key, []) if i in items]
        cost = sum(r.get("cost") or 0 for r in rows)
        running += cost
        phases.append({"key": key, "title": PHASE_TITLES[key], "items": rows, "cost": cost, "total": running})
    every = [r for p in phases for r in p["items"]]
    code = build_code.encode(build["hero_id"], build["name"], description,
                             [(p["title"], [r["item_id"] for r in p["items"]]) for p in phases])
    return {
        "hero_id": build["hero_id"], "name": build["name"], "phases": phases, "cost": running,
        "count": len(every), "slots": [(label, sum(r.get("slot") == key for r in every)) for key, label in SLOTS],
        "code": code, "params": stats.build_params(build, heroes),
    }


def catalog(items: dict[int, dict]) -> list[dict]:
    """Shop-items grupperade per slot och tier: [{slot, label, tiers: [{tier, items}]}]."""
    out = []
    for key, label in SLOTS:
        by_tier: dict[int, list] = {}
        for it in items.values():
            if it.get("slot") == key:
                by_tier.setdefault(it.get("tier") or 0, []).append(it)
        out.append({"slot": key, "label": label, "tiers": [
            {"tier": t, "items": sorted(rows, key=lambda r: (r.get("cost") or 0, r["name"]))}
            for t, rows in sorted(by_tier.items())
        ]})
    return out
