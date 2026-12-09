from __future__ import annotations

import json
from typing import Any

from sofascore_scraper.client import Client, endpoints
from sofascore_scraper.client.bridge import fetch_api_via_browser_sync

client = Client()
results: list[dict[str, Any]] = []


def check(name: str, path: str, expected_key: str | None = None) -> Any:
    print(f"\n{'=' * 68}\n{name}\nGET {client.url(path)}")

    # First test the normal HTTP route used by the scraper.
    outcome = client.get_sync(path, retries=1, timeout=20)
    status = getattr(outcome, "status", "unknown")
    http_status = getattr(outcome, "http_status", None)
    reason = getattr(outcome, "reason", None)
    via = getattr(outcome, "via", None)
    data = getattr(outcome, "data", None)

    def valid(payload: Any) -> bool:
        return (
            isinstance(payload, dict)
            and (expected_key is None or expected_key in payload)
        )

    if status == "ok" and valid(data):
        print(f"PASS via={via} | HTTP={http_status}")
        results.append({"name": name, "ok": True, "via": via, "http_status": http_status})
        return data

    print(f"HTTP route failed: status={status} | HTTP={http_status} | reason={reason} | via={via}")
    print("Trying the scraper's documented browser bridge for this endpoint...")

    try:
        browser_data = fetch_api_via_browser_sync(path)
        if valid(browser_data):
            print("PASS via=browser bridge")
            results.append({
                "name": name,
                "ok": True,
                "via": "browser",
                "http_status": http_status,
                "http_route_reason": reason,
            })
            return browser_data
        print("Browser bridge returned an unexpected or incomplete response.")
    except Exception as exc:
        print(f"Browser bridge failed: {type(exc).__name__}: {str(exc)[:350]}")

    results.append({
        "name": name,
        "ok": False,
        "via": via,
        "http_status": http_status,
        "reason": reason,
    })
    return None


def main() -> int:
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
    check(
        "3. LaLiga seasons",
        endpoints.seasons(8),
        "seasons",
    )
    check(
        "4. Turkish Super Lig seasons",
        endpoints.seasons(52),
        "seasons",
    )

    if pl_seasons and pl_seasons.get("seasons"):
        season_id = pl_seasons["seasons"][0].get("id")
        if season_id:
            check(
                "5. Premier League standings",
                f"/unique-tournament/17/season/{season_id}/standings/total",
                "standings",
            )
        else:
            results.append({"name": "5. Premier League standings", "ok": False, "reason": "No season ID"})
    else:
        results.append({"name": "5. Premier League standings", "ok": False, "reason": "Seasons unavailable"})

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
        print(f"\nNo live football match returned; checking historical event ID {event_id}.")

    event_data = check("6. Match details", endpoints.event(event_id))
    if event_data:
        for index, key in enumerate(("statistics", "lineups", "incidents"), start=7):
            check(f"{index}. Match {key}", endpoints.event_slice(key, event_id))
    else:
        for index, key in enumerate(("statistics", "lineups", "incidents"), start=7):
            results.append({"name": f"{index}. Match {key}", "ok": False, "reason": "Match details unavailable"})

    print("\n" + "=" * 68)
    print("FINAL SUMMARY")
    print(json.dumps(results, ensure_ascii=False, indent=2, default=str))
    passed = sum(1 for item in results if item.get("ok"))
    print(f"\nPassed: {passed}/{len(results)}")
    print("Successful routes:", ", ".join(sorted({str(x.get("via")) for x in results if x.get("ok")})) or "none")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
