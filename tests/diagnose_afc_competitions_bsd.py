#!/usr/bin/env python3
"""Read-only inventory audit for AFC Champions League Elite and AFC Champions League Two."""
from __future__ import annotations
import json, os, re, sys
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE = "https://sports.bzzoiro.com/api/v2"
KEY = os.getenv("BZZOIRO_API_KEY", "").strip()
OUT = os.getenv("REPORT_PATH", "reports/afc-competitions-audit.json")
TIMEOUT = 35
TARGETS = {
    "afc_champions_league_elite": [
        "AFC Champions League Elite", "AFC Champions League", "Champions League Elite",
        "ACL Elite", "ACLE"
    ],
    "afc_champions_league_two": [
        "AFC Champions League Two", "AFC Champions League 2",
        "Champions League Two", "ACL Two", "ACL2"
    ],
}

def api(path, params=None):
    url = BASE + path + (("?" + urlencode(params)) if params else "")
    req = Request(url, headers={"Authorization": f"Token {KEY}", "Accept": "application/json",
                                "User-Agent": "Hooshball-BSD-AFC-Coverage-Audit/1.0"})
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
    for key in ("results", "data", "leagues", "seasons", "events", "matches", "standings"):
        val = payload.get(key)
        if isinstance(val, list): return [x for x in val if isinstance(x, dict)]
        if isinstance(val, dict):
            for sub in ("results", "data", "leagues", "events", "matches", "standings"):
                if isinstance(val.get(sub), list):
                    return [x for x in val[sub] if isinstance(x, dict)]
    return []

def paginate(path, params=None, page_size=200, max_pages=30):
    collected, pages, offset = [], [], 0
    for _ in range(max_pages):
        q = dict(params or {})
        q.update(limit=page_size, offset=offset)
        result = api(path, q)
        data = result.get("data")
        page = rows(data)
        pages.append({"offset": offset, "http_status": result.get("http_status"),
                      "returned": len(page),
                      "total": data.get("count") if isinstance(data, dict) else None,
                      "error": result.get("error")})
        if result.get("http_status") != 200 or not page:
            break
        collected.extend(page)
        total = data.get("count") if isinstance(data, dict) else None
        offset += len(page)
        if len(page) < page_size or (isinstance(total, int) and offset >= total):
            break
    return {"results": collected, "pages": pages}

def norm(value):
    return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())

def league_name(item):
    return str(item.get("name") or item.get("league_name") or item.get("title") or "")

def main():
    if not KEY:
        raise RuntimeError("Missing BZZOIRO_API_KEY")
    report = {"generated_at": datetime.now(timezone.utc).isoformat(),
              "provider": "BSD Football API v2", "telegram_messages_sent": 0,
              "targets": TARGETS, "sections": {}}

    # Query the complete competition catalogue, including inactive entries.
    catalog = paginate("/leagues/", {"include_inactive": "true"}, page_size=200)
    report["sections"]["league_catalogue"] = catalog
    all_leagues = catalog["results"]
    report["sections"]["catalogue_summary"] = {
        "count_returned": len(all_leagues),
        "names": [{"id": x.get("id"), "name": league_name(x),
                   "country": x.get("country"), "is_active": x.get("is_active")}
                  for x in all_leagues]
    }

    matches = {}
    for key, aliases in TARGETS.items():
        alias_norms = [norm(x) for x in aliases]
        found = []
        for league in all_leagues:
            nm = norm(league_name(league))
            if nm and any(a == nm or a in nm or nm in a for a in alias_norms):
                found.append(league)
        # Keep possible AFC/Asian aliases visible, but do not misclassify unrelated Champions Leagues.
        matches[key] = found

    report["sections"]["target_matches"] = {
        key: [{"id": x.get("id"), "name": league_name(x), "raw": x} for x in found]
        for key, found in matches.items()
    }

    competition_details = {}
    for key, found in matches.items():
        for league in found:
            lid = league.get("id")
            if lid is None:
                continue
            bundle = {
                "profile": api(f"/leagues/{lid}/"),
                "seasons": api(f"/leagues/{lid}/seasons/"),
                "current_season": api(f"/leagues/{lid}/season/"),
            }
            season_list = rows(bundle["seasons"].get("data"))
            current = bundle["current_season"].get("data")
            season_ids = []
            if isinstance(current, dict) and current.get("id") is not None:
                season_ids.append(current["id"])
            season_ids.extend(x.get("id") for x in season_list if x.get("id") is not None)
            season_ids = list(dict.fromkeys(str(x) for x in season_ids))[:5]
            bundle["season_checks"] = {}
            for sid in season_ids:
                events = paginate("/events/", {"league_id": lid, "season_id": sid}, page_size=200)
                season_meta = next((x for x in season_list if str(x.get("id")) == sid), {})
                season_meta = current if isinstance(current, dict) and str(current.get("id")) == sid else season_meta
                detail = {"season_record": season_meta, "events": events,
                          "standings": api(f"/leagues/{lid}/standings/", {"season_id": sid})}
                event_rows = events["results"]
                detail["event_summary"] = {
                    "count": len(event_rows),
                    "statuses": {s: sum(1 for e in event_rows if str(e.get("status", "")).lower() == s)
                                 for s in sorted({str(e.get("status", "")).lower() for e in event_rows})},
                    "sample_events": event_rows[:8],
                }
                deep = {}
                for event in event_rows[:5]:
                    eid = event.get("id")
                    if eid is None:
                        continue
                    deep[str(eid)] = {
                        "list_record": event,
                        "detail": api(f"/events/{eid}/"),
                        "lineups": api(f"/events/{eid}/lineups/"),
                        "stats": api(f"/events/{eid}/stats/"),
                        "incidents": api(f"/events/{eid}/incidents/"),
                    }
                detail["sample_match_details"] = deep
                bundle["season_checks"][sid] = detail
            competition_details[f"{key}:{lid}"] = bundle

    report["sections"]["competition_details"] = competition_details
    report["verdict"] = {}
    for key, aliases in TARGETS.items():
        found = matches[key]
        checked = [v for k, v in competition_details.items() if k.startswith(key + ":")]
        event_count = sum(x.get("event_summary", {}).get("count", 0)
                          for b in checked for x in b.get("season_checks", {}).values())
        report["verdict"][key] = {
            "catalogue_match_count": len(found),
            "matched_competitions": [{"id": x.get("id"), "name": league_name(x)} for x in found],
            "season_checks": sum(len(b.get("season_checks", {})) for b in checked),
            "events_returned_across_checked_seasons": event_count,
            "interpretation": ("competition listed; event availability checked" if found
                               else "no matching competition in the full API league catalogue")
        }

    os.makedirs(os.path.dirname(OUT) or ".", exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print("AUDIT_STATUS: completed")
    print("CATALOGUE_COUNT:", len(all_leagues))
    for key, result in report["verdict"].items():
        print(key, json.dumps(result, ensure_ascii=False))
    print("REPORT:", OUT)
    return 0

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print("AUDIT_ERROR:", type(exc).__name__, str(exc)[:500], file=sys.stderr)
        raise SystemExit(1)
