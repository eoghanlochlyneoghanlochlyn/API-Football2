#!/usr/bin/env python3
"""Read-only diagnostic for the BSD free Football REST API.

The token is read from BZZOIRO_API_KEY and is never printed, persisted, or
included in exception output or request URLs.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from goal_adjudication import disallowed_goal_decisions
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE_URL = "https://sports.bzzoiro.com/api/v2"
TOKEN = os.environ.get("BZZOIRO_API_KEY", "").strip()
TODAY = datetime.now(timezone.utc).date()
REPORT_PATH = Path("reports/bzzoiro-api-test-report.json")
SUMMARY_PATH = os.environ.get("GITHUB_STEP_SUMMARY")

TARGETS = {
    "Premier League": ("england", ("premier league",)),
    "La Liga": ("spain", ("la liga", "primera division")),
    "Serie A": ("italy", ("serie a",)),
    "Bundesliga": ("germany", ("bundesliga",)),
    "Ligue 1": ("france", ("ligue 1",)),
    "UEFA Champions League": ("", ("champions league",)),
    "UEFA Europa League": ("", ("europa league",)),
}


def as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def get_collection(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in ("results", "events", "leagues", "items", "leaders", "data"):
            value = payload.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
    return []


def item_count(payload: Any) -> int:
    if isinstance(payload, list):
        return len(payload)
    if isinstance(payload, dict):
        for key in ("results", "events", "incidents", "lineups", "commentary",
                    "standings", "groups", "stats", "players", "player_stats", "leaders", "items", "data"):
            value = payload.get(key)
            if isinstance(value, list):
                return len(value)
            if isinstance(value, dict):
                return len(value)
        return len(payload)
    return 0


def response_summary(payload: Any) -> str:
    if payload is None:
        return "empty response body"
    if isinstance(payload, list):
        return f"list with {len(payload)} item(s)"
    if isinstance(payload, dict):
        keys = list(payload.keys())[:8]
        return "object with keys: " + ", ".join(str(key) for key in keys)
    return f"{type(payload).__name__} response"


class BSDClient:
    def __init__(self) -> None:
        self.tests: list[dict[str, Any]] = []
        self.rate_headers: dict[str, str] = {}
        self.request_count = 0

    def get(
        self,
        label: str,
        path: str,
        params: dict[str, Any] | None = None,
        *,
        required: bool = True,
        auth: bool = True,
    ) -> tuple[Any, bool]:
        query = urlencode({k: v for k, v in (params or {}).items() if v is not None})
        url = f"{BASE_URL}{path}" + (f"?{query}" if query else "")
        headers = {
            "Accept": "application/json",
            "User-Agent": "API-Football2-BSD-Diagnostic/1.0",
        }
        if auth and TOKEN:
            headers["Authorization"] = f"Token {TOKEN}"

        request = Request(url, headers=headers, method="GET")
        started = time.monotonic()
        status: int | None = None
        payload: Any = None
        json_valid = False
        error_kind: str | None = None
        response_headers: dict[str, str] = {}

        try:
            with urlopen(request, timeout=25) as response:
                status = response.status
                response_headers = {k.lower(): v for k, v in response.headers.items()}
                raw = response.read()
        except HTTPError as exc:
            status = exc.code
            response_headers = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
            try:
                raw = exc.read()
            except Exception:
                raw = b""
            error_kind = f"HTTP {status}"
        except (URLError, TimeoutError, OSError) as exc:
            raw = b""
            error_kind = type(exc).__name__
        except Exception as exc:
            raw = b""
            error_kind = type(exc).__name__

        latency_ms = round((time.monotonic() - started) * 1000)
        self.request_count += 1

        for key, value in response_headers.items():
            if any(part in key for part in ("rate", "limit", "quota")):
                self.rate_headers[key] = value
        cache_status = response_headers.get("x-cache-status")
        if cache_status:
            self.rate_headers["x-cache-status"] = cache_status

        if status is not None and 200 <= status < 300:
            if raw:
                try:
                    payload = json.loads(raw.decode("utf-8"))
                    json_valid = True
                except (UnicodeDecodeError, json.JSONDecodeError):
                    error_kind = "non-JSON response"
            else:
                json_valid = True
            passed = json_valid
            outcome = "PASS" if passed else ("FAIL" if required else "WARN")
            detail = response_summary(payload) if json_valid else "successful HTTP status, but response was not JSON"
        else:
            passed = False
            outcome = "FAIL" if required or status in (401, 403) else "WARN"
            detail = error_kind or "request failed"

        self.tests.append({
            "name": label,
            "path": path,
            "status_code": status,
            "latency_ms": latency_ms,
            "outcome": outcome,
            "detail": detail,
        })
        print(f"[{outcome}] {label}: HTTP {status if status is not None else 'NETWORK'} "
              f"({latency_ms} ms) — {detail}")
        if outcome in ("FAIL", "WARN") and error_kind:
            print(f"       Reason: {error_kind}")
        return payload, passed

    def validate(self, label: str, condition: bool, detail: str, *, required: bool = True) -> bool:
        outcome = "PASS" if condition else ("FAIL" if required else "WARN")
        self.tests.append({"name": label, "outcome": outcome, "detail": detail})
        print(f"[{outcome}] {label}: {detail}")
        return condition


def normalized(value: Any) -> str:
    return str(value or "").strip().lower()


def league_identity(league: dict[str, Any]) -> tuple[str, str, int | None]:
    name = str(league.get("name") or league.get("league_name") or "")
    country = str(league.get("country") or "")
    raw_id = league.get("id", league.get("league_id"))
    try:
        league_id = int(raw_id) if raw_id is not None else None
    except (TypeError, ValueError):
        league_id = None
    return name, country, league_id


def find_target_leagues(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for target, (country_target, aliases) in TARGETS.items():
        candidates: list[dict[str, Any]] = []
        for row in rows:
            name, country, league_id = league_identity(row)
            name_norm = normalized(name)
            country_norm = normalized(country)
            if league_id is None or row.get("is_women") is True:
                continue
            if not any(alias in name_norm for alias in aliases):
                continue
            if country_target and country_target not in country_norm:
                continue
            candidates.append(row)
        if candidates:
            candidates.sort(key=lambda row: (
                0 if normalized(league_identity(row)[0]) in aliases else 1,
                league_identity(row)[2] or 10**12,
            ))
            found[target] = candidates[0]
    return found


def season_id_from(payload: Any) -> int | None:
    data = as_dict(payload)
    nested = as_dict(data.get("season"))
    candidate = data.get("id", nested.get("id"))
    try:
        return int(candidate) if candidate is not None else None
    except (TypeError, ValueError):
        return None


def event_id_from(event: dict[str, Any]) -> int | None:
    candidate = event.get("id", event.get("event_id"))
    try:
        return int(candidate) if candidate is not None else None
    except (TypeError, ValueError):
        return None


def event_league_id(event: dict[str, Any]) -> int | None:
    league = event.get("league")
    candidate = event.get("league_id")
    if candidate is None and isinstance(league, dict):
        candidate = league.get("id", league.get("league_id"))
    try:
        return int(candidate) if candidate is not None else None
    except (TypeError, ValueError):
        return None


def event_label(event: dict[str, Any]) -> str:
    home = event.get("home_team") or event.get("home") or event.get("home_name") or "Home"
    away = event.get("away_team") or event.get("away") or event.get("away_name") or "Away"
    if isinstance(home, dict):
        home = home.get("name") or home.get("team_name") or "Home"
    if isinstance(away, dict):
        away = away.get("name") or away.get("team_name") or "Away"
    return f"{home} vs {away}"


def write_report(client: BSDClient, extra: dict[str, Any], exit_code: int) -> None:
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "api_base": BASE_URL,
        "requests_made": client.request_count,
        "summary": {
            outcome: sum(1 for test in client.tests if test.get("outcome") == outcome)
            for outcome in ("PASS", "WARN", "FAIL", "SKIP")
        },
        "rate_limit_and_cache_headers": client.rate_headers,
        "tests": client.tests,
        "details": extra,
        "exit_code": exit_code,
    }
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    if SUMMARY_PATH:
        passed = report["summary"]["PASS"]
        warned = report["summary"]["WARN"]
        failed = report["summary"]["FAIL"]
        lines = [
            "# BSD Football API diagnostic",
            "",
            f"- UTC date: {TODAY.isoformat()}",
            f"- Requests: {client.request_count}",
            f"- Results: **{passed} passed**, {warned} warnings, {failed} failures",
            "- Report artifact: bzzoiro-api-test-report",
            "",
            "| Test | Result | HTTP | Latency | Detail |",
            "|---|---:|---:|---:|---|",
        ]
        for test in client.tests:
            lines.append(
                f"| {test.get('name', '')} | {test.get('outcome', '')} | "
                f"{test.get('status_code', '—')} | {test.get('latency_ms', '—')} ms | "
                f"{str(test.get('detail', '')).replace('|', '/')} |"
            )
        Path(SUMMARY_PATH).write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    client = BSDClient()
    details: dict[str, Any] = {
        "date_window_utc": {
            "from": TODAY.isoformat(),
            "to": (TODAY + timedelta(days=7)).isoformat(),
        }
    }

    print("=" * 72)
    print("BSD FOOTBALL REST API — READ-ONLY INTEGRATION TEST")
    print(f"UTC date: {TODAY.isoformat()}")
    print("Authentication: Authorization: Token [REDACTED]")
    print("=" * 72)

    if not TOKEN:
        client.validate(
            "BZZOIRO_API_KEY secret",
            False,
            "Repository secret is missing or empty; add it under Settings > Secrets and variables > Actions.",
        )
        write_report(client, details, 2)
        return 2

    coverage, coverage_ok = client.get(
        "Public football coverage", "/coverage/", auth=False, required=True
    )
    coverage_obj = as_dict(coverage)
    sports = coverage_obj.get("sports", [])
    football_coverage = next(
        (row for row in sports if isinstance(row, dict) and normalized(row.get("sport")) == "football"),
        None,
    ) if isinstance(sports, list) else None
    details["football_coverage"] = football_coverage
    client.validate(
        "Coverage payload",
        coverage_ok and isinstance(football_coverage, dict),
        "Football coverage record found" if isinstance(football_coverage, dict) else "No football coverage record in payload",
        required=True,
    )

    leagues_payload, leagues_ok = client.get(
        "Football competitions catalogue", "/leagues/", {"limit": 200, "offset": 0}, required=True
    )
    leagues = get_collection(leagues_payload)
    league_count = as_dict(leagues_payload).get("count", len(leagues))
    client.validate(
        "Competition catalogue structure",
        leagues_ok and len(leagues) > 0,
        f"{len(leagues)} competition records received (reported total: {league_count})",
        required=True,
    )
    if isinstance(league_count, int) and league_count > len(leagues):
        next_payload, next_ok = client.get(
            "Competition pagination", "/leagues/",
            {"limit": 200, "offset": len(leagues)}, required=False
        )
        details["additional_competitions_page_count"] = len(get_collection(next_payload)) if next_ok else None
    elif leagues_ok and len(leagues) > 1:
        _, page_ok = client.get(
            "Competition pagination", "/leagues/", {"limit": 1, "offset": 1}, required=False
        )
        details["pagination_probe"] = "passed" if page_ok else "not confirmed"

    found = find_target_leagues(leagues)
    details["target_competitions"] = {}
    for target in TARGETS:
        if target in found:
            name, country, league_id = league_identity(found[target])
            details["target_competitions"][target] = {
                "id": league_id, "name": name, "country": country,
            }
            print(f"       Found {target}: {name} (id={league_id}, country={country})")
        else:
            client.validate(
                f"Competition coverage: {target}", False,
                "No matching competition found in the league catalogue; coverage warning.",
                required=False,
            )

    seasons: dict[str, int] = {}
    for target, row in found.items():
        name, _, league_id = league_identity(row)
        if league_id is None:
            continue
        season_payload, season_ok = client.get(
            f"{target} current season", f"/leagues/{league_id}/season/", required=False
        )
        season_id = season_id_from(season_payload)
        if season_ok and season_id is not None:
            seasons[target] = season_id
            season_obj = as_dict(season_payload)
            details.setdefault("current_seasons", {})[target] = {
                "id": season_id, "name": season_obj.get("name"),
                "year": season_obj.get("year"), "is_current": season_obj.get("is_current"),
            }
            client.validate(f"{target} current season structure", True, f"Resolved current season {season_id}")
        else:
            client.validate(
                f"{target} current season structure", False,
                f"Could not resolve a current season for {name}", required=False
            )

    live_payload, live_ok = client.get("Live football events", "/events/live/", required=True)
    live_events = get_collection(live_payload)
    details["live_events_count"] = len(live_events)
    client.validate(
        "Live-feed payload structure",
        live_ok and isinstance(live_payload, (dict, list)),
        f"Live endpoint responded; {len(live_events)} live event(s). Zero is valid.",
    )

    upcoming_payload, upcoming_ok = client.get(
        "Upcoming fixtures (today + 7 days)", "/events/",
        {
            "date_from": TODAY.isoformat(),
            "date_to": (TODAY + timedelta(days=7)).isoformat(),
            "status": "upcoming", "limit": 100, "offset": 0,
        },
        required=True,
    )
    upcoming_events = get_collection(upcoming_payload)
    details["upcoming_events_count"] = len(upcoming_events)
    client.validate(
        "Upcoming-fixtures payload structure",
        upcoming_ok and isinstance(upcoming_payload, (dict, list)),
        f"{len(upcoming_events)} upcoming event(s) in the seven-day UTC window",
    )

    finished_payload, finished_ok = client.get(
        "Recent results (last 7 days)", "/events/",
        {
            "date_from": (TODAY - timedelta(days=7)).isoformat(),
            "date_to": TODAY.isoformat(),
            "status": "finished", "limit": 100, "offset": 0,
        },
        required=True,
    )
    finished_events = get_collection(finished_payload)
    details["recent_finished_events_count"] = len(finished_events)
    client.validate(
        "Recent-results payload structure",
        finished_ok and isinstance(finished_payload, (dict, list)),
        f"{len(finished_events)} finished event(s) in the last seven days",
    )

    details["competition_fixtures_next_7_days"] = {}
    for target, row in found.items():
        _, _, league_id = league_identity(row)
        if league_id is None:
            continue
        fixture_params = {
            "league_id": league_id,
            "date_from": TODAY.isoformat(),
            "date_to": (TODAY + timedelta(days=7)).isoformat(),
            "status": "upcoming",
            "limit": 50,
            "offset": 0,
        }
        if seasons.get(target) is not None:
            fixture_params["season_id"] = seasons[target]
        comp_fixtures, comp_ok = client.get(
            f"{target} fixtures (next 7 days)", "/events/", fixture_params, required=False
        )
        comp_rows = get_collection(comp_fixtures)
        details["competition_fixtures_next_7_days"][target] = {
            "count": len(comp_rows), "http_ok": comp_ok,
        }
        client.validate(
            f"{target} fixtures structure",
            comp_ok and isinstance(comp_fixtures, (dict, list)),
            f"{len(comp_rows)} upcoming fixture(s) returned for this competition",
            required=False,
        )

    _, fixture_page_ok = client.get(
        "Fixture pagination", "/events/",
        {
            "date_from": TODAY.isoformat(),
            "date_to": (TODAY + timedelta(days=7)).isoformat(),
            "status": "upcoming", "limit": 1, "offset": 1,
        },
        required=False,
    )
    details["fixture_pagination_probe"] = "passed" if fixture_page_ok else "warning"

    for target in ("Premier League", "La Liga", "Serie A", "Bundesliga", "Ligue 1", "UEFA Champions League", "UEFA Europa League"):
        row = found.get(target)
        season_id = seasons.get(target)
        if not row or not season_id:
            continue
        _, _, league_id = league_identity(row)
        if league_id is None:
            continue
        table_payload, table_ok = client.get(
            f"{target} standings", f"/leagues/{league_id}/standings/",
            {"season_id": season_id}, required=False
        )
        table = as_dict(table_payload)
        standings = table.get("standings")
        groups = table.get("groups")
        table_rows = len(standings) if isinstance(standings, list) else (
            sum(len(group.get("standings", [])) for group in groups
                if isinstance(group, dict) and isinstance(group.get("standings"), list))
            if isinstance(groups, list) else 0
        )
        details.setdefault("standings", {})[target] = {
            "http_ok": table_ok,
            "flat_rows": len(standings) if isinstance(standings, list) else 0,
            "groups": len(groups) if isinstance(groups, list) else 0,
            "total_rows": table_rows,
            "shape_keys": list(table.keys())[:10],
        }
        client.validate(
            f"{target} standings structure",
            table_ok and (isinstance(standings, list) or isinstance(groups, list) or bool(table)),
            f"{table_rows} table row(s); group tables: {len(groups) if isinstance(groups, list) else 0}",
            required=False,
        )

    premier = found.get("Premier League")
    premier_season = seasons.get("Premier League")
    if premier and premier_season:
        _, _, premier_id = league_identity(premier)
        if premier_id is not None:
            scorers_payload, scorers_ok = client.get(
                "Premier League top scorers", f"/leagues/{premier_id}/top/scorers/",
                {"season_id": premier_season, "limit": 10}, required=False
            )
            scorers = get_collection(scorers_payload)
            details["premier_league_top_scorers_count"] = len(scorers)
            client.validate(
                "Top-scorers payload structure",
                scorers_ok and isinstance(scorers_payload, (dict, list)),
                f"{len(scorers)} scorer row(s) returned",
                required=False,
            )

    selected: dict[str, Any] | None = None
    selected_source = ""
    target_league_ids = {
        league_identity(row)[2] for row in found.values()
        if league_identity(row)[2] is not None
    }
    event_batches = (
        ("recent_finished", finished_events), ("live", live_events), ("upcoming", upcoming_events)
    )
    # Prefer a fixture from one of the seven requested competitions; fall back to any
    # available fixture only when the date window contains no target-competition match.
    for prefer_target in (True, False):
        for source_name, events in event_batches:
            for event in events:
                event_league = event_league_id(event)
                is_target = event_league in target_league_ids if event_league is not None else False
                if event_id_from(event) is not None and (is_target or not prefer_target):
                    selected, selected_source = event, source_name
                    break
            if selected:
                break
        if selected:
            break

    if selected:
        selected_id = event_id_from(selected)
        assert selected_id is not None
        details["sample_event"] = {
            "id": selected_id, "source_list": selected_source,
            "label": event_label(selected), "status": selected.get("status"),
            "event_date": selected.get("event_date") or selected.get("date"),
        }
        print(f"       Selected sample match: {event_label(selected)} (id={selected_id}; source={selected_source})")

        detail_payload, detail_ok = client.get(
            "Sample match details", f"/events/{selected_id}/", required=True
        )
        detail_obj = as_dict(detail_payload)
        client.validate(
            "Match-detail structure",
            detail_ok and bool(detail_obj),
            f"Detail response: {response_summary(detail_payload)}",
            required=True,
        )

        availability_payload, availability_ok = client.get(
            "Sample match data availability", f"/events/{selected_id}/availability/", required=True
        )
        availability = as_dict(as_dict(availability_payload).get("available"))
        details["sample_event"]["availability"] = {
            key: value for key, value in availability.items() if isinstance(value, bool)
        }
        client.validate(
            "Availability structure",
            availability_ok and isinstance(as_dict(availability_payload).get("available"), dict),
            "Availability flags: " + (", ".join(k for k, v in availability.items() if v) or "none marked available"),
            required=True,
        )

        for label, endpoint in (
            ("Statistics", "stats"), ("Lineups", "lineups"),
            ("Incidents", "incidents"), ("Commentary", "commentary"),
            ("Player statistics", "player-stats"),
        ):
            data, ok = client.get(
                f"Sample match {label.lower()}", f"/events/{selected_id}/{endpoint}/", required=False
            )
            count = item_count(data)
            if endpoint == "incidents":
                incident_rows = data if isinstance(data, list) else (
                    data.get("incidents", []) if isinstance(data, dict) else []
                )
                var_rows = [
                    row for row in incident_rows if isinstance(row, dict)
                    and str(row.get("type", "")).replace("_", "").lower() == "vardecision"
                ]
                overturned = disallowed_goal_decisions(data)
                valid_var_shape = all(
                    row.get("decision") is not None and isinstance(row.get("confirmed"), bool)
                    for row in var_rows
                )
                details["sample_event"]["var_decision_probe"] = {
                    "var_decisions": len(var_rows),
                    "confirmed_goal_overturns": len(overturned),
                    "sample": var_rows[:3],
                }
                client.validate(
                    "VAR decision fields",
                    ok and (not var_rows or valid_var_shape),
                    f"{len(var_rows)} VAR decision(s); {len(overturned)} confirmed goal overturn(s); "
                    + ("decision/confirmed fields valid" if var_rows and valid_var_shape else "no VAR decisions in this sample match"),
                    required=False,
                )
            details.setdefault("sample_event_subresources", {})[endpoint] = {
                "http_ok": ok, "data_count": count,
                "summary": response_summary(data),
                "available_flag": availability.get(endpoint.replace("-", "_")),
            }
            client.validate(
                f"{label} response", ok, f"{response_summary(data)}; data count: {count}",
                required=False,
            )
    else:
        for label in ("Match details", "Availability", "Statistics", "Lineups", "Incidents"):
            client.validate(
                f"Sample match {label}", False,
                "No event ID was returned by live, upcoming or recent-results endpoints; skipped.",
                required=False,
            )

    failures = sum(1 for item in client.tests if item.get("outcome") == "FAIL")
    warnings = sum(1 for item in client.tests if item.get("outcome") == "WARN")
    exit_code = 1 if failures else 0
    write_report(client, details, exit_code)

    print("=" * 72)
    print(f"REQUESTS: {client.request_count}")
    print(f"PASSED: {sum(1 for item in client.tests if item.get('outcome') == 'PASS')}")
    print(f"WARNINGS: {warnings}")
    print(f"FAILURES: {failures}")
    if client.rate_headers:
        print("RATE/CACHE HEADERS:")
        for key, value in sorted(client.rate_headers.items()):
            print(f"  {key}: {value}")
    else:
        print("RATE/CACHE HEADERS: no standard rate-limit or cache headers observed")
    print(f"REPORT: {REPORT_PATH}")
    print("=" * 72)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
