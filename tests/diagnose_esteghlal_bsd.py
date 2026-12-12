#!/usr/bin/env python3
"""Read-only BSD API audit for Esteghlal: save every useful response; never contact Telegram."""
from __future__ import annotations
import concurrent.futures, json, os, re, sys, time
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE = "https://sports.bzzoiro.com/api/v2"
KEY = os.getenv("BZZOIRO_API_KEY", "").strip()
OUT = os.getenv("REPORT_PATH", "reports/esteghlal-bsd-audit.json")
TEAM_SEARCHES = ["Esteghlal", "Esteghlal FC", "Esteghlal Tehran", "Esteghlal Khuzestan"]
MAX_MATCH_DETAILS = int(os.getenv("MAX_MATCH_DETAILS", "25"))
MAX_PLAYER_DETAILS = int(os.getenv("MAX_PLAYER_DETAILS", "80"))
TIMEOUT = 35

def api(path, params=None):
    url = BASE + path + (("?" + urlencode(params)) if params else "")
    req = Request(url, headers={"Authorization": f"Token {KEY}", "Accept": "application/json",
                                "User-Agent": "Hooshball-BSD-Team-Audit/1.0"})
    try:
        with urlopen(req, timeout=TIMEOUT) as r:
            raw = r.read()
            return {"http_status": r.status, "data": json.loads(raw.decode("utf-8")) if raw else {}}
    except HTTPError as e:
        try: body = json.loads(e.read().decode("utf-8"))
        except Exception: body = {}
        return {"http_status": e.code, "error": body or str(e.reason)}
    except (URLError, TimeoutError, OSError) as e:
        return {"http_status": None, "error": type(e).__name__ + ": " + str(e)[:250]}

def rows(payload):
    if isinstance(payload, list): return [x for x in payload if isinstance(x, dict)]
    if not isinstance(payload, dict): return []
    for k in ("results", "data", "teams", "players", "fixtures", "events", "matches", "squad", "leagues", "seasons"):
        v = payload.get(k)
        if isinstance(v, list): return [x for x in v if isinstance(x, dict)]
    return []

def paginate(path, params=None, page_size=200, max_pages=100):
    all_rows, meta, offset = [], [], 0
    for _ in range(max_pages):
        p = dict(params or {}); p.update(limit=page_size, offset=offset)
        result = api(path, p); data = result.get("data")
        meta.append({"offset": offset, "http_status": result.get("http_status"),
                     "error": result.get("error"), "count": data.get("count") if isinstance(data, dict) else None})
        page = rows(data)
        if result.get("http_status") != 200 or not page: break
        all_rows.extend(page)
        total = data.get("count") if isinstance(data, dict) else None
        offset += len(page)
        if len(page) < page_size or (isinstance(total, int) and offset >= total): break
    return {"results": all_rows, "pages": meta}

def name(obj):
    if isinstance(obj, dict): return str(obj.get("name") or obj.get("team_name") or "")
    return str(obj or "")

def unique(items, key):
    out, seen = [], set()
    for x in items:
        v = x.get(key)
        if v is not None and str(v) not in seen: seen.add(str(v)); out.append(x)
    return out

def main():
    if not KEY: raise RuntimeError("Missing BZZOIRO_API_KEY")
    report = {"generated_at": datetime.now(timezone.utc).isoformat(), "provider": "BSD Football API v2",
              "team_query": "Esteghlal", "telegram_messages_sent": 0, "sections": {}, "errors": []}
    # Search all plausible names, preserve raw payloads and deduplicate team records.
    searches = {}
    teams = []
    for q in TEAM_SEARCHES:
        r = api("/teams/", {"name": q, "gender": "M", "limit": 100, "offset": 0})
        searches[q] = r
        teams.extend(rows(r.get("data")))
    teams = unique(teams, "id")
    report["sections"]["team_search"] = {"queries": searches, "unique_candidates": teams}
    # Prefer exact senior-club names; keep other candidates visible rather than silently mixing clubs.
    exact = [t for t in teams if name(t).strip().lower() in {"esteghlal", "esteghlal fc", "esteghlal tehran"}]
    chosen = exact[0] if exact else (teams[0] if len(teams) == 1 else None)
    if chosen is None:
        report["status"] = "team_not_uniquely_identified"
        report["candidate_summary"] = [{"id": t.get("id"), "name": name(t), "gender": t.get("gender")} for t in teams]
    else:
        tid = chosen.get("id")
        report["team"] = {"id": tid, "name": name(chosen), "search_record": chosen}
        # Team-level endpoints.
        paths = {
            "profile": f"/teams/{tid}/",
            "squad": f"/teams/{tid}/squad/",
            "squad_recent_90d": f"/teams/{tid}/squad/",
            "form_last_40": f"/teams/{tid}/form/",
            "social": f"/teams/{tid}/social/",
            "transfers": "/transfers/",
            "events_by_team_id": "/events/",
            "fixtures_endpoint": f"/teams/{tid}/fixtures/",
            "events_by_team_name": "/events/",
            "fixtures_default": f"/teams/{tid}/fixtures/",
            "transfer_ledger": "/transfers/ledger/",
            "transfer_routes": "/transfers/routes/",
            "team_rating": f"/ratings/{tid}/",
        }
        def call_team(item):
            key, path = item
            if key == "squad_recent_90d": return key, api(path, {"played_within_days": 90})
            if key == "form_last_40": return key, api(path, {"last": 40})
            if key == "social": return key, api(path, {"limit": 100})
            if key == "transfers": return key, api(path, {"team_id": tid, "limit": 200, "offset": 0})
            if key == "events_by_team_id": return key, paginate(path, {"team_id": tid})
            if key == "fixtures_endpoint": return key, paginate(path, {"date_from": "2024-01-01", "date_to": "2027-12-31"})
            if key == "events_by_team_name": return key, paginate(path, {"team_name": "Esteghlal"})
            if key == "fixtures_default": return key, paginate(path)
            if key == "transfer_ledger": return key, api(path, {"team_id": tid})
            if key == "transfer_routes": return key, api(path, {"team_id": tid, "min_moves": 1})
            if key == "team_rating": return key, api(path)
            return key, api(path)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            for k, v in pool.map(call_team, paths.items()): report["sections"][k] = v

        fixtures_a = report["sections"]["events_by_team_id"]
        fixtures_b = report["sections"]["fixtures_endpoint"]
        event_rows = []
        for source in (fixtures_a, fixtures_b, report["sections"]["events_by_team_name"], report["sections"]["fixtures_default"]):
            if isinstance(source, dict):
                event_rows.extend(rows(source.get("results", [])))
        event_rows = unique(event_rows, "id")
        event_rows.sort(key=lambda e: str(e.get("event_date") or e.get("date") or ""), reverse=True)
        report["sections"]["fixture_summary"] = {
            "total_unique_matches_returned": len(event_rows),
            "finished": sum(1 for e in event_rows if str(e.get("status", "")).lower() == "finished"),
            "upcoming": sum(1 for e in event_rows if str(e.get("status", "")).lower() == "upcoming"),
            "other_statuses": sorted({str(e.get("status")) for e in event_rows}),
            "matches": event_rows,
        }
        # Pull full match detail and all useful subresources for the most recent fixtures.
        def event_bundle(e):
            eid = e.get("id")
            if eid is None: return None
            bundle = {"list_record": e}
            for label, suffix in (("detail", ""), ("availability", "availability/"), ("lineups", "lineups/"),
                                  ("stats", "stats/"), ("incidents", "incidents/"),
                                  ("player_stats", "player-stats/"), ("h2h", "h2h/"),
                                  ("commentary", "commentary/")):
                bundle[label] = api(f"/events/{eid}/{suffix}")
            return str(eid), bundle
        selected = event_rows[:MAX_MATCH_DETAILS]
        event_bundles = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            for result in pool.map(event_bundle, selected):
                if result: event_bundles[result[0]] = result[1]
        report["sections"]["recent_match_deep_data"] = {
            "requested": len(selected), "matches": event_bundles,
            "note": "Each match includes detail, availability, lineups, stats, incidents, player stats, H2H and commentary responses."
        }
        # Derive season/league IDs from fixture data and query team season totals.
        season_ids, league_ids = set(), set()
        for e in event_rows:
            for k in ("season_id",):
                if e.get(k) is not None: season_ids.add(str(e[k]))
            for k in ("league_id",):
                if e.get(k) is not None: league_ids.add(str(e[k]))
            for k in ("season", "league", "competition"):
                obj = e.get(k)
                if isinstance(obj, dict):
                    if obj.get("id") is not None and k == "season": season_ids.add(str(obj["id"]))
                    if obj.get("id") is not None and k in ("league", "competition"): league_ids.add(str(obj["id"]))
        report["sections"]["discovered_competition_ids"] = {"season_ids": sorted(season_ids), "league_ids": sorted(league_ids)}
        # Competition metadata, season catalogue, standings, scorers and best XI.
        competition_data = {}
        def competition_bundle(lid):
            bundle = {"profile": api(f"/leagues/{lid}/"), "seasons": api(f"/leagues/{lid}/seasons/"),
                      "current_season": api(f"/leagues/{lid}/season/")}
            season_rows = rows(bundle["seasons"].get("data"))
            current = bundle["current_season"].get("data")
            season_candidates = []
            if isinstance(current, dict) and current.get("id") is not None:
                season_candidates.append(str(current["id"]))
            for season in season_rows:
                if season.get("id") is not None: season_candidates.append(str(season["id"]))
            season_candidates = list(dict.fromkeys(season_candidates))[:8]
            bundle["season_details"] = {}
            for sid in season_candidates:
                bundle["season_details"][sid] = {
                    "standings": api(f"/leagues/{lid}/standings/", {"season_id": sid}),
                    "top_scorers": api(f"/leagues/{lid}/top/scorers/", {"season_id": sid, "team_id": tid, "limit": 50}),
                    "top_assists": api(f"/leagues/{lid}/top/assists/", {"season_id": sid, "team_id": tid, "limit": 50}),
                    "yellow_cards": api(f"/leagues/{lid}/top/yellowcards/", {"season_id": sid, "team_id": tid, "limit": 50}),
                    "red_cards": api(f"/leagues/{lid}/top/redcards/", {"season_id": sid, "team_id": tid, "limit": 50}),
                    "best_xi": api(f"/leagues/{lid}/bestxi/{sid}/"),
                    "venues": api(f"/leagues/{lid}/venues/", {"season_id": sid}),
                }
            bundle["projections"] = api(f"/leagues/{lid}/projections/")
            return str(lid), bundle
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            for result in pool.map(competition_bundle, sorted(league_ids)):
                competition_data[result[0]] = result[1]
        report["sections"]["competitions"] = competition_data
        season_totals = {}
        for sid in sorted(season_ids):
            season_totals[sid] = api(f"/teams/{tid}/player-stats/", {"season_id": sid})
        report["sections"]["team_player_season_totals"] = season_totals
        # Current squad plus all available player profiles and historical data for a bounded set.
        squad = rows(report["sections"]["squad"].get("data"))
        recent_squad = rows(report["sections"]["squad_recent_90d"].get("data"))
        players = unique(squad + recent_squad, "id")
        report["sections"]["squad_summary"] = {
            "all_squad_count": len(squad), "recent_90d_count": len(recent_squad),
            "player_names": [{"id": p.get("id"), "name": p.get("name"), "position": p.get("position"),
                              "specific_position": p.get("specific_position"), "shirt_number": p.get("shirt_number"),
                              "nationality": p.get("nationality"), "availability": p.get("availability"),
                              "last_played_at": p.get("last_played_at"), "apps_365d": p.get("apps_365d")} for p in players]
        }
        def player_bundle(p):
            pid = p.get("id")
            if pid is None: return None
            return str(pid), {
                "squad_record": p,
                "profile": api(f"/players/{pid}/"),
                "career": api(f"/players/{pid}/career/"),
                "transfers": api(f"/players/{pid}/transfers/"),
                "market_value": api(f"/players/{pid}/market-value/"),
                "stats_recent": api(f"/players/{pid}/stats/", {"team_id": tid}),
                "national_team": api(f"/players/{pid}/national-team/"),
            }
        player_bundles = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            for result in pool.map(player_bundle, players[:MAX_PLAYER_DETAILS]):
                if result: player_bundles[result[0]] = result[1]
        report["sections"]["player_deep_data"] = {
            "requested": len(player_bundles), "available_in_squad": len(players), "players": player_bundles
        }
        report["status"] = "completed"
    os.makedirs(os.path.dirname(OUT) or ".", exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f: json.dump(report, f, ensure_ascii=False, indent=2)
    # Compact console summary; raw payloads are kept in the artifact.
    print("AUDIT_STATUS:", report["status"])
    if report.get("team"): print("TEAM:", report["team"]["name"], "ID:", report["team"]["id"])
    if chosen:
        print("FIXTURES:", report["sections"]["fixture_summary"]["total_unique_matches_returned"])
        print("SQUAD:", report["sections"]["squad_summary"]["all_squad_count"], "players")
        print("PLAYER_PROFILES:", report["sections"]["player_deep_data"]["requested"])
        print("SEASONS:", len(report["sections"]["discovered_competition_ids"]["season_ids"]))
    print("REPORT:", OUT)
    return 0 if report["status"] == "completed" else 2

if __name__ == "__main__":
    try: raise SystemExit(main())
    except Exception as exc:
        print("AUDIT_ERROR:", type(exc).__name__, str(exc)[:500], file=sys.stderr)
        raise SystemExit(1)
