from __future__ import annotations

import json
from typing import Any

from sofascore_scraper.client import Client, endpoints

client = Client()
results: list[dict[str, Any]] = []


def check(name: str, path: str, expected_key: str | None = None) -> Any:
    print(f"\n{'=' * 68}\n{name}\nGET {client.url(path)}")
    outcome = client.get_sync(path, retries=1, timeout=20)
    status = getattr(outcome, "status", "unknown")
    http_status = getattr(outcome, "http_status", None)
    reason = getattr(outcome, "reason", None)
    via = getattr(outcome, "via", None)
    data = getattr(outcome, "data", None)

    ok = status == "ok" and isinstance(data, dict)
    if ok and expected_key:
        ok = expected_key in data
    print(
        f"Result: {'PASS' if ok else 'FAIL'} | "
        f"status={status} | HTTP={http_status} | reason={reason} | via={via}"
    )
    if isinstance(data, dict):
        print(f"Top-level keys: {', '.join(list(data.keys())[:18])}")
    results.append({
        "name": name,
        "ok": bool(ok),
        "status": status,
        "http_status": http_status,
        "reason": reason,
        "via": via,
    })
    return data if ok else None


def main() -> int:
    # Core API availability: live events and multiple tournament season indexes.
    live = check(
        "1. Live football events",
        endpoints.live_events("football"),
        "events",
    )
    pl_seasons = check(
        "2. Premier League seasons",
        endpoints.seasons(17),
        "seasons",
    )
    laliga_seasons = check(
        "3. LaLiga seasons",
        endpoints.seasons(8),
        "seasons",
    )
    superlig_seasons = check(
        "4. Turkish Super Lig seasons",
        endpoints.seasons(52),
        "seasons",
    )

    # Table endpoint: use the newest season ID returned by the real API.
    if pl_seasons and pl_seasons.get("seasons"):
        season_id = pl_seasons["seasons"][0].get("id")
        if season_id:
            check(
                "5. Premier League current-season standings",
                f"/unique-tournament/17/season/{season_id}/standings/total",
                "standings",
            )
        else:
            results.append({"name": "5. Premier League standings", "ok": False, "reason": "No season ID"})
    else:
        results.append({"name": "5. Premier League standings", "ok": False, "reason": "Seasons unavailable"})

    # Match details: prefer a currently live match; use a known historical event only as fallback.
    event_id = None
    if live and live.get("events"):
        event_id = live["events"][0].get("id")
        if event_id:
            event = live["events"][0]
            home = event.get("homeTeam", {}).get("name", "?")
            away = event.get("awayTeam", {}).get("name", "?")
            print(f"\nSelected live match: {home} vs {away} (ID {event_id})")

    if not event_id:
        event_id = 17018554
        print(f"\nNo live football match returned; checking known historical event ID {event_id}.")

    event_data = check("6. Match details", endpoints.event(event_id))
    if event_data:
        for index, key in enumerate(("statistics", "lineups", "incidents"), start=7):
            check(
                f"{index}. Match {key}",
                endpoints.event_slice(key, event_id),
            )
    else:
        for index, key in enumerate(("statistics", "lineups", "incidents"), start=7):
            results.append({"name": f"{index}. Match {key}", "ok": False, "reason": "Match details unavailable"})

    print("\n" + "=" * 68)
    print("FINAL SUMMARY")
    print(json.dumps(results, ensure_ascii=False, indent=2, default=str))
    passed = sum(1 for item in results if item.get("ok"))
    print(f"\nPassed: {passed}/{len(results)}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
