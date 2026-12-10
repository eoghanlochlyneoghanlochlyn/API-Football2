#!/usr/bin/env python3
"""Read-only schema inspection for BSD match 601043; no Telegram messages are sent."""
import json
import os
from pathlib import Path
from urllib.request import Request, urlopen

BASE = "https://sports.bzzoiro.com/api/v2"
TOKEN = os.environ["BZZOIRO_API_KEY"].strip()
MATCH_ID = 601043


def get(path):
    req = Request(
        BASE + path,
        headers={"Accept": "application/json", "Authorization": f"Token {TOKEN}",
                 "User-Agent": "API-Football2-schema-inspector/1.0"},
    )
    with urlopen(req, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


detail = get(f"/events/{MATCH_ID}/")
availability = get(f"/events/{MATCH_ID}/availability/")
lineups = get(f"/events/{MATCH_ID}/lineups/")
player_stats = get(f"/events/{MATCH_ID}/player-stats/")

report = {
    "match_id": MATCH_ID,
    "detail_keys": sorted(detail.keys()) if isinstance(detail, dict) else type(detail).__name__,
    "home_team": detail.get("home_team") if isinstance(detail, dict) else None,
    "away_team": detail.get("away_team") if isinstance(detail, dict) else None,
    "home_team_id": detail.get("home_team_id") if isinstance(detail, dict) else None,
    "away_team_id": detail.get("away_team_id") if isinstance(detail, dict) else None,
    "availability": availability,
    "lineups": lineups,
    "player_stats": player_stats,
}
Path("reports").mkdir(exist_ok=True)
Path("reports/match-api-inspection.json").write_text(
    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
)
rows = player_stats
if isinstance(rows, dict):
    for key in ("players", "player_stats", "stats", "results", "data"):
        if isinstance(rows.get(key), list):
            rows = rows[key]
            break
print("Detail keys:", report["detail_keys"])
print("Home team object:", json.dumps(report["home_team"], ensure_ascii=False)[:1200])
print("Away team object:", json.dumps(report["away_team"], ensure_ascii=False)[:1200])
print("Lineups root keys:", sorted(lineups.keys()) if isinstance(lineups, dict) else type(lineups).__name__)
print("Lineups payload preview:", json.dumps(lineups, ensure_ascii=False)[:3500])
print("Player-stats root keys:", sorted(player_stats.keys()) if isinstance(player_stats, dict) else type(player_stats).__name__)
print("Player-stats row count:", len(rows) if isinstance(rows, list) else "not a list")
if isinstance(rows, list):
    for index, row in enumerate(rows[:4]):
        print(f"Player row {index+1}:", json.dumps(row, ensure_ascii=False)[:2200])
print("Saved reports/match-api-inspection.json")
