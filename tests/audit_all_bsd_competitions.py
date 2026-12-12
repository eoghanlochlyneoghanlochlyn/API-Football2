#!/usr/bin/env python3
"""Exhaustive read-only inventory of competitions exposed by BSD Football API v2."""
from __future__ import annotations
import csv, json, os, sys, time
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE = "https://sports.bzzoiro.com/api/v2"
KEY = os.getenv("BZZOIRO_API_KEY", "").strip()
OUT_JSON = os.getenv("REPORT_JSON", "reports/bsd-all-competitions.json")
OUT_CSV = os.getenv("REPORT_CSV", "reports/bsd-all-competitions.csv")
TIMEOUT = 35
PAGE_SIZE = 200
MAX_RETRIES = 3

def api(path, params=None):
    url = BASE + path + (("?" + urlencode(params)) if params else "")
    req = Request(url, headers={"Authorization": f"Token {KEY}", "Accept": "application/json",
                                "User-Agent": "Hooshball-BSD-Competition-Catalogue-Audit/1.0"})
    last_error = None
    for attempt in range(MAX_RETRIES):
        try:
            with urlopen(req, timeout=TIMEOUT) as response:
                raw = response.read()
                return {"http_status": response.status,
                        "data": json.loads(raw.decode("utf-8")) if raw else {},
                        "url": url}
        except HTTPError as exc:
            try: body = json.loads(exc.read().decode("utf-8"))
            except Exception: body = {}
            if exc.code in (429, 500, 502, 503, 504) and attempt + 1 < MAX_RETRIES:
                time.sleep(1.5 * (attempt + 1))
                continue
            return {"http_status": exc.code, "error": body or str(exc.reason), "url": url}
        except (URLError, TimeoutError, OSError) as exc:
            last_error = type(exc).__name__ + ": " + str(exc)[:250]
            if attempt + 1 < MAX_RETRIES:
                time.sleep(1.5 * (attempt + 1))
    return {"http_status": None, "error": last_error or "unknown network error", "url": url}

def list_rows(payload, keys):
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if not isinstance(payload, dict):
        return []
    for key in keys:
        value = payload.get(key)
        if isinstance(value, list):
            return [x for x in value if isinstance(x, dict)]
    return []

def data_object(result):
    data = result.get("data")
    return data if isinstance(data, dict) else {}

def paginate_leagues(include_inactive):
    collected, pages, offset = [], [], 0
    while True:
        params = {"limit": PAGE_SIZE, "offset": offset}
        if include_inactive:
            params["include_inactive"] = "true"
        result = api("/leagues/", params)
        data = result.get("data")
        page = list_rows(data, ("results", "leagues", "data"))
        pages.append({"offset": offset, "status": result.get("http_status"),
                      "returned": len(page),
                      "count": data.get("count") if isinstance(data, dict) else None,
                      "error": result.get("error")})
        if result.get("http_status") != 200:
            break
        if not page:
            break
        collected.extend(page)
        total = data.get("count") if isinstance(data, dict) else None
        offset += len(page)
        if len(page) < PAGE_SIZE or (isinstance(total, int) and offset >= total):
            break
        if offset > 100000:
            break
    return {"results": collected, "pages": pages}

def get_name(record):
    return str(record.get("name") or record.get("league_name") or record.get("title") or "")

def main():
    if not KEY:
        raise RuntimeError("Missing BZZOIRO_API_KEY")
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "provider": "BSD Football API v2",
        "base_url": BASE,
        "read_only": True,
        "telegram_messages_sent": 0,
        "methodology": [
            "Fetched the full default leagues catalogue (active/synced competitions).",
            "Fetched the catalogue again with include_inactive=true (also includes competitions no longer synced).",
            "Deduplicated by competition ID.",
            "For every competition, queried its profile, all seasons and current season.",
            "For every current season with an ID, queried the events endpoint and recorded the API count and a sample event.",
            "An entry in the catalogue proves it is listed; non-zero current-season event count is stronger evidence of match data currently exposed."
        ],
        "sections": {}
    }

    active = paginate_leagues(False)
    all_including_inactive = paginate_leagues(True)
    report["sections"]["active_catalogue"] = active
    report["sections"]["catalogue_including_inactive"] = all_including_inactive

    merged = {}
    for item in active["results"]:
        if item.get("id") is not None:
            merged[str(item["id"])] = {"record": item, "listed_active": True, "listed_with_inactive": False}
    for item in all_including_inactive["results"]:
        if item.get("id") is not None:
            key = str(item["id"])
            if key not in merged:
                merged[key] = {"record": item, "listed_active": False, "listed_with_inactive": True}
            else:
                merged[key]["listed_with_inactive"] = True
                merged[key]["record_including_inactive"] = item

    entries = list(merged.items())
    print("CATALOGUE_ACTIVE_COUNT:", len(active["results"]))
    print("CATALOGUE_INCLUDE_INACTIVE_COUNT:", len(all_including_inactive["results"]))
    print("UNIQUE_COMPETITION_IDS:", len(entries))

    detailed = {}
    summary_rows = []
    errors = []

    for index, (competition_id, info) in enumerate(entries, start=1):
        record = info["record"]
        profile = api(f"/leagues/{competition_id}/")
        seasons_response = api(f"/leagues/{competition_id}/seasons/")
        current_response = api(f"/leagues/{competition_id}/season/")

        season_payload = seasons_response.get("data")
        seasons = list_rows(season_payload, ("results", "seasons", "data"))
        current = current_response.get("data")
        if isinstance(current, list):
            current = current[0] if current else None
        if not isinstance(current, dict):
            current = None

        # Some providers return a current season in the seasons list but no dedicated current-season object.
        if current is None:
            current = next((s for s in seasons if s.get("is_current") or s.get("current")), None)

        current_id = current.get("id") if current else None
        events_result = None
        event_count = None
        sample_event = None
        if current_id is not None:
            events_result = api("/events/", {"league_id": competition_id,
                                               "season_id": current_id, "limit": 1, "offset": 0})
            event_data = events_result.get("data")
            if isinstance(event_data, dict):
                event_count = event_data.get("count")
                sample = list_rows(event_data, ("results", "events", "matches"))
                sample_event = sample[0] if sample else None
            else:
                sample = list_rows(event_data, ("results", "events", "matches"))
                sample_event = sample[0] if sample else None
                event_count = len(sample) if events_result.get("http_status") == 200 else None

        # Preserve raw responses, including HTTP status and API errors, for independent verification.
        detail = {
            "catalogue_record": record,
            "listed_active": info["listed_active"],
            "listed_with_include_inactive": info["listed_with_inactive"],
            "profile": profile,
            "seasons": seasons_response,
            "current_season": current_response,
            "current_season_event_probe": events_result,
            "parsed": {
                "name": get_name(record),
                "country": record.get("country") or record.get("country_name"),
                "type": record.get("type") or record.get("competition_type"),
                "is_active": record.get("is_active", record.get("active")),
                "season_count": len(seasons),
                "current_season": current,
                "current_season_event_count": event_count,
                "sample_event": sample_event
            }
        }
        detailed[competition_id] = detail
        parsed = detail["parsed"]
        row = {
            "id": competition_id,
            "name": parsed["name"],
            "country": parsed["country"] or "",
            "type": parsed["type"] or "",
            "is_active": parsed["is_active"],
            "listed_active": info["listed_active"],
            "listed_with_include_inactive": info["listed_with_inactive"],
            "season_count": len(seasons),
            "current_season_id": current_id or "",
            "current_season_name": (current or {}).get("name", ""),
            "current_season_year": (current or {}).get("year", ""),
            "current_season_event_count": event_count if event_count is not None else "",
            "profile_http": profile.get("http_status"),
            "seasons_http": seasons_response.get("http_status"),
            "current_season_http": current_response.get("http_status"),
            "events_http": events_result.get("http_status") if events_result else ""
        }
        summary_rows.append(row)

        for label, response in (("profile", profile), ("seasons", seasons_response),
                                ("current_season", current_response),
                                ("events", events_result or {})):
            if response and response.get("http_status") != 200:
                errors.append({"competition_id": competition_id, "competition": row["name"],
                               "endpoint": label, "http_status": response.get("http_status"),
                               "error": response.get("error")})
        if index % 10 == 0:
            print(f"PROGRESS: {index}/{len(entries)} competitions inspected")

    summary_rows.sort(key=lambda x: ((x["country"] or "ZZZ").lower(), x["name"].lower(), x["id"]))
    report["sections"]["competition_details"] = detailed
    report["sections"]["summary"] = {
        "active_catalogue_count": len(active["results"]),
        "include_inactive_catalogue_count": len(all_including_inactive["results"]),
        "unique_competition_count": len(entries),
        "duplicate_ids_removed": (len(active["results"]) + len(all_including_inactive["results"]) - len(entries)),
        "competitions_with_current_season": sum(1 for r in summary_rows if r["current_season_id"]),
        "competitions_with_nonzero_current_season_events": sum(
            1 for r in summary_rows if isinstance(r["current_season_event_count"], int)
            and r["current_season_event_count"] > 0),
        "competitions_with_zero_current_season_events": sum(
            1 for r in summary_rows if r["current_season_event_count"] == 0),
        "competitions_where_event_probe_failed": sum(1 for r in summary_rows if r["events_http"] not in ("", 200)),
        "http_errors": len(errors),
        "errors": errors,
        "competitions": summary_rows
    }

    os.makedirs(os.path.dirname(OUT_JSON) or ".", exist_ok=True)
    os.makedirs(os.path.dirname(OUT_CSV) or ".", exist_ok=True)
    with open(OUT_JSON, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    with open(OUT_CSV, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(summary_rows[0].keys()) if summary_rows else [])
        if summary_rows:
            writer.writeheader()
            writer.writerows(summary_rows)

    summary = report["sections"]["summary"]
    print("AUDIT_STATUS: completed")
    for key in ("active_catalogue_count", "include_inactive_catalogue_count",
                "unique_competition_count", "competitions_with_current_season",
                "competitions_with_nonzero_current_season_events",
                "competitions_with_zero_current_season_events",
                "competitions_where_event_probe_failed", "http_errors"):
        print(f"{key.upper()}: {summary[key]}")
    print("COMPETITIONS_BEGIN")
    for row in summary_rows:
        print(json.dumps(row, ensure_ascii=False))
    print("COMPETITIONS_END")
    print("REPORT_JSON:", OUT_JSON)
    print("REPORT_CSV:", OUT_CSV)
    return 0 if active["pages"] and active["pages"][0]["status"] == 200 else 1

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print("AUDIT_ERROR:", type(exc).__name__, str(exc)[:500], file=sys.stderr)
        raise SystemExit(1)
