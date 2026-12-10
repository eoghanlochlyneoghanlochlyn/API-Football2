#!/usr/bin/env python3
"""Read-only BSD catalogue diagnostic: verified team/league mapping + season stages."""
# Keep the default-branch dispatch workflow path filter aware of test-suite revisions.
# Qualifier policy tests cover European and South American national-team exceptions.
# Test fixture now verifies partial mapping states remain visible as unresolved.
from __future__ import annotations

import json
import os
import re
import sys
import time
import unicodedata
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from match_selection import load_selection

BASE = "https://sports.bzzoiro.com/api/v2"
TOKEN = os.getenv("BZZOIRO_API_KEY", "").strip()
HEADERS = {
    "Accept": "application/json",
    "Authorization": f"Token {TOKEN}",
    "User-Agent": "Hooshball-BSD-Native-Mapping/2.0",
}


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
    except Exception as exc:
        code = getattr(exc, "code", None)
        if code == 401:
            raise RuntimeError(
                "BSD rejected BZZOIRO_API_KEY (HTTP 401). The secret exists in GitHub, "
                "but the API did not accept its value. Recheck/regenerate the key in the BSD dashboard "
                "and update the GitHub Actions secret; do not paste it into chat."
            ) from None
        raise


def rows(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("results", "leagues", "teams", "items", "data"):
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


def country_of(row):
    value = row.get("country") or row.get("country_name") or row.get("country_code") or ""
    if isinstance(value, dict):
        value = value.get("name") or value.get("code") or ""
    return str(value)


BSD_COMPETITION_ALIASES = {
    "European Championship": ["UEFA European Championship", "UEFA Euro"],
    "Champions League": ["UEFA Champions League"],
    "Europa League": ["UEFA Europa League"],
    "Conference League": ["UEFA Conference League", "UEFA Europa Conference League"],
    "World Cup": ["FIFA World Cup"],
}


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


def fetch_current_season(league_id):
    try:
        season = get(f"/leagues/{league_id}/season/")
        if isinstance(season, dict) and season.get("id"):
            return {
                "id": season.get("id"),
                "name": season.get("name"),
                "year": season.get("year"),
                "stages": season.get("stages") or [],
            }
        return {"status": "NO_CURRENT_SEASON", "raw": season}
    except Exception as exc:
        return {"status": "SEASON_FETCH_ERROR", "error": str(exc)}


def fetch_team_match(source_team):
    name = source_team.get("name")
    try:
        payload = get("/teams/", {"name": name, "limit": 50, "offset": 0})
        candidates = rows(payload)
        exact = [x for x in candidates if norm(x.get("name")) == norm(name)]
        # Team names can be shared by men's/women's or national/club teams.
        # Require a unique exact name and matching country where available.
        source_country = norm(source_team.get("country"))
        if source_country:
            country_matches = [
                x for x in exact
                if norm(country_of(x)) in {source_country, ""}
            ]
            if country_matches:
                exact = country_matches
        if len(exact) == 1:
            team = exact[0]
            return {
                "status": "MATCHED", "bsd_id": team.get("id"),
                "bsd_name": team.get("name"), "country": country_of(team),
                "gender": team.get("gender"),
                "candidates": [{"id": x.get("id"), "name": x.get("name"),
                                "country": country_of(x), "gender": x.get("gender")} for x in exact],
            }
        return {
            "status": "AMBIGUOUS" if exact else "NOT_FOUND",
            "candidates": [{"id": x.get("id"), "name": x.get("name"),
                            "country": country_of(x), "gender": x.get("gender")} for x in exact[:20]],
            "search_candidates": [{"id": x.get("id"), "name": x.get("name"),
                                   "country": country_of(x), "gender": x.get("gender")} for x in candidates[:10]],
        }
    except Exception as exc:
        return {"status": "FETCH_ERROR", "error": str(exc)}


def main():
    if not TOKEN:
        raise RuntimeError("BZZOIRO_API_KEY is missing")

    config, catalog = load_selection()
    leagues = fetch_all("/leagues/")
    print(f"BSD leagues fetched: {len(leagues)}")

    competition_results = {}
    mapping = {"competitions": {}, "teams": {}, "extra_teams": {}}
    extra_team_results = {}
    extra_team_cache = {}
    for source in catalog.get("competitions", []):
        source_id = str(source.get("id"))
        name = source.get("source_name")
        if not name:
            competition_results[source_id] = {
                "source_name": None, "status": "SOURCE_NAME_MISSING",
                "note": "Must be identified from BSD catalogue/fixtures; no numeric ID assumption.",
            }
            mapping["competitions"][source_id] = {"status": "SOURCE_NAME_MISSING"}
            continue
        candidates = exact_candidates(name, leagues, aliases=source.get("name_aliases", []))
        status = "MATCHED" if len(candidates) == 1 else ("AMBIGUOUS" if candidates else "NOT_FOUND")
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
            time.sleep(0.08)
        competition_results[source_id] = {
            "source_name": name, "mode": source.get("mode"),
            "source_stage_intent": source.get("stage"),
            "status": status, "candidates": records,
        }
        if status == "MATCHED":
            chosen = records[0]
            mapping["competitions"][source_id] = {
                "status": "MATCHED", "bsd_id": chosen["bsd_id"],
                "bsd_name": chosen["bsd_name"], "season_id": chosen["season"].get("id"),
                "stages": chosen["season"].get("stages", []),
            }
        else:
            mapping["competitions"][source_id] = {"status": status}

    team_results = {}
    for team in catalog.get("teams", []):
        source_id = str(team.get("id"))
        result = fetch_team_match(team)
        team_results[source_id] = {"source_name": team.get("name"), **result}
        if result.get("status") == "MATCHED":
            mapping["teams"][source_id] = {
                "status": "MATCHED", "bsd_id": result.get("bsd_id"),
                "bsd_name": result.get("bsd_name"), "country": result.get("country"),
            }
        else:
            mapping["teams"][source_id] = {"status": result.get("status")}

    # Resolve configured national-team exceptions to BSD team IDs as well.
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

    # Identify missing-name qualifier competitions from BSD's actual catalogue.
    # This is intentionally a candidate list, not an automatic selection.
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
            time.sleep(0.08)

    report = {
        "source": "Ftbllrslts/auto_matches.json",
        "bsd_api": BASE,
        "bsd_league_count": len(leagues),
        "competition_mappings": competition_results,
        "team_mappings": team_results,
        "extra_team_mappings": extra_team_results,
        "missing_source_name_competitions": {
            "10607": "European World Cup qualifiers intent; candidates require review",
            "10199": "South American World Cup qualifiers intent; candidates require review",
        },
        "world_cup_qualifier_candidates": qualifier_candidates,
        "runtime_mapping_candidate": mapping,
        "selection_policy": {
            "competition_identity": "verified BSD league ID only",
            "team_identity": "verified BSD team ID only",
            "stage_order": "current season stages array order from BSD; no global rank",
            "ambiguous_or_missing": "fail closed and report for review",
        },
    }
    out = ROOT / "reports" / "selection-mapping.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Competition mapping summary:")
    for key, value in competition_results.items():
        cands = value.get("candidates", [])
        print(f"  FotMob {key}: {value['status']} - {[(x.get('bsd_id'), x.get('bsd_name')) for x in cands]}")
    print("Team mapping summary:")
    for key, value in team_results.items():
        print(f"  FotMob team {key} {value.get('source_name')}: {value.get('status')} -> {value.get('bsd_id')}")
    print("National-team exception mapping:")
    for comp_id, entries in extra_team_results.items():
        unresolved = [name for name, result in entries.items() if result.get("status") != "MATCHED"]
        print(f"  Competition {comp_id}: {len(entries) - len(unresolved)}/{len(entries)} resolved; unresolved={unresolved}")
    print(f"Qualifier candidates: {len(qualifier_candidates)}")
    print(f"Report: {out}")


if __name__ == "__main__":
    main()
