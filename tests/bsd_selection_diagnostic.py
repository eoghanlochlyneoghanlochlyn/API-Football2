#!/usr/bin/env python3
"""Read-only mapping diagnostic: FotMob selection catalog -> BSD competition catalog."""
from __future__ import annotations

import json
import os
import re
import sys
import unicodedata
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from match_selection import load_selection

BASE = "https://sports.bzzoiro.com/api/v2"
TOKEN = os.getenv("BZZOIRO_API_KEY", "").strip()


def norm(value):
    raw = unicodedata.normalize("NFKD", str(value or "").casefold())
    raw = "".join(ch for ch in raw if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", " ", raw).strip()


def get(path, params=None):
    query = urlencode(params or {})
    req = Request(
        BASE + path + ("?" + query if query else ""),
        headers={"Accept": "application/json", "Authorization": f"Token {TOKEN}",
                 "User-Agent": "Hooshball-Mapping-Diagnostic/1.0"},
    )
    with urlopen(req, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def rows(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("results", "leagues", "items", "data"):
            if isinstance(payload.get(key), list):
                return payload[key]
    return []


def main():
    if not TOKEN:
        raise RuntimeError("BZZOIRO_API_KEY is missing")

    config, catalog = load_selection()
    payload = get("/leagues/", {"limit": 200, "offset": 0})
    leagues = [x for x in rows(payload) if isinstance(x, dict)]
    total = payload.get("count", len(leagues)) if isinstance(payload, dict) else len(leagues)
    while len(leagues) < total:
        page = get("/leagues/", {"limit": 200, "offset": len(leagues)})
        more = [x for x in rows(page) if isinstance(x, dict)]
        if not more:
            break
        leagues.extend(more)

    output = []
    for source in catalog.get("competitions", []):
        source_name = source.get("source_name")
        if not source_name:
            output.append({
                "fotmob_id": source.get("id"), "fotmob_name": None,
                "bsd_matches": [], "status": "SOURCE_NAME_MISSING",
            })
            continue
        target = norm(source_name)
        matches = []
        for league in leagues:
            name = str(league.get("name") or league.get("league_name") or league.get("title") or "")
            candidate = norm(name)
            if target == candidate or (target and candidate and (target in candidate or candidate in target)):
                matches.append({
                    "bsd_id": league.get("id", league.get("league_id")),
                    "bsd_name": name,
                    "country": league.get("country", league.get("country_name")),
                })
        output.append({
            "fotmob_id": source.get("id"), "fotmob_name": source_name,
            "mode": source.get("mode"), "stage": source.get("stage"),
            "bsd_matches": matches, "status": "MATCHED" if matches else "NOT_FOUND",
        })

    special = []
    for league in leagues:
        name = str(league.get("name") or league.get("league_name") or "")
        if any(term in norm(name) for term in ("world cup", "qualif", "qualification")):
            special.append({
                "bsd_id": league.get("id", league.get("league_id")),
                "bsd_name": name, "country": league.get("country", league.get("country_name")),
            })

    report = {
        "bsd_league_records": len(leagues),
        "bsd_reported_count": total,
        "fotmob_config_competitions": len(config.get("competitions", [])),
        "mapping": output,
        "world_cup_qualifier_candidates": special,
    }
    out = ROOT / "reports" / "selection-mapping.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for item in output:
        print(f"[{item['status']}] FotMob {item['fotmob_id']} {item['fotmob_name']} -> {item['bsd_matches']}")
    print(f"BSD catalogue records fetched: {len(leagues)} / reported {total}")
    print("Potential World Cup qualifier competitions:")
    for item in special:
        print(f"  {item}")
    print(f"Report: {out}")


if __name__ == "__main__":
    main()
