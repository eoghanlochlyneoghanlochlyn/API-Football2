#!/usr/bin/env python3
"""Read-only BSD catalogue diagnostic: verified teams, leagues and season stages."""
# Test suite now validates Nations League A division-only selection.
# Country exception tests now cover BSD team IDs as well as event country labels.
# Country-wide lookup excludes national sides; season lifecycle and stage threshold are reported.
# Selector syntax fix included in this run.
# Tests cover Copa América's BSD quarterfinal knockout threshold.
# Tests now include BSD's unhyphenated quarterfinals/semifinals stage slugs.
from __future__ import annotations

import json
import os
import re
import sys
import time
import unicodedata
from datetime import date, timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from match_selection import load_selection, resolve_stage_index

BASE = "https://sports.bzzoiro.com/api/v2"
TOKEN = os.getenv("BZZOIRO_API_KEY", "").strip()
HEADERS = {
    "Accept": "application/json",
    "Authorization": f"Token {TOKEN}",
    "User-Agent": "Hooshball-BSD-Native-Mapping/2.1",
}

BSD_COMPETITION_ALIASES = {
    "World Cup": ["FIFA World Cup", "World Cup 2026"],
    "European Championship": ["UEFA European Championship", "UEFA Euro", "UEFA Euro 2024"],
    "UEFA Nations League A": ["UEFA Nations League"],
    "Copa América": ["Copa America", "CONMEBOL Copa America", "Copa America 2024"],
    "AFC Asian Cup": ["AFC Asian Cup 2023"],
    "Africa Cup of Nations": ["Africa Cup of Nations 2023"],
    "EFL Cup": ["Carabao Cup", "League Cup", "English League Cup"],
    "AFC Champions League Elite": ["AFC Champions League"],
    "AFC Champions League Two": ["AFC Cup"],
    "Community Shield": ["FA Community Shield"],
    "Supercopa de España": ["Spanish Super Cup"],
    "Supercoppa Italiana": ["Italian Super Cup"],
    "DFL-Supercup": ["German Super Cup"],
    "Trophée des Champions": ["French Super Cup"],
    "FIFA Club World Cup": ["Club World Cup"],
}

BSD_TEAM_ALIASES = {
    "Liverpool": ["Liverpool FC"],
    "Barcelona": ["FC Barcelona", "Barcelona FC"],
    "Milan": ["AC Milan"],
    "Bayern München": ["FC Bayern München", "Bayern Munich"],
}

SPECIAL_COMPETITIONS = {
    "10607": {"expected_names": ["World Cup Qualification UEFA"], "expected_region": "Europe"},
    "10199": {"expected_names": ["World Cup Qualification CONMEBOL"], "expected_region": "South America"},
}

# FotMob labels round-of-16 as the threshold for Copa América, but BSD's
# competition format starts its knockout phase at quarterfinals.
BSD_STAGE_OVERRIDES = {"44": "quarter_final"}

COUNTRY_CODES = {"Iran": "IR"}


def norm(value):
    raw = unicodedata.normalize("NFKD", str(value or "").casefold())
    raw = "".join(ch for ch in raw if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", " ", raw).strip()


def get(path, params=None):
    query = urlencode(params or {})
    req = Request(BASE + path + ("?" + query if query else ""), headers=HEADERS)
    try:
        with urlopen(req, timeout=35) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        if exc.code == 401:
            raise RuntimeError(
                "BSD rejected BZZOIRO_API_KEY (HTTP 401). The GitHub secret was passed, "
                "but its value was not accepted. Recheck/regenerate the key in the BSD dashboard "
                "and update the GitHub Actions secret; do not paste it into chat."
            ) from None
        raise


def rows(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("results", "leagues", "seasons", "teams", "fixtures", "matches", "events", "items", "data"):
            if isinstance(payload.get(key), list):
                return payload[key]
    return []


def fetch_all(path, params=None):
    params = dict(params or {})
    params["limit"] = 200
    output = []
    offset = 0
    while True:
        params["offset"] = offset
        payload = get(path, params)
        page = [x for x in rows(payload) if isinstance(x, dict)]
        output.extend(page)
        if len(page) < 200:
            break
        offset += len(page)
        count = payload.get("count") if isinstance(payload, dict) else None
        if count is not None and offset >= int(count):
            break
    return output


def _is_national_team_name(team_name, country_name):
    name = norm(team_name)
    country = norm(country_name)
    return bool(name and country and (
        name == country or name.startswith(country + " u")
        or name.startswith(country + " women")
        or name.startswith(country + " national")
    ))


def country_of(row):
    value = row.get("country") or row.get("country_name") or row.get("country_code") or ""
    if isinstance(value, dict):
        value = value.get("name") or value.get("code") or ""
    return str(value)


def exact_candidates(source_name, leagues, source_country=None, aliases=None):
    names = {norm(source_name)}
    names.update(norm(x) for x in (aliases or []))
    names.update(norm(x) for x in BSD_COMPETITION_ALIASES.get(source_name, []))
    names.discard("")
    matches = []
    for league in leagues:
        name = league.get("name") or league.get("league_name") or league.get("title") or ""
        if norm(name) not in names:
            continue
        country = country_of(league)
        if source_country and norm(country) != norm(source_country):
            continue
        matches.append(league)
    return matches


def unwrap_season(payload):
    if not isinstance(payload, dict):
        return {}
    # BSD's current-season endpoint wraps the season object under "season".
    nested = payload.get("season")
    if isinstance(nested, dict):
        return nested
    return payload


def fetch_current_season(league_id):
    try:
        payload = get(f"/leagues/{league_id}/season/")
        season = unwrap_season(payload)
        if season.get("id"):
            return {
                "id": season.get("id"),
                "name": season.get("name"),
                "year": season.get("year"),
                "start_date": season.get("start_date"),
                "end_date": season.get("end_date"),
                "is_current": season.get("is_current"),
                "stages": season.get("stages") or [],
            }
        return {"status": "NO_CURRENT_SEASON", "raw": payload}
    except Exception as exc:
        return {"status": "SEASON_FETCH_ERROR", "error": str(exc)}



def fetch_league_seasons(league_id):
    """Return all seasons, newest first, preserving each season's own stage order."""
    try:
        payload = get(f"/leagues/{league_id}/seasons/")
        values = rows(payload)
        seasons = []
        for raw in values:
            season = unwrap_season(raw)
            if season.get("id"):
                seasons.append({
                    "id": season.get("id"), "name": season.get("name"),
                    "year": season.get("year"), "start_date": season.get("start_date"),
                    "end_date": season.get("end_date"),
                    "is_current": season.get("is_current"),
                    "stages": season.get("stages") or [],
                })
        return sorted(seasons, key=lambda x: (str(x.get("year") or ""), str(x.get("start_date") or "")), reverse=True)
    except Exception as exc:
        return {"error": str(exc)}


def previous_season_stage_evidence(league_id, current_season, threshold):
    """Find the requested stage in the nearest previous season that actually contains it."""
    seasons = fetch_league_seasons(league_id)
    if isinstance(seasons, dict):
        return {"status": "SEASONS_FETCH_ERROR", **seasons}
    current_id = str(current_season.get("id") or "")
    current_year = str(current_season.get("year") or "")
    previous = [
        season for season in seasons
        if str(season.get("id")) != current_id
        and (not current_year or str(season.get("year") or "") <= current_year)
    ]
    checked = []
    for season in previous:
        index = resolve_stage_index(threshold, season.get("stages", []))
        checked.append({
            "season_id": season.get("id"), "year": season.get("year"),
            "name": season.get("name"), "stage_order": [x.get("stage") for x in season.get("stages", [])],
            "matched_index": index,
        })
        if index is not None:
            row = season["stages"][index]
            return {
                "status": "FOUND_IN_PREVIOUS_SEASON",
                "season_id": season.get("id"), "year": season.get("year"),
                "season_name": season.get("name"), "stage": row.get("stage"),
                "stage_name": row.get("stage_name"), "stage_index": index,
                "checked_seasons": checked,
            }
    return {"status": "NOT_FOUND_IN_PREVIOUS_SEASONS", "checked_seasons": checked}



def event_team(event, side):
    raw = event.get(f"{side}_team") or event.get(side) or {}
    if isinstance(raw, dict):
        return {
            "id": raw.get("id") or raw.get("team_id") or event.get(f"{side}_team_id"),
            "name": raw.get("name") or raw.get("team_name") or raw.get("short_name")
                    or event.get(f"{side}_team_name") or "",
        }
    return {
        "id": event.get(f"{side}_team_id"),
        "name": str(raw or event.get(f"{side}_team_name") or ""),
    }


def fetch_league_standings(league_id, season_id):
    try:
        return get(f"/leagues/{league_id}/standings/", {"season_id": season_id})
    except Exception as exc:
        return {"error": str(exc)}


def extract_grouped_team_ids(payload):
    """Return group labels and team IDs without assuming group ordering."""
    if not isinstance(payload, dict):
        return []
    groups = payload.get("groups")
    if isinstance(groups, dict):
        groups = [{"name": key, "standings": value} for key, value in groups.items()]
    if not isinstance(groups, list):
        return []
    output = []
    for group in groups:
        if not isinstance(group, dict):
            continue
        label = (group.get("group_name") or group.get("name") or group.get("group")
                 or group.get("title") or "")
        table = (group.get("standings") or group.get("rows")
                 or group.get("teams") or group.get("table") or [])
        if isinstance(table, dict):
            table = table.get("standings") or table.get("rows") or []
        team_ids = []
        for row in table if isinstance(table, list) else []:
            if isinstance(row, dict):
                team_id = row.get("team_id") or row.get("id")
                if team_id is None and isinstance(row.get("team"), dict):
                    team_id = row["team"].get("id") or row["team"].get("team_id")
                if team_id is not None:
                    team_ids.append(int(team_id) if str(team_id).isdigit() else team_id)
        output.append({"group": str(label), "team_ids": team_ids})
    return output


def fetch_season_events(league_id, season_id, max_pages=2):
    """Fetch at most two 200-row pages; enough for team identity and stage samples."""
    output = []
    try:
        for page_number in range(max_pages):
            offset = page_number * 200
            payload = get("/events/", {
                "league_id": league_id, "season_id": season_id,
                "limit": 200, "offset": offset,
            })
            page = [x for x in rows(payload) if isinstance(x, dict)]
            if not page:
                break
            output.extend(page)
            count = payload.get("count") if isinstance(payload, dict) else None
            if len(page) < 200 or (count is not None and offset + len(page) >= int(count)):
                break
        return output
    except Exception as exc:
        print(f"  Event sample unavailable for league {league_id}, season {season_id}: {exc}")
        return output


def event_sample(event):
    home = event_team(event, "home")
    away = event_team(event, "away")
    return {
        "event_id": event.get("id") or event.get("event_id"),
        "date": event.get("event_date") or event.get("date"),
        "status": event.get("status"),
        "stage": event.get("stage"),
        "stage_name": event.get("stage_name"),
        "round": event.get("round") or event.get("round_number"),
        "round_name": event.get("round_name"),
        "group": event.get("group") or event.get("group_name"),
        "home_team": home,
        "away_team": away,
    }


def collect_domestic_team_evidence(leagues):
    domestic = {
        "England": "Premier League",
        "Spain": "La Liga",
        "Italy": "Serie A",
        "Germany": "Bundesliga",
        "France": "Ligue 1",
    }
    evidence = {}
    for country, league_name in domestic.items():
        matches = [
            league for league in leagues
            if norm(league.get("name") or league.get("league_name")) == norm(league_name)
            and norm(country_of(league)) == norm(country)
        ]
        if len(matches) != 1:
            evidence[country] = {"status": "LEAGUE_NOT_UNIQUE", "candidates": len(matches)}
            continue
        league = matches[0]
        league_id = league.get("id") or league.get("league_id")
        season = fetch_current_season(league_id)
        if not season.get("id"):
            evidence[country] = {"status": "NO_SEASON", "league_id": league_id, "season": season}
            continue
        events = fetch_season_events(league_id, season["id"])
        teams = {}
        for event in events:
            for side in ("home", "away"):
                team = event_team(event, side)
                if team.get("id") is not None and team.get("name"):
                    teams.setdefault(norm(team["name"]), {})[str(team["id"])] = team["name"]
        evidence[country] = {
            "status": "OK", "league_id": league_id,
            "league_name": league_name, "season_id": season["id"],
            "event_count": len(events),
            "teams": [
                {"id": int(team_id) if team_id.isdigit() else team_id, "name": team_name}
                for name_map in teams.values() for team_id, team_name in name_map.items()
            ],
            "events_sample": [event_sample(x) for x in events[:8]],
        }
    return evidence


def resolve_selected_team_from_domestic(source_team, domestic_evidence):
    source_name = source_team.get("name")
    aliases = {norm(x) for x in [source_name, *BSD_TEAM_ALIASES.get(source_name, [])]}
    country = source_team.get("country")
    league_data = domestic_evidence.get(country, {})
    if league_data.get("status") != "OK":
        return None
    matches = []
    for team in league_data.get("teams", []):
        if norm(team.get("name")) in aliases:
            matches.append(team)
    unique = {str(x.get("id")): x for x in matches}
    if len(unique) == 1:
        row = next(iter(unique.values()))
        return {"status": "MATCHED", "bsd_id": row.get("id"), "bsd_name": row.get("name"),
                "country": country, "resolution_source": "domestic_season_fixtures"}
    if len(unique) > 1:
        return {"status": "AMBIGUOUS", "candidates": list(unique.values()),
                "resolution_source": "domestic_season_fixtures"}
    return None


def fetch_fixture_evidence(team_id):
    today = date.today()
    params = {
        "date_from": (today - timedelta(days=30)).isoformat(),
        "date_to": (today + timedelta(days=30)).isoformat(),
        "limit": 100,
        "offset": 0,
    }
    try:
        payload = get(f"/teams/{team_id}/fixtures/", params)
        matches = rows(payload)
        evidence = []
        for match in matches[:30]:
            league = match.get("league") or match.get("competition") or {}
            if not isinstance(league, dict):
                league = {"name": str(league)}
            evidence.append({
                "event_id": match.get("id") or match.get("event_id"),
                "date": match.get("event_date") or match.get("date"),
                "status": match.get("status"),
                "league_id": league.get("id") or league.get("league_id"),
                "league_name": league.get("name") or league.get("league_name"),
                "home_team": match.get("home_team"),
                "away_team": match.get("away_team"),
            })
        return {"fixture_count": len(matches), "fixtures": evidence}
    except Exception as exc:
        return {"fixture_error": str(exc), "fixture_count": 0, "fixtures": []}


def fetch_team_match(source_team):
    name = source_team.get("name")
    aliases = [name, *BSD_TEAM_ALIASES.get(name, [])]
    try:
        payload = get("/teams/", {"name": name, "gender": "M", "limit": 50, "offset": 0})
        candidates = rows(payload)
        accepted_names = {norm(x) for x in aliases}
        exact = [x for x in candidates if norm(x.get("name")) in accepted_names]
        source_country = norm(source_team.get("country"))
        if source_country:
            country_matches = [
                x for x in exact
                if norm(country_of(x)) in {source_country, ""}
            ]
            if country_matches:
                exact = country_matches

        enriched = []
        for team in exact[:10]:
            team_id = team.get("id")
            evidence = fetch_fixture_evidence(team_id) if team_id is not None else {}
            enriched.append({
                "id": team_id, "name": team.get("name"),
                "country": country_of(team), "gender": team.get("gender"),
                **evidence,
            })
            time.sleep(0.05)

        if len(enriched) == 1:
            team = enriched[0]
            return {
                "status": "MATCHED", "bsd_id": team.get("id"),
                "bsd_name": team.get("name"), "country": team.get("country"),
                "gender": team.get("gender"), "candidates": enriched,
            }
        return {
            "status": "AMBIGUOUS" if enriched else "NOT_FOUND",
            "candidates": enriched,
            "search_candidates": [
                {"id": x.get("id"), "name": x.get("name"),
                 "country": country_of(x), "gender": x.get("gender")}
                for x in candidates[:12]
            ],
        }
    except Exception as exc:
        return {"status": "FETCH_ERROR", "error": str(exc)}


def main():
    if not TOKEN:
        raise RuntimeError("BZZOIRO_API_KEY is missing")

    config, catalog = load_selection()
    # The default catalogue hides competitions BSD no longer syncs.
    # Inspect those separately so NOT_FOUND is not confused with INACTIVE_ONLY.
    leagues = fetch_all("/leagues/")
    all_leagues = fetch_all("/leagues/", {"include_inactive": "true"})
    active_ids = {
        str(x.get("id") or x.get("league_id")) for x in leagues
    }
    inactive_leagues = [
        x for x in all_leagues
        if str(x.get("id") or x.get("league_id")) not in active_ids
    ]
    print(
        f"BSD leagues fetched: {len(leagues)} active; "
        f"{len(inactive_leagues)} additional inactive"
    )

    competition_results = {}
    mapping = {
        "competitions": {}, "teams": {}, "extra_teams": {},
        "extra_country_teams": {}, "competition_team_filters": {},
        "competition_stage_thresholds": {},
    }
    for source in catalog.get("competitions", []):
        source_id = str(source.get("id"))
        name = source.get("source_name")
        if not name:
            special = SPECIAL_COMPETITIONS.get(source_id)
            candidates = []
            if special:
                expected = {norm(x) for x in special["expected_names"]}
                candidates = [
                    league for league in leagues
                    if norm(league.get("name") or league.get("league_name")) in expected
                    and norm(country_of(league)) == norm(special["expected_region"])
                ]
            status = "MATCHED" if len(candidates) == 1 else ("AMBIGUOUS" if candidates else "SOURCE_NAME_MISSING")
            records = []
            for league in candidates:
                bsd_id = league.get("id") or league.get("league_id")
                season = fetch_current_season(bsd_id)
                records.append({
                    "bsd_id": bsd_id, "bsd_name": league.get("name"),
                    "country": country_of(league), "season": season,
                })
            competition_results[source_id] = {
                "source_name": None, "mode": source.get("mode"),
                "status": status, "candidates": records,
                "note": "Mapped only by exact regional competition identity; no source numeric ID reuse.",
            }
            if status == "MATCHED":
                chosen = records[0]
                mapping["competitions"][source_id] = {
                    "status": "MATCHED", "bsd_id": chosen["bsd_id"],
                    "bsd_name": chosen["bsd_name"],
                    "season_id": chosen["season"].get("id"),
                    "stages": chosen["season"].get("stages", []),
                }
            else:
                mapping["competitions"][source_id] = {"status": status}
            continue

        candidates = exact_candidates(name, leagues, aliases=source.get("name_aliases", []))
        inactive_candidates = []
        inactive_records = []
        if not candidates:
            inactive_candidates = exact_candidates(
                name, inactive_leagues, aliases=source.get("name_aliases", [])
            )
            for league in inactive_candidates:
                bsd_id = league.get("id") or league.get("league_id")
                inactive_records.append({
                    "bsd_id": bsd_id,
                    "bsd_name": league.get("name") or league.get("league_name"),
                    "country": country_of(league),
                    "season": fetch_current_season(bsd_id),
                })
                time.sleep(0.05)
        if len(candidates) == 1:
            status = "MATCHED"
        elif len(candidates) > 1:
            status = "AMBIGUOUS"
        elif len(inactive_records) == 1:
            status = "INACTIVE_ONLY"
        elif len(inactive_records) > 1:
            status = "AMBIGUOUS_INACTIVE"
        else:
            status = "NOT_FOUND"
        records = []
        for league in candidates:
            bsd_id = league.get("id") or league.get("league_id")
            season = fetch_current_season(bsd_id)
            records.append({
                "bsd_id": bsd_id,
                "bsd_name": league.get("name") or league.get("league_name"),
                "country": country_of(league),
                "season": season,
            })
            time.sleep(0.05)
        competition_results[source_id] = {
            "source_name": name, "mode": source.get("mode"),
            "source_stage_intent": source.get("stage"),
            "status": status, "candidates": records,
            "inactive_candidates": inactive_records,
            "note": (
                "Inactive-only competitions are reported for diagnosis but are "
                "deliberately excluded from the runtime selector."
                if status in {"INACTIVE_ONLY", "AMBIGUOUS_INACTIVE"} else None
            ),
        }
        if status == "MATCHED" and records and records[0].get("season", {}).get("id"):
            chosen_season = records[0]["season"]
            events = fetch_season_events(records[0]["bsd_id"], chosen_season["id"])
            competition_results[source_id]["event_sample"] = [
                event_sample(x) for x in events[:20]
            ]
            competition_results[source_id]["event_count"] = len(events)
            stage_starts = [x.get("start_date", "") for x in chosen_season.get("stages", []) if x.get("start_date")]
            stage_ends = [x.get("end_date", "") for x in chosen_season.get("stages", []) if x.get("end_date")]
            # Stage dates describe the actual competition window more accurately
            # than season-level calendar-year boundaries.
            start_date = min(stage_starts) if stage_starts else (chosen_season.get("start_date") or "")
            stage_end_date = max(stage_ends) if stage_ends else (chosen_season.get("end_date") or "")
            final_rows = [
                x for x in chosen_season.get("stages", [])
                if norm(x.get("stage")) == "final" or norm(x.get("stage_name")) == "final"
            ]
            if final_rows:
                lifecycle_end = max([x.get("end_date", "") for x in final_rows] or [""])
            else:
                lifecycle_end = chosen_season.get("end_date") or ""
            season_start = chosen_season.get("start_date") or ""
            if lifecycle_end and lifecycle_end < date.today().isoformat():
                lifecycle = "ENDED"
            elif season_start and season_start > date.today().isoformat():
                lifecycle = "UPCOMING"
            else:
                lifecycle = "ACTIVE_OR_CURRENT"
            competition_results[source_id]["season_lifecycle"] = lifecycle
            competition_results[source_id]["season_dates"] = {
                "start_date": start_date, "end_date": stage_end_date,
                "season_start_date": chosen_season.get("start_date"),
                "season_end_date": chosen_season.get("end_date"),
            }
            if source.get("mode") == "from":
                bsd_threshold = BSD_STAGE_OVERRIDES.get(source_id, source.get("stage"))
                threshold_index = resolve_stage_index(bsd_threshold, chosen_season.get("stages", []))
                historical_stage = None
                if threshold_index is None:
                    historical_stage = previous_season_stage_evidence(
                        records[0]["bsd_id"], chosen_season, bsd_threshold
                    )
                resolved = threshold_index is not None
                historical_found = bool(
                    isinstance(historical_stage, dict)
                    and historical_stage.get("status") == "FOUND_IN_PREVIOUS_SEASON"
                )
                mapping["competition_stage_thresholds"][source_id] = {
                    "source_intent": source.get("stage"),
                    "bsd_stage": (historical_stage.get("stage") if historical_found else bsd_threshold),
                    "status": "RESOLVED" if resolved else (
                        "RESOLVED_FROM_PREVIOUS_SEASON" if historical_found else "WAITING_FOR_STAGE"
                    ),
                    "current_season_id": chosen_season.get("id"),
                    "historical_evidence": historical_stage,
                }
                competition_results[source_id]["stage_threshold"] = {
                    "source_intent": source.get("stage"),
                    "bsd_stage": (historical_stage.get("stage") if historical_found else bsd_threshold),
                    "status": "RESOLVED" if resolved else (
                        "RESOLVED_FROM_PREVIOUS_SEASON" if historical_found else "WAITING_FOR_STAGE"
                    ),
                    "bsd_stage_index": threshold_index,
                    "bsd_stage_order": [x.get("stage") for x in chosen_season.get("stages", [])],
                    "historical_evidence": historical_stage,
                    "runtime_note": (
                        "Historical season confirms the exact BSD stage slug. Runtime selection will remain fail-closed "
                        "until this stage appears in the current season's stage list."
                        if historical_found else None
                    ),
                }
            elif source.get("mode") == "final_only":
                threshold_index = resolve_stage_index("final", chosen_season.get("stages", []))
                competition_results[source_id]["stage_threshold"] = {
                    "source_intent": "final",
                    "status": "RESOLVED" if threshold_index is not None else "NOT_IN_CURRENT_SEASON_STAGES",
                    "bsd_stage_index": threshold_index,
                    "bsd_stage_order": [x.get("stage") for x in chosen_season.get("stages", [])],
                }
        if status == "MATCHED":
            chosen = records[0]
            mapping["competitions"][source_id] = {
                "status": "MATCHED", "bsd_id": chosen["bsd_id"],
                "bsd_name": chosen["bsd_name"],
                "season_id": chosen["season"].get("id"),
                "stages": chosen["season"].get("stages", []),
            }
            if source_id == "9806" and chosen["season"].get("id"):
                standings = fetch_league_standings(chosen["bsd_id"], chosen["season"]["id"])
                groups = extract_grouped_team_ids(standings)
                league_a = [
                    group for group in groups
                    if re.search(r"\bleague\s*a\b", norm(group["group"]))
                    or re.search(r"\bgroup\s*a[1-4]\b", norm(group["group"]))
                    or re.fullmatch(r"a[1-4]", norm(group["group"]))
                ]
                team_ids = sorted({team_id for group in league_a for team_id in group["team_ids"]})
                filter_status = "MATCHED" if team_ids else "UNRESOLVED"
                mapping["competition_team_filters"][source_id] = {
                    "status": filter_status, "team_ids": team_ids,
                    "groups": league_a,
                }
                competition_results[source_id]["standings_group_summary"] = groups
                competition_results[source_id]["league_a_filter"] = mapping["competition_team_filters"][source_id]
        else:
            mapping["competitions"][source_id] = {"status": status}

    domestic_team_evidence = collect_domestic_team_evidence(leagues)
    team_results = {}
    for team in catalog.get("teams", []):
        source_id = str(team.get("id"))
        result = resolve_selected_team_from_domestic(team, domestic_team_evidence) or fetch_team_match(team)
        team_results[source_id] = {"source_name": team.get("name"), **result}
        if result.get("status") == "MATCHED":
            mapping["teams"][source_id] = {
                "status": "MATCHED", "bsd_id": result.get("bsd_id"),
                "bsd_name": result.get("bsd_name"), "country": result.get("country"),
            }
        else:
            mapping["teams"][source_id] = {"status": result.get("status")}

    # Resolve country-wide exceptions through BSD's country_code team filter.
    for source_comp in config.get("competitions", []):
        source_comp_id = str(source_comp.get("id"))
        country_name = source_comp.get("extra_country")
        country_code = COUNTRY_CODES.get(country_name)
        if not country_code:
            continue
        try:
            country_teams = fetch_all("/teams/", {"country_code": country_code, "gender": "M"})
            # The country filter can return national sides (e.g. Iran, Iran U23).
            # The FotMob extra_country rule here means clubs based in that country,
            # so national teams must not satisfy it.
            club_teams = [
                x for x in country_teams
                if norm(x.get("name")) != norm(country_name)
                and not re.search(r"\bu(?:17|19|20|21|23)\b", norm(x.get("name")))
                and "women" not in norm(x.get("name"))
            ]
            team_ids = sorted({
                int(x.get("id")) for x in club_teams
                if x.get("id") is not None and str(x.get("id")).isdigit()
            })
            # The country_code filter is authoritative when populated. Some
            # clubs have blank country metadata, so probe representative clubs
            # and inspect their profiles before accepting any additional IDs.
            probes = {}
            verified_team_ids = set()
            country_leagues = fetch_all(
                "/leagues/", {"country": country_name, "include_inactive": "true"}
            )
            country_league_evidence = []
            for country_league in country_leagues:
                league_id = country_league.get("id") or country_league.get("league_id")
                season = fetch_current_season(league_id)
                league_events = (
                    fetch_season_events(league_id, season["id"])
                    if season.get("id") else []
                )
                league_team_rows = {}
                for match in league_events:
                    for side in ("home", "away"):
                        team = event_team(match, side)
                        if team.get("id") is not None:
                            league_team_rows[str(team["id"])] = team["name"]
                country_league_evidence.append({
                    "league_id": league_id,
                    "league_name": country_league.get("name") or country_league.get("league_name"),
                    "season_id": season.get("id"),
                    "team_ids": sorted(league_team_rows),
                    "team_names": list(league_team_rows.values()),
                })
            if country_name == "Iran":
                # Name searches can find clubs whose country metadata is blank.
                # Confirm candidates by exact club identity plus actual fixtures in
                # the two AFC competitions, rather than trusting fuzzy search alone.
                iranian_club_probes = {
                    "Persepolis": {"aliases": ["Persepolis FC", "Persepolis Tehran Fc"]},
                    "Esteghlal": {"aliases": ["Esteghlal FC"]},
                    "Esteghlal Khuzestan": {"aliases": ["Esteghlal Khuzestan"]},
                    "Sepahan": {"aliases": ["Sepahan S.C.", "Sepahan"]},
                    "Tractor": {"aliases": ["Tractor FC"]},
                }
                asian_competition_catalog = [
                    league for league in (leagues + inactive_leagues)
                    if any(term in norm(league.get("name") or league.get("league_name"))
                           for term in ("afc champions", "asian champions", "afc cup", "asian cup"))
                ]
                target_league_ids = {
                    str(league.get("id") or league.get("league_id"))
                    for league in asian_competition_catalog
                    if league.get("id") is not None or league.get("league_id") is not None
                } | {
                    str(v.get("bsd_id")) for source_id, v in mapping["competitions"].items()
                    if source_id in {"525", "9469"} and v.get("status") == "MATCHED"
                }
                for probe_name, probe_spec in iranian_club_probes.items():
                    probe_payload = get("/teams/", {
                        "name": probe_name, "gender": "M", "limit": 50, "offset": 0,
                    })
                    probe_rows = []
                    accepted = {norm(x) for x in probe_spec["aliases"]}
                    for team in rows(probe_payload):
                        if not isinstance(team, dict) or norm(team.get("name")) not in accepted:
                            continue
                        team_id = team.get("id")
                        profile = {}
                        fixtures = []
                        if team_id is not None:
                            profile_payload = get(f"/teams/{team_id}/")
                            profile = profile_payload.get("team", profile_payload)
                            if not isinstance(profile, dict):
                                profile = {}
                            fixtures_payload = get(f"/teams/{team_id}/fixtures/", {
                                "date_from": "2024-01-01", "date_to": date.today().isoformat(),
                                "limit": 200, "offset": 0,
                            })
                            fixtures = rows(fixtures_payload)
                        profile_country = (
                            profile.get("country_name") or profile.get("country")
                            or profile.get("country_code") or team.get("country")
                            or team.get("country_code") or ""
                        )
                        profile_country_code = profile.get("country_code") or team.get("country_code") or ""
                        verified_country = (
                            norm(profile_country) == norm(country_name)
                            or str(profile_country_code).upper() == country_code
                        )
                        asian_fixtures = []
                        for match in fixtures:
                            league = match.get("league") or match.get("competition") or {}
                            if not isinstance(league, dict):
                                league = {}
                            league_id = league.get("id") or league.get("league_id") or match.get("league_id")
                            league_name = league.get("name") or league.get("league_name") or ""
                            if str(league_id) in target_league_ids:
                                asian_fixtures.append({
                                    "event_id": match.get("id") or match.get("event_id"),
                                    "league_id": league_id, "league_name": league_name,
                                    "date": match.get("event_date") or match.get("date"),
                                    "status": match.get("status"),
                                })
                        exact_club_name = norm(profile.get("name") or team.get("name")) in accepted
                        verified_as_iranian_club = bool(
                            exact_club_name and (verified_country or asian_fixtures)
                            and not _is_national_team_name(profile.get("name") or team.get("name"), country_name)
                        )
                        if verified_as_iranian_club and team_id is not None:
                            verified_team_ids.add(int(team_id))
                        probe_rows.append({
                            "id": team_id, "name": profile.get("name") or team.get("name"),
                            "country": profile_country, "country_code": profile_country_code,
                            "gender": profile.get("gender") or team.get("gender"),
                            "country_verified": bool(verified_country),
                            "asian_competition_fixtures": asian_fixtures,
                            "verified_iranian_club": verified_as_iranian_club,
                        })
                    probes[probe_name] = probe_rows
            country_team_ids = sorted(set(team_ids) | verified_team_ids)
            full_country_match = bool(team_ids)
            mapping["extra_country_teams"][source_comp_id] = {
                "status": "MATCHED" if full_country_match else (
                    "PARTIAL" if verified_team_ids else "NOT_FOUND"
                ),
                "country": country_name, "country_code": country_code,
                "team_ids": team_ids,
                "verified_team_ids": sorted(verified_team_ids),
                "team_names": [x.get("name") for x in club_teams if x.get("id") is not None],
                "national_teams_excluded": [
                    x.get("name") for x in country_teams if x not in club_teams
                ],
                "name_search_probes": probes,
                "domestic_league_evidence": country_league_evidence,
                "asian_competition_catalog": [
                    {"id": x.get("id") or x.get("league_id"),
                     "name": x.get("name") or x.get("league_name"),
                     "country": country_of(x)}
                    for x in asian_competition_catalog
                ] if country_name == "Iran" else [],
                "coverage_note": (
                    "PARTIAL: only explicitly verified club IDs are safe to use; "
                    "the API country_code filter did not enumerate all clubs."
                    if not full_country_match else None
                ),
            }
        except Exception as exc:
            mapping["extra_country_teams"][source_comp_id] = {
                "status": "FETCH_ERROR", "error": str(exc),
            }

    extra_team_results = {}
    extra_team_cache = {}
    for source_comp in config.get("competitions", []):
        source_comp_id = str(source_comp.get("id"))
        mapping["extra_teams"][source_comp_id] = {}
        extra_team_results[source_comp_id] = {}
        for extra_name in source_comp.get("extra_teams", []):
            cache_key = norm(extra_name)
            if cache_key not in extra_team_cache:
                extra_team_cache[cache_key] = fetch_team_match({"name": extra_name, "country": ""})
            result = extra_team_cache[cache_key]
            extra_team_results[source_comp_id][extra_name] = result
            if result.get("status") == "MATCHED":
                mapping["extra_teams"][source_comp_id][extra_name] = {
                    "status": "MATCHED", "bsd_id": result.get("bsd_id"),
                    "bsd_name": result.get("bsd_name"),
                }
            else:
                mapping["extra_teams"][source_comp_id][extra_name] = {
                    "status": result.get("status")
                }

    qualifier_candidates = []
    for league in leagues:
        name = league.get("name") or league.get("league_name") or ""
        n = norm(name)
        if "world cup" in n and any(x in n for x in ("qualif", "qualification")):
            bsd_id = league.get("id") or league.get("league_id")
            qualifier_candidates.append({
                "bsd_id": bsd_id, "bsd_name": name, "country": country_of(league),
                "season": fetch_current_season(bsd_id),
            })
            time.sleep(0.05)

    report = {
        "source": "Ftbllrslts/auto_matches.json",
        "bsd_api": BASE,
        "bsd_league_count": len(leagues),
        "bsd_inactive_league_count": len(inactive_leagues),
        "bsd_inactive_leagues": [
            {
                "id": x.get("id") or x.get("league_id"),
                "name": x.get("name") or x.get("league_name"),
                "country": country_of(x),
            }
            for x in inactive_leagues
        ],
        "bsd_leagues": [
            {"id": x.get("id") or x.get("league_id"),
             "name": x.get("name") or x.get("league_name"),
             "country": country_of(x),
             "is_women": x.get("is_women")}
            for x in leagues
        ],
        "competition_mappings": competition_results,
        "team_mappings": team_results,
        "domestic_team_evidence": domestic_team_evidence,
        "extra_team_mappings": extra_team_results,
        "competition_team_filters": mapping.get("competition_team_filters", {}),
        "competition_stage_thresholds": mapping.get("competition_stage_thresholds", {}),
        "extra_country_team_mappings": mapping.get("extra_country_teams", {}),
        "world_cup_qualifier_candidates": qualifier_candidates,
        "runtime_mapping_candidate": mapping,
        "selection_policy": {
            "competition_identity": "verified BSD league ID only",
            "team_identity": "verified BSD team ID only; ambiguous duplicates include fixture evidence",
            "stage_order": "current season stages array order from BSD; no global rank",
            "ambiguous_or_missing": "fail closed and report for review",
        },
    }
    out = ROOT / "reports" / "selection-mapping.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    mapping_out = ROOT / "config" / "bsd_mapping.json"
    mapping_out.parent.mkdir(parents=True, exist_ok=True)
    mapping_out.write_text(json.dumps(mapping, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Runtime mapping: {mapping_out}")
    print("Competition mapping summary:")
    for key, value in competition_results.items():
        cands = value.get("candidates", [])
        print(f"  FotMob {key}: {value['status']} - {[(x.get('bsd_id'), x.get('bsd_name'), x.get('season', {}).get('id')) for x in cands]}")
    print("Team mapping summary:")
    for key, value in team_results.items():
        cands = value.get("candidates", [])
        print(f"  FotMob team {key} {value.get('source_name')}: {value.get('status')} -> {value.get('bsd_id')}; candidates={[(x.get('id'), x.get('fixture_count')) for x in cands]}")
    print("National-team exception mapping:")
    for comp_id, entries in extra_team_results.items():
        unresolved = [name for name, result in entries.items() if result.get("status") != "MATCHED"]
        print(f"  Competition {comp_id}: {len(entries) - len(unresolved)}/{len(entries)} resolved; unresolved={unresolved}")
    print(f"Qualifier candidates: {len(qualifier_candidates)}")
    print(f"Report: {out}")


if __name__ == "__main__":
    main()
