"""Skriver ut råsvar från Deadlock API så att du kan verifiera fält och matchlägen.

Användning: python scripts/probe.py <konto-id, SteamID64 eller profil-länk>
Tips: titta särskilt på game_mode och match_mode i matchhistoriken (se ALLOWED_* i deadlock_api.py).
"""
import asyncio
import collections
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import deadlock_api as d  # noqa: E402
import stats  # noqa: E402
from config import settings  # noqa: E402


def show(title, data, limit=1800):
    print(f"\n=== {title}")
    print(json.dumps(data, indent=2, ensure_ascii=False)[:limit])


async def main(raw: str):
    acc = stats.parse_account_id(raw)
    if acc is None:
        raise SystemExit("Kunde inte tolka konto-ID")
    api = d.DeadlockAPI(settings.api_key)
    try:
        try:
            hist = await api._get(d.HISTORY_PATH.format(account_id=acc))
            show(f"MATCHHISTORIK ({len(hist)} rader), första raden", hist[:1])
            modes = collections.Counter((m.get("game_mode"), m.get("match_mode"), m.get("player_match_outcome")) for m in hist)
            print("\n(game_mode, match_mode, player_match_outcome) -> antal:")
            for k, v in modes.most_common():
                print("  ", k, v)
            kept, rejected = await api.match_history(acc)
            print(f"Räknas av boten: {len(kept)} av {len(hist)} ({len(rejected)} filtrerade)")
        except Exception as e:
            print("MATCHHISTORIK FEL:", e)
        for name, path, params in (
            ("RANK (enskild)", d.RANK_PATH.format(account_id=acc), None),
            ("RANK (batch)", d.RANKS_BATCH_PATH, {"account_ids": str(acc)}),
        ):
            try:
                show(name, await api._get(path, params))
            except Exception as e:
                print(f"{name} FEL:", e)
        try:
            rows = await api._get(d.HERO_STATS_PATH, {"account_ids": str(acc)})
            slim = [{k: v for k, v in r.items() if k != "matches"} for r in rows[:2]]
            show(f"HJÄLTESTATISTIK ({len(rows)} hjältar), två första (utan matchlistan)", slim, 2500)
        except Exception as e:
            print("HJÄLTESTATISTIK FEL:", e)
        try:
            heroes = await api.hero_names()
            print(f"\n=== HJÄLTENAMN: {len(heroes)} st, t.ex. {list(heroes.items())[:4]}")
        except Exception as e:
            print("HJÄLTENAMN FEL:", e)
        try:
            show("NAMNSÖKNING 'a' (fältkontroll)", (await api._get(d.STEAM_SEARCH_PATH, {"search_query": "a", "limit": 1}))[:1], 900)
        except Exception as e:
            print("NAMNSÖKNING FEL:", e)
    finally:
        await api.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    asyncio.run(main(sys.argv[1]))
