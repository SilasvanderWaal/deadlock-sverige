"""Matchsidan: gör om en sparad match (DeadlockAPI.match_inspect) till det mallen visar.

Rena funktioner utan Flask och databas, så att de går att testa direkt.
Integritet: offentliga medlemmar (`public`) får namn och länk till sin medlemssida. Övriga spelare får Steam-namn
(`names`) och länk till spelarsidan: ägarens beslut 2026-12-05. Medlemmar som valt privat (`hidden`) visas enbart
som hero, och deras konto-ID lämnar aldrig den här modulen.
"""
from collections import defaultdict

from web import build_code

TEAM_NAMES = ("Lag 1", "Lag 2")
OBJECTIVE_NAMES = {
    "Tier1": "Guardian", "Tier2": "Walker", "BarrackBoss": "Base Guardian",
    "TitanShieldGenerator": "Shrine", "Titan": "Patron", "Core": "Patron (final phase)",
}
# Soulskällor som API:et delar upp. Resten av nettovärdet (passiv inkomst m.m.) redovisas som "Other".
# Statistiska mått har spelets engelska namn (ägarens beslut 2026-11-28); löptext och rubriker är svenska.
SOUL_SOURCES = (
    ("gold_player", "Players"), ("gold_lane_creep", "Lane creeps"), ("gold_neutral_creep", "Neutrals"),
    ("gold_boss", "Bosses"), ("gold_treasure", "Treasure"),
)
SLOT_ORDER = {"weapon": 0, "vitality": 1, "spirit": 2}

CHART_W, CHART_H, CHART_PAD = 1000, 280, 18


def clock(seconds: int) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


def short(n: float) -> str:
    """64902 -> '64,9k' (svensk decimal, som på resten av hemsidan används punkt bara i K/D)."""
    n = float(n)
    return f"{n / 1000:.1f}k".replace(".", ",") if abs(n) >= 1000 else f"{n:.0f}"


def _pct(part: float, whole: float) -> int | None:
    return round(100 * part / whole) if whole else None


def _objective_label(key: str, lanes: dict[int, int]) -> str:
    for prefix, name in OBJECTIVE_NAMES.items():
        if key.startswith(prefix):
            rest = key[len(prefix):]
            if rest.startswith("Lane") and rest[4:].isdigit():
                return f"{name}, lane {lanes.get(int(rest[4:]), rest[4:])}"
            if rest.isdigit():
                return f"{name} {rest}"
            return name
    return key


def _value_at(series: dict, key: str, t: int) -> int:
    """Senaste provet med tid ≤ t (tidsserierna har prover var 3:e–5:e minut plus ett vid slutet)."""
    value = 0
    for ts, v in zip(series.get("t", []), series.get(key, [])):
        if ts > t:
            break
        value = v
    return value


def souls_chart(players: list[dict], duration: int, objectives: list[dict], mid_boss: list[dict]) -> dict:
    """SVG-data för souls-skillnaden (Lag 1 minus Lag 2) över tid."""
    times = sorted({0, duration, *(t for p in players for t in p["series"].get("t", []) if t <= duration)})
    points = []
    for t in times:
        worth = [0, 0]
        kills = [0, 0]
        for p in players:
            if p["team"] in (0, 1):
                worth[p["team"]] += _value_at(p["series"], "net_worth", t)
                kills[p["team"]] += _value_at(p["series"], "kills", t)
        points.append({"t": t, "diff": worth[0] - worth[1], "worth": worth, "kills": kills})
    span = max([abs(p["diff"]) for p in points] + [1000])
    mid = CHART_H / 2
    scale = (mid - CHART_PAD) / span

    def x(t):
        return round(CHART_W * t / max(duration, 1), 1)

    def y(diff):
        return round(mid - diff * scale, 1)

    line = " ".join(f"{x(p['t'])},{y(p['diff'])}" for p in points)
    area = f"M{x(0)},{mid} L{line} L{x(duration)},{mid} Z"
    for p in points:
        p["x"], p["y"] = x(p["t"]), y(p["diff"])
        lead = p["diff"]
        p["label"] = (f"{clock(p['t'])}: jämnt" if not lead else
                      f"{clock(p['t'])}: {TEAM_NAMES[0 if lead > 0 else 1]} leder med {short(abs(lead))} souls")
    step = 300 if duration <= 2400 else 600
    ticks = [{"x": x(t), "label": clock(t)} for t in range(0, duration + 1, step)]
    markers = [
        {"x": x(o["t"]), "team": 1 - o["team"], "label": f"{clock(o['t'])}: {TEAM_NAMES[1 - o['team']]} fällde "
                                                         f"{TEAM_NAMES[o['team']]}s {o['label']}"}
        for o in objectives if o["team"] in (0, 1)
    ] + [
        {"x": x(b["t"]), "team": b["team_claimed"], "boss": True,
         "label": f"{clock(b['t'])}: Mid Boss, belöningen togs av {TEAM_NAMES[b['team_claimed']]}"}
        for b in mid_boss if b.get("team_claimed") in (0, 1) and b.get("t")
    ]
    return {
        "w": CHART_W, "h": CHART_H, "mid": mid, "area": area, "line": line, "points": points, "ticks": ticks,
        "markers": markers, "span": short(span), "final": points[-1] if points else None,
        "peak": [max((p["diff"] for p in points), default=0), -min((p["diff"] for p in points), default=0)],
    }


def build(data: dict, public: dict[int, dict], heroes: dict[int, dict], items: dict[int, dict],
          names: dict[int, str] | None = None, hidden: set[int] | None = None) -> dict:
    """Allt matchsidan visar. `public` = {account_id: {name, ...}} för offentliga medlemmar i matchen,
    `names` = Steam-namn för övriga, `hidden` = medlemmar som valt privat."""
    names, hidden = names or {}, hidden or set()
    duration = max(data["duration_s"], 1)
    minutes = duration / 60
    lanes = {lane: i + 1 for i, lane in enumerate(sorted({
        int(o["objective"].split("Lane")[1]) for o in data["objectives"]
        if "Lane" in (o["objective"] or "") and o["objective"].split("Lane")[1].isdigit()
    }))}
    objectives = [{**o, "label": _objective_label(o["objective"] or "?", lanes), "clock": clock(o["t"])}
                  for o in data["objectives"]]

    by_slot = {}
    players = []
    for raw in data["players"]:
        f = raw["final"]
        member = public.get(raw["account_id"])
        shots = f["shots_hit"] + f["shots_missed"]
        build_items = {}
        purchases = []
        for it in raw["items"]:
            info = items.get(it["id"])
            if not info:
                continue  # förmågor och uppgraderingar av förmågor loggas också som köp
            purchases.append({**it, "clock": clock(it["t"]), "sold_clock": clock(it["sold"]) if it["sold"] else None,
                              "info": info})
            if not it["sold"]:
                build_items[it["id"]] = {**info, "id": it["id"], "t": it["t"]}
            else:
                build_items.pop(it["id"], None)
        hero = heroes.get(raw["hero_id"]) or {"name": f"Hero #{raw['hero_id']}", "image": None, "color": None}
        # Ingen spelares namn eller konto-ID i koden: den kan kopieras för alla tolv, även främlingar.
        code = build_code.encode(
            raw["hero_id"] or 0, f"{hero['name']}, match {data['match_id']}",
            f"Köpordningen från match {data['match_id']} ({raw['kills']}/{raw['deaths']}/{raw['assists']}, "
            f"{'vinst' if raw['team'] == data['winning_team'] else 'förlust'}). Kopierad från Deadlock Sveriges matchsida.",
            build_code.phases(purchases),
        )
        sources = [(label, f.get(key, 0)) for key, label in SOUL_SOURCES]
        other = max(raw["net_worth"] - sum(v for _, v in sources), 0)
        p = {
            **raw,
            "member": member,
            "name": (member.get("name") or "Namnlös spelare") if member else None,
            # Övriga spelare: Steam-namn och länk till spelarsidan. Privata medlemmar: inget namn, ingen länk.
            "other": not member and raw["account_id"] not in hidden and bool(raw["account_id"]),
            "other_name": names.get(raw["account_id"]) or "Okänd spelare",
            "hero": hero,
            "won": raw["team"] == data["winning_team"],
            "level": f["level"],
            "kd": raw["kills"] / max(raw["deaths"], 1),
            "kda": (raw["kills"] + raw["assists"]) / max(raw["deaths"], 1),
            "souls_min": raw["net_worth"] / minutes,
            "lh_min": raw["last_hits"] / minutes,
            "damage_min": f["player_damage"] / minutes,
            "accuracy": _pct(f["shots_hit"], shots),
            "hero_hit": raw["custom"].get("hero_hit_rate"),
            "headshot": _pct(f["hero_bullets_hit_crit"], f["hero_bullets_hit"]),
            "incoming_hit": raw["custom"].get("incoming_hit_rate"),
            "parry_miss": raw["custom"].get("parry_miss"),
            "unspent": raw["custom"]["unspent_gold_minutes"] / minutes if "unspent_gold_minutes" in raw["custom"] else None,
            "comeback": raw["custom"].get("comeback_gold"),
            "time_dead": sum(d["dead_s"] for d in raw["death_log"]),
            "healing_given": f["teammate_healing"] + f["teammate_barriering"],
            "sources": sources + [("Other", other)],
            "build": sorted(build_items.values(), key=lambda i: (SLOT_ORDER.get(i["slot"], 9), i["t"])),
            "purchases": purchases,
            "build_code": code,
        }
        players.append(p)
        by_slot[raw["slot"]] = p

    teams = []
    for team in (0, 1):
        roster = [p for p in players if p["team"] == team]
        tot = {k: sum(p[k] for p in roster) for k in ("kills", "deaths", "assists", "net_worth", "last_hits", "time_dead")}
        for k in ("player_damage", "player_damage_taken", "boss_damage", "healing_given", "self_healing"):
            tot[k] = sum(p["final"].get(k, 0) if k in p["final"] else p[k] for p in roster)
        tot["objectives"] = sum(1 for o in objectives if o["team"] == 1 - team)
        for p in roster:
            p["participation"] = _pct(p["kills"] + p["assists"], tot["kills"])
            p["damage_share"] = _pct(p["final"]["player_damage"], tot["player_damage"])
        teams.append({"team": team, "name": TEAM_NAMES[team], "won": team == data["winning_team"],
                      "players": roster, "total": tot, "badge": data["average_badge"][team],
                      "ours": any(p["member"] for p in roster)})

    # Dödsmatris: vem i laget dödade vem i det andra laget
    kills_by = defaultdict(int)
    for p in players:
        for d in p["death_log"]:
            killer = by_slot.get(d["killer_slot"])
            if killer:
                kills_by[(killer["slot"], p["slot"])] += 1
    matrices = []
    for team in teams:
        enemy = teams[1 - team["team"]]["players"]
        top = max([kills_by[(k["slot"], v["slot"])] for k in team["players"] for v in enemy] + [1])
        matrices.append({
            "team": team, "victims": enemy,
            "rows": [{"killer": k, "cells": [kills_by[(k["slot"], v["slot"])] for v in enemy]} for k in team["players"]],
            "max": top,
        })

    max_worth = max([p["net_worth"] for p in players] + [1])
    comparisons = [
        (label, teams[0]["total"][key], teams[1]["total"][key], fmt)
        for label, key, fmt in (
            ("Kills", "kills", str), ("Souls", "net_worth", short), ("Hero damage", "player_damage", short),
            ("Team healing", "healing_given", short), ("Objective damage", "boss_damage", short),
            ("Objectives destroyed", "objectives", str), ("Time dead", "time_dead", clock),
        )
    ]
    ours = [t for t in teams if t["ours"]]
    if len(ours) == 2:
        verdict = "Civil war: vi spelade mot varandra, så någon av oss förlorade garanterat."
    elif ours and ours[0]["won"]:
        verdict = "Vinst. Ingen vet riktigt hur, men vi tar den."
    elif ours:
        verdict = "Förlust. Det händer. Ganska ofta, faktiskt."
    else:
        verdict = None

    return {
        "match_id": data["match_id"], "duration": clock(duration), "duration_s": duration,
        "match_mode": data["match_mode"], "game_mode": data["game_mode"], "not_scored": data["not_scored"],
        "winner": TEAM_NAMES[data["winning_team"]] if data["winning_team"] in (0, 1) else None,
        "verdict": verdict, "teams": teams, "players": players,
        "banned": [heroes.get(h) or {"name": f"Hero #{h}", "image": None} for h in data["banned_hero_ids"]],
        "objectives": objectives,
        "chart": souls_chart(players, duration, objectives, data.get("mid_boss") or []),
        "matrices": matrices,
        "comparisons": [{"label": l, "a": a, "b": b, "a_text": f(a), "b_text": f(b),
                         "share": round(100 * a / (a + b)) if a + b else 50} for l, a, b, f in comparisons],
        "max_worth": max_worth,
        "source_names": [label for _, label in SOUL_SOURCES] + ["Other"],
    }
