from __future__ import annotations

import json
import re
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from bsd_client import BSDClient


def norm(value: Any) -> str:
    raw = unicodedata.normalize("NFKD", str(value or "").strip().casefold())
    raw = "".join(ch for ch in raw if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]", "", raw)


def team_norm(value: Any) -> str:
    key = norm(value)
    for marker in ("footballclub", "fussballclub", "fc", "afc"):
        if key.startswith(marker) and len(key) > len(marker) + 2:
            key = key[len(marker):]
            break
    for marker in ("footballclub", "fussballclub", "fc", "afc"):
        if key.endswith(marker) and len(key) > len(marker) + 2:
            key = key[:-len(marker)]
            break
    return key


def load_rows(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, list) else []


def find_season(payload: Any, *, require_current: bool = False) -> dict[str, Any] | None:
    """Find a season object across direct and wrapped BSD response shapes."""
    if isinstance(payload, list):
        rows = [item for item in payload if isinstance(item, dict)]
        if require_current:
            current = [item for item in rows if item.get("is_current") is True]
            return current[0] if len(current) == 1 else None
        return next((item for item in rows if item.get("id") is not None or item.get("season_id") is not None), None)
    if not isinstance(payload, dict):
        return None
    if payload.get("id") is not None or payload.get("season_id") is not None:
        if not require_current or payload.get("is_current") is True:
            return payload
    for key in ("season", "current_season", "seasons", "results", "data"):
        if key in payload:
            found = find_season(payload[key], require_current=require_current)
            if found is not None:
                return found
    return None


def current_season(client: BSDClient, league_id: int) -> dict[str, Any] | None:
    """Prefer BSD's current-season endpoint, then verify via the seasons list."""
    payload = client.get(f"/leagues/{league_id}/season/")
    season = find_season(payload)
    if season is not None:
        return season
    seasons_payload = client.get(f"/leagues/{league_id}/seasons/")
    return find_season(seasons_payload, require_current=True)


def main() -> None:
    # Triggered audit reads the complete paginated BSD reference catalogs.
    client = BSDClient()
    teams = client.all_pages("/teams/", {"gender": "all"}, 200, ("results", "teams", "data"))
    leagues = client.all_pages("/leagues/", {"include_inactive": "true"}, 200, ("results", "leagues", "data"))
    team_catalog = load_rows(ROOT / "src/assets/team_translations.json")
    comp_catalog = load_rows(ROOT / "src/assets/competition_translations.json")
    mapping = json.loads((ROOT / "config/bsd_mapping.json").read_text(encoding="utf-8"))

    team_index: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in team_catalog:
        team_index[team_norm(row.get("name"))].append(row)

    comp_index: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in comp_catalog:
        comp_index[norm(row.get("name"))].append(row)

    bsd_team_source = {
        str(row.get("bsd_id")): str(source_id)
        for source_id, row in (mapping.get("teams") or {}).items()
        if row.get("status") == "MATCHED" and row.get("bsd_id") is not None
    }
    bsd_comp_source = {
        str(row.get("bsd_id")): str(source_id)
        for source_id, row in (mapping.get("competitions") or {}).items()
        if row.get("status") == "MATCHED" and row.get("bsd_id") is not None
    }
    team_by_source = {str(row.get("id")): row for row in team_catalog}
    comp_by_source = {str(row.get("id")): row for row in comp_catalog}

    team_rows = []
    for api in teams:
        api_id = str(api.get("id", ""))
        api_name = str(api.get("name") or "")
        source_id = bsd_team_source.get(api_id)
        chosen = team_by_source.get(source_id) if source_id else None
        candidates = team_index.get(team_norm(api_name), [])
        if chosen is None and candidates:
            api_country = norm(api.get("country") or api.get("country_name") or api.get("country_code"))
            country_matches = [
                row for row in candidates
                if api_country and api_country in {
                    norm(row.get("country")), norm(row.get("country_code"))
                }
            ]
            pool = country_matches or candidates
            persian_values = {str(row.get("persian") or "") for row in pool}
            if len(persian_values) == 1:
                chosen = pool[0]
        team_rows.append({
            "bsd_id": api_id, "api_name": api_name,
            "country": api.get("country") or api.get("country_name") or api.get("country_code"),
            "gender": api.get("gender"),
            "persian": chosen.get("persian") if chosen else None,
            "source_id": chosen.get("id") if chosen else None,
            "status": "MATCHED" if chosen and chosen.get("persian") else ("AMBIGUOUS" if candidates else "MISSING"),
            "candidate_source_ids": [str(row.get("id")) for row in candidates] if not chosen else [],
        })

    comp_rows = []
    for api in leagues:
        api_id = str(api.get("id", ""))
        api_name = str(api.get("name") or "")
        source_id = bsd_comp_source.get(api_id)
        chosen = comp_by_source.get(source_id) if source_id else None
        candidates = comp_index.get(norm(api_name), [])
        if chosen is None and len({str(x.get("persian") or "") for x in candidates}) == 1 and candidates:
            chosen = candidates[0]
        comp_rows.append({
            "bsd_id": api_id, "api_name": api_name,
            "country": api.get("country") or api.get("country_name"),
            "type": api.get("type"),
            "persian": chosen.get("persian") if chosen else None,
            "source_id": chosen.get("id") if chosen else None,
            "status": "MATCHED" if chosen and chosen.get("persian") else ("AMBIGUOUS" if candidates else "MISSING"),
            "candidate_source_ids": [str(row.get("id")) for row in candidates] if not chosen else [],
        })


    # Hooshball translation scope: the five major European domestic leagues
    # plus the three UEFA men's club competitions, always using the current
    # season IDs returned by BSD rather than hard-coded season IDs.
    target_leagues = {
        1: "Premier League",
        3: "La Liga",
        4: "Serie A",
        5: "Bundesliga",
        6: "Ligue 1",
        7: "Champions League",
        8: "Europa League",
        83: "Conference League",
    }
    target_competitions: list[dict[str, Any]] = []
    target_teams_by_id: dict[str, dict[str, Any]] = {}
    catalog_by_name: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in team_catalog:
        catalog_by_name[team_norm(row.get("name"))].append(row)

    for league_id, expected_name in target_leagues.items():
        season = current_season(client, league_id)
        season_id = (season or {}).get("id") or (season or {}).get("season_id")
        if season_id is None:
            target_competitions.append({
                "bsd_id": league_id, "expected_name": expected_name,
                "api_name": None, "season_id": None, "status": "NO_CURRENT_SEASON",
                "season_lookup": "current endpoint and seasons-list fallback returned no current season",
                "teams": [],
            })
            continue
        league_payload = client.get(f"/leagues/{league_id}/")
        league = league_payload if isinstance(league_payload, dict) else {}
        api_league_name = str(league.get("name") or expected_name)
        scoped_teams = client.all_pages(
            "/teams/", {"league_id": league_id, "season_id": season_id},
            200, ("results", "teams", "data"),
        )
        scoped_rows = []
        for api_team in scoped_teams:
            team_id = str(api_team.get("id", ""))
            team_name = str(api_team.get("name") or "")
            mapped_source_id = bsd_team_source.get(team_id)
            chosen = team_by_source.get(mapped_source_id) if mapped_source_id else None
            candidates = catalog_by_name.get(team_norm(team_name), [])
            if chosen is None and candidates:
                unique_persian = {str(row.get("persian") or "") for row in candidates}
                if len(unique_persian) == 1:
                    chosen = candidates[0]
            row = {
                "bsd_id": team_id,
                "api_name": team_name,
                "country_code": api_team.get("country_code"),
                "gender": api_team.get("gender"),
                "persian": chosen.get("persian") if chosen else None,
                "source_id": chosen.get("id") if chosen else None,
                "status": "MATCHED" if chosen and chosen.get("persian") else ("AMBIGUOUS" if candidates else "MISSING"),
            }
            scoped_rows.append(row)
            existing = target_teams_by_id.get(team_id)
            if existing is None:
                target_teams_by_id[team_id] = {
                    **row, "competitions": [league_id],
                }
            elif league_id not in existing["competitions"]:
                existing["competitions"].append(league_id)
        target_competitions.append({
            "bsd_id": league_id,
            "expected_name": expected_name,
            "api_name": api_league_name,
            "season_id": season_id,
            "season_name": season.get("name"),
            "status": "OK",
            "team_count": len(scoped_rows),
            "matched": sum(x["status"] == "MATCHED" for x in scoped_rows),
            "missing": sum(x["status"] == "MISSING" for x in scoped_rows),
            "ambiguous": sum(x["status"] == "AMBIGUOUS" for x in scoped_rows),
            "teams": scoped_rows,
        })

    target_team_rows = list(target_teams_by_id.values())

    report = {
        "api": "BSD Football API v2",
        "teams": {
            "total": len(team_rows),
            "matched": sum(x["status"] == "MATCHED" for x in team_rows),
            "ambiguous": sum(x["status"] == "AMBIGUOUS" for x in team_rows),
            "missing": sum(x["status"] == "MISSING" for x in team_rows),
            "items": team_rows,
        },
        "competitions": {
            "total": len(comp_rows),
            "matched": sum(x["status"] == "MATCHED" for x in comp_rows),
            "ambiguous": sum(x["status"] == "AMBIGUOUS" for x in comp_rows),
            "missing": sum(x["status"] == "MISSING" for x in comp_rows),
            "items": comp_rows,
        },
        "target_scope": {
            "description": "Current-season teams in the five major European leagues and UEFA Champions League, Europa League, and Conference League",
            "competitions": target_competitions,
            "unique_team_count": len(target_team_rows),
            "matched": sum(x["status"] == "MATCHED" for x in target_team_rows),
            "ambiguous": sum(x["status"] == "AMBIGUOUS" for x in target_team_rows),
            "missing": sum(x["status"] == "MISSING" for x in target_team_rows),
            "teams": target_team_rows,
        },
        "api_requests": client.request_count,
        "quota": client.quota_report(),
    }
    out = ROOT / "reports"
    out.mkdir(exist_ok=True)
    (out / "translation-catalog-audit.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps({
        "teams": {k: v for k, v in report["teams"].items() if k != "items"},
        "competitions": {k: v for k, v in report["competitions"].items() if k != "items"},
        "target_scope": {
            "unique_team_count": report["target_scope"]["unique_team_count"],
            "matched": report["target_scope"]["matched"],
            "ambiguous": report["target_scope"]["ambiguous"],
            "missing": report["target_scope"]["missing"],
            "competitions": [
                {k: v for k, v in item.items() if k != "teams"}
                for item in report["target_scope"]["competitions"]
            ],
        },
        "api_requests": client.request_count,
        "quota": client.quota_report(),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
