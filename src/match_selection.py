"""Select BSD fixtures using verified BSD IDs and each season's own stage order.

FotMob configuration remains the source of selection intent only. Its IDs are
never used as BSD IDs. Competition/team mappings must be supplied from the
read-only BSD diagnostic artifact after ambiguous matches are reviewed.
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config" / "auto_matches.json"
CATALOG_PATH = ROOT / "config" / "source_catalog.json"
MAPPING_PATH = ROOT / "config" / "bsd_mapping.json"

STAGE_ALIASES = {
    "round of 16": {"round of 16", "last 16", "1 8", "round of sixteen"},
    "round of 32": {"round of 32", "last 32", "1 16", "round of thirty two"},
    "quarterfinal": {"quarterfinal", "quarterfinals", "quarter finals", "quarter final", "last 8"},
    "semifinal": {"semifinal", "semifinals", "semi final", "semi finals", "last 4"},
    "final": {"final", "finals", "championship final"},
    "third place": {"third place", "third place playoff", "bronze final"},
    "group stage": {"group stage", "groups"},
    "league phase": {"league phase", "league stage"},
    "regular season": {"regular season", "regular league"},
    "playoff": {"playoff", "playoffs", "play off"},
}
COUNTRY_CODES = {
    "ir": "iran", "br": "brazil", "ar": "argentina", "gb": "england",
    "eng": "england", "fr": "france", "pt": "portugal", "be": "belgium",
    "nl": "netherlands", "de": "germany", "hr": "croatia", "it": "italy",
}


def _norm(value: Any) -> str:
    raw = unicodedata.normalize("NFKD", str(value or "").casefold())
    raw = "".join(ch for ch in raw if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", " ", raw).strip()


def _country(value: Any) -> str:
    raw = _norm(value)
    return COUNTRY_CODES.get(raw, raw)


def _stage_key(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get("stage") or value.get("slug") or value.get("stage_name") or value.get("name") or value.get("label")
    raw = _norm(value)
    if not raw:
        return ""
    for canonical, aliases in STAGE_ALIASES.items():
        if raw == _norm(canonical) or raw in {_norm(x) for x in aliases}:
            return canonical
    return raw


def _stage_rows(season_stages: Any) -> list[dict[str, Any]]:
    if isinstance(season_stages, dict):
        season_stages = season_stages.get("stages", [])
    return [x for x in (season_stages or []) if isinstance(x, dict)]


def resolve_stage_index(value: Any, season_stages: Any) -> int | None:
    """Resolve a source threshold to one unique position in this BSD season."""
    rows = _stage_rows(season_stages)
    wanted = _stage_key(value)
    if not wanted:
        return None
    matches = []
    for index, row in enumerate(rows):
        keys = {
            _stage_key(row.get("stage")),
            _stage_key(row.get("stage_name")),
            _stage_key(row.get("name")),
        } - {""}
        if wanted in keys:
            matches.append(index)
            continue
        # Canonical aliases can differ between a source's stage label and BSD's
        # slug/name. Only accept a unique semantic family match.
        if any(_stage_key(k) == wanted for k in keys):
            matches.append(index)
    return matches[0] if len(set(matches)) == 1 else None


def resolve_event_stage_index(event: dict[str, Any], season_stages: Any) -> int | None:
    rows = _stage_rows(season_stages)
    candidates = [
        event.get("stage"),
        event.get("stage_slug"),
        event.get("round"),
        event.get("stage_name"),
        event.get("round_name"),
    ]
    for candidate in candidates:
        key = _stage_key(candidate)
        if not key:
            continue
        matches = []
        for index, row in enumerate(rows):
            row_keys = {
                _stage_key(row.get("stage")),
                _stage_key(row.get("stage_name")),
                _stage_key(row.get("name")),
            } - {""}
            if key in row_keys:
                matches.append(index)
        if len(set(matches)) == 1:
            return matches[0]
    return None


def load_selection() -> tuple[dict[str, Any], dict[str, Any]]:
    return (
        json.loads(CONFIG_PATH.read_text(encoding="utf-8")),
        json.loads(CATALOG_PATH.read_text(encoding="utf-8")),
    )


def load_bsd_mapping() -> dict[str, Any]:
    if not MAPPING_PATH.exists():
        return {"competitions": {}, "teams": {}}
    return json.loads(MAPPING_PATH.read_text(encoding="utf-8"))


def _id(value: Any) -> str:
    return str(value) if value is not None else ""


def _team_parts(value: Any, fallback_id: Any = None,
                fallback_name: Any = None, fallback_country: Any = None) -> tuple[str, str, str]:
    """Read a team from nested objects or BSD's flat home/away event fields."""
    if isinstance(value, dict):
        name = value.get("name") or value.get("team_name") or value.get("short_name") or fallback_name or ""
        country = value.get("country_name") or value.get("country") or value.get("country_code") or fallback_country or ""
        team_id = value.get("id") or value.get("team_id") or fallback_id
    else:
        name = value or fallback_name or ""
        country = fallback_country or ""
        team_id = fallback_id
    if isinstance(country, dict):
        country = country.get("name") or country.get("code") or ""
    return str(name), _id(team_id), _country(country)


def _team_name_key(value: Any) -> str:
    """Conservative name fallback for common source/API suffix differences."""
    parts = _norm(value).split()
    while parts and parts[-1] in {"fc", "afc"}:
        parts.pop()
    if len(parts) >= 2 and parts[-2:] == ["football", "club"]:
        parts = parts[:-2]
    return " ".join(parts)


def event_team_parts(event: dict[str, Any], side: str) -> tuple[str, str, str]:
    nested = event.get(f"{side}_team") or event.get(side)
    return _team_parts(
        nested,
        fallback_id=event.get(f"{side}_team_id") or event.get(f"{side}_id"),
        fallback_name=event.get(f"{side}_team_name") or event.get(f"{side}_name"),
        fallback_country=event.get(f"{side}_country") or event.get(f"{side}_country_name"),
    )


def _is_national_side(team_name: str, country_name: str) -> bool:
    name = _norm(team_name)
    country = _country(country_name)
    return bool(name and country and (
        name == country
        or name.startswith(country + " u")
        or name.startswith(country + " women")
        or name.startswith(country + " national")
    ))


def _competition_id(event: dict[str, Any]) -> str:
    league = event.get("league") or event.get("competition") or event.get("tournament") or {}
    if isinstance(league, dict):
        return _id(league.get("id") or league.get("league_id"))
    return _id(event.get("league_id") or event.get("competition_id"))


def _source_team_names(config: dict[str, Any], catalog: dict[str, Any]) -> dict[str, str]:
    selected = {_id(x) for x in config.get("team_ids", [])}
    return {
        _id(row.get("id")): _norm(row.get("name"))
        for row in catalog.get("teams", [])
        if _id(row.get("id")) in selected and row.get("name")
    }


def _mapping_entry(mapping: dict[str, Any], section: str, source_id: Any) -> dict[str, Any]:
    value = mapping.get(section, {}).get(_id(source_id), {})
    return value if isinstance(value, dict) else {}


def _is_extra_team(names: set[str], ids: set[str], configured: list[Any],
                   mapping: dict[str, Any], source_comp_id: Any) -> bool:
    configured_norm = {_norm(x) for x in configured}
    if names & configured_norm:
        return True
    # Extra teams are national teams in the source config. Resolve their BSD IDs
    # from the mapping artifact when available; names remain a safe fallback.
    extras = mapping.get("extra_teams", {}).get(_id(source_comp_id), {})
    mapped_ids = {_id(x) for x in extras.values() if x is not None}
    return bool(ids & mapped_ids)


def fixture_selection_reason(
    event: dict[str, Any],
    config: dict[str, Any] | None = None,
    catalog: dict[str, Any] | None = None,
    bsd_mapping: dict[str, Any] | None = None,
    season_stages: Any = None,
) -> str | None:
    """Return a reason when selected; unresolved mappings/stages fail closed."""
    if config is None or catalog is None:
        config, catalog = load_selection()
    if bsd_mapping is None:
        bsd_mapping = load_bsd_mapping()

    selected_names = {_team_name_key(name) for name in _source_team_names(config, catalog).values()}
    home, home_id, home_country = event_team_parts(event, "home")
    away, away_id, away_country = event_team_parts(event, "away")
    names = {_team_name_key(home), _team_name_key(away)} - {""}
    ids = {home_id, away_id} - {""}

    selected_source_names = _source_team_names(config, catalog)
    mapped_selected_ids = {
        _id(_mapping_entry(bsd_mapping, "teams", source_id).get("bsd_id"))
        for source_id in selected_source_names
        if _mapping_entry(bsd_mapping, "teams", source_id).get("status") == "MATCHED"
    } - {""}

    # Stable provider IDs take precedence over names. A name match must never
    # select a different club that happens to share a selected club's name.
    # Name fallback is permitted only when that side has no team ID at all.
    for team_name, team_id in ((home, home_id), (away, away_id)):
        if team_id:
            if team_id in mapped_selected_ids:
                return "selected_club"
            continue
        if _team_name_key(team_name) in selected_names:
            return "selected_club"

    source_by_id = {_id(row.get("id")): row for row in config.get("competitions", [])}
    source_comp_id = None
    bsd_comp_id = _competition_id(event)
    for source_id, row in source_by_id.items():
        mapped = _mapping_entry(bsd_mapping, "competitions", source_id)
        if mapped.get("status") == "MATCHED" and _id(mapped.get("bsd_id")) == bsd_comp_id:
            source_comp_id = source_id
            break

    # Some BSD competitions may not have a verified numeric mapping yet.
    # Permit a fallback only for one exact normalized competition-name match
    # against the source catalog; never use fuzzy or partial-name matching.
    if source_comp_id is None:
        league = event.get("league") or event.get("competition") or event.get("tournament") or {}
        event_comp_name = ""
        if isinstance(league, dict):
            event_comp_name = _norm(league.get("name") or league.get("competition_name") or league.get("title"))
        elif league:
            event_comp_name = _norm(league)
        if event_comp_name:
            catalog_by_id = {_id(row.get("id")): row for row in catalog.get("competitions", [])}
            name_matches = [
                source_id for source_id in source_by_id
                if _norm(catalog_by_id.get(source_id, {}).get("source_name")
                         or catalog_by_id.get(source_id, {}).get("name")) == event_comp_name
            ]
            if len(name_matches) == 1:
                source_comp_id = name_matches[0]
    if source_comp_id is None:
        return None

    entry = source_by_id[source_comp_id]
    mode = str(entry.get("mode") or "").lower()
    division_filter = bsd_mapping.get("competition_team_filters", {}).get(source_comp_id)
    if isinstance(division_filter, dict):
        if division_filter.get("status") != "MATCHED":
            return None
        allowed_team_ids = {_id(x) for x in division_filter.get("team_ids", [])}
        # A division-scoped competition must have both participating team IDs
        # inside the verified division set. Missing IDs fail closed.
        if len(ids) != 2 or not ids.issubset(allowed_team_ids):
            return None
    extra_names = [_norm(x) for x in entry.get("extra_teams", [])]
    extra_mapping = bsd_mapping.get("extra_teams", {}).get(source_comp_id, {})
    mapped_extra_ids = {
        _id(value.get("bsd_id"))
        for value in extra_mapping.values()
        if isinstance(value, dict) and value.get("status") == "MATCHED"
    } - {""}
    extra_hit = bool(names & set(extra_names)) or bool(ids & mapped_extra_ids)
    extra_country = _country(entry.get("extra_country"))
    country_mapping = bsd_mapping.get("extra_country_teams", {}).get(source_comp_id, {})
    mapped_country_ids = set()
    if isinstance(country_mapping, dict):
        if country_mapping.get("status") == "MATCHED":
            mapped_country_ids.update(_id(x) for x in country_mapping.get("team_ids", []))
        # A partial set is safe to use only for its explicitly verified IDs;
        # it must not be mistaken for complete country-wide coverage.
        mapped_country_ids.update(_id(x) for x in country_mapping.get("verified_team_ids", []))
    country_name_hit = bool(extra_country and (
        (home_country == extra_country and not _is_national_side(home, home_country))
        or (away_country == extra_country and not _is_national_side(away, away_country))
    ))
    country_hit = bool(extra_country and (country_name_hit or bool(ids & mapped_country_ids)))

    if mode == "all":
        return f"competition:{source_comp_id}:all"
    if mode == "team_only":
        return f"competition:{source_comp_id}:extra_team" if extra_hit else None
    if mode == "final_only":
        stage_index = resolve_event_stage_index(event, season_stages)
        rows = _stage_rows(season_stages)
        if stage_index is not None and "final" in {
            _stage_key(rows[stage_index].get("stage")),
            _stage_key(rows[stage_index].get("stage_name")),
            _stage_key(rows[stage_index].get("name")),
        }:
            return f"competition:{source_comp_id}:final"
        if extra_hit or country_hit:
            return f"competition:{source_comp_id}:exception"
        return None
    if mode == "from":
        if extra_hit or country_hit:
            return f"competition:{source_comp_id}:exception"
        threshold_info = bsd_mapping.get("competition_stage_thresholds", {}).get(source_comp_id, {})
        threshold_value = threshold_info.get("bsd_stage") if isinstance(threshold_info, dict) else None
        threshold_index = resolve_stage_index(threshold_value or entry.get("stage"), season_stages)
        actual_index = resolve_event_stage_index(event, season_stages)
        if threshold_index is None or actual_index is None:
            return None
        if actual_index >= threshold_index:
            return f"competition:{source_comp_id}:stage:{actual_index}"
    return None


def mapping_diagnostics(config: dict[str, Any] | None = None,
                        catalog: dict[str, Any] | None = None,
                        bsd_mapping: dict[str, Any] | None = None) -> dict[str, list[str]]:
    if config is None or catalog is None:
        config, catalog = load_selection()
    bsd_mapping = bsd_mapping or load_bsd_mapping()
    missing_competitions = [
        _id(row.get("id")) for row in config.get("competitions", [])
        if _mapping_entry(bsd_mapping, "competitions", row.get("id")).get("status") != "MATCHED"
    ]
    missing_teams = [
        source_id for source_id in _source_team_names(config, catalog)
        if _mapping_entry(bsd_mapping, "teams", source_id).get("status") != "MATCHED"
    ]
    return {"unmapped_competitions": missing_competitions, "unmapped_teams": missing_teams}


if __name__ == "__main__":
    cfg, cat = load_selection()
    diag = mapping_diagnostics(cfg, cat)
    print(f"Configured teams: {len(cfg.get('team_ids', []))}")
    print(f"Configured competitions: {len(cfg.get('competitions', []))}")
    print("Unmapped BSD competition IDs: " + ", ".join(diag["unmapped_competitions"]))
    print("Unmapped BSD team source IDs: " + ", ".join(diag["unmapped_teams"]))
