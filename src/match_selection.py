"""Apply Ftbllrslts auto_matches.json rules to BSD fixtures by names.

FotMob IDs are never treated as BSD IDs. The source_catalog maps configured
FotMob IDs to names; BSD fixture records are matched by normalized names.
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

STAGE_RANK = {
    "final": 0, "third_place": 1, "semi_final": 2, "quarter_final": 3,
    "round_of_16": 4, "round_of_32": 5, "playoff": 6, "playoffs": 6,
    "knockout": 7, "league_phase": 8, "group_stage": 9, "group": 9,
    "regular_season": 10,
}
STAGE_ALIASES = {
    "finale": "final", "third place": "third_place",
    "semi final": "semi_final", "semi-final": "semi_final",
    "semifinal": "semi_final", "quarter final": "quarter_final",
    "quarter-final": "quarter_final", "quarterfinal": "quarter_final",
    "round of 16": "round_of_16", "round-of-16": "round_of_16",
    "last 16": "round_of_16", "1/8": "round_of_16",
    "round of 32": "round_of_32", "round-of-32": "round_of_32",
    "last 32": "round_of_32", "1/16": "round_of_32",
    "play-off": "playoff", "playoffs": "playoffs",
    "knockout stage": "knockout", "league phase": "league_phase",
    "group stage": "group_stage", "regular season": "regular_season",
}
TEAM_ALIASES = {
    "inter milan": "inter", "fc inter": "inter",
    "milan": "ac milan", "atletico madrid": "atletico",
    "atletico": "atletico madrid", "bayern munich": "bayern munchen",
    "borussia dortmund": "dortmund",
    "paris saint germain": "paris saint germain",
    "psg": "paris saint germain", "barca": "barcelona",
}
COMPETITION_ALIASES = {
    "uefa champions league": "champions league",
    "uefa europa league": "europa league",
    "uefa conference league": "conference league",
    "fifa world cup qualification": "world cup qualifiers",
    "world cup qualification": "world cup qualifiers",
    "world cup qualifiers": "world cup qualifiers",
    "world cup qualifiers europe": "world cup qualifiers europe",
    "world cup qualifiers south america": "world cup qualifiers south america",
    "conmebol world cup qualifiers": "world cup qualifiers south america",
    "uefa world cup qualifiers": "world cup qualifiers europe",
}


def _norm(value: Any) -> str:
    raw = unicodedata.normalize("NFKD", str(value or "").casefold())
    raw = "".join(ch for ch in raw if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", " ", raw).strip()


def _team_norm(value: Any) -> str:
    raw = _norm(value)
    return _norm(TEAM_ALIASES.get(raw, raw))


def _comp_norm(value: Any) -> str:
    raw = _norm(value)
    return _norm(COMPETITION_ALIASES.get(raw, raw))


def normalize_stage(value: Any) -> str | None:
    raw = _norm(value).replace(" ", "_")
    if raw in STAGE_RANK:
        return raw
    spaced = raw.replace("_", " ")
    return STAGE_ALIASES.get(spaced) or STAGE_ALIASES.get(_norm(value))


def load_selection() -> tuple[dict[str, Any], dict[str, Any]]:
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    return config, catalog


def _team_names(config: dict[str, Any], catalog: dict[str, Any]) -> set[str]:
    selected_ids = {str(x) for x in config.get("team_ids", [])}
    return {
        _team_norm(row.get("name"))
        for row in catalog.get("teams", [])
        if str(row.get("id")) in selected_ids and row.get("name")
    }


def _team_parts(value: Any) -> tuple[str, str]:
    if isinstance(value, dict):
        return (
            str(value.get("name") or value.get("team_name") or value.get("short_name") or ""),
            str(value.get("country") or value.get("country_name") or ""),
        )
    return str(value or ""), ""


def _competition_parts(event: dict[str, Any]) -> tuple[str, str]:
    league = event.get("league") or event.get("competition") or event.get("tournament") or {}
    if isinstance(league, dict):
        name = league.get("name") or league.get("league_name") or league.get("title") or ""
        country = league.get("country") or league.get("country_name") or ""
    else:
        name, country = str(league or ""), ""
    if not name:
        name = event.get("league_name") or event.get("competition_name") or ""
    if not country:
        country = event.get("country") or event.get("country_name") or ""
    return str(name), str(country)


def _event_stage(event: dict[str, Any]) -> str | None:
    candidates = [
        event.get("stage"), event.get("round"), event.get("round_name"),
        event.get("stage_name"), event.get("phase"), event.get("round_info"),
    ]
    for candidate in candidates:
        if isinstance(candidate, dict):
            candidate = candidate.get("name") or candidate.get("stage") or candidate.get("label")
        stage = normalize_stage(candidate)
        if stage:
            return stage
    return None


def _source_competition(config_entry: dict[str, Any], catalog: dict[str, Any]) -> dict[str, Any]:
    source_id = str(config_entry.get("id"))
    return next(
        (row for row in catalog.get("competitions", []) if str(row.get("id")) == source_id),
        {},
    )


def _competition_match(event_name: str, entry: dict[str, Any], catalog: dict[str, Any]) -> bool:
    source = _source_competition(entry, catalog)
    target = _comp_norm(source.get("source_name"))
    candidate = _comp_norm(event_name)
    if target and candidate:
        if target == candidate or target in candidate or candidate in target:
            return True
    aliases = entry.get("name_aliases", [])
    return any(_comp_norm(alias) == candidate for alias in aliases)


def fixture_selection_reason(
    event: dict[str, Any],
    config: dict[str, Any] | None = None,
    catalog: dict[str, Any] | None = None,
) -> str | None:
    """Return a reason string when selected, otherwise None.

    Selected clubs always override a competition's stage restriction. Competition
    extras are scoped to that competition; team_only competitions require an
    extra-team match. Unmapped source competitions are reported by diagnostics.
    """
    if config is None or catalog is None:
        config, catalog = load_selection()

    selected_clubs = _team_names(config, catalog)
    home, home_country = _team_parts(event.get("home_team") or event.get("home"))
    away, away_country = _team_parts(event.get("away_team") or event.get("away"))
    names = {_team_norm(home), _team_norm(away)} - {""}
    countries = {_norm(home_country), _norm(away_country)} - {""}
    selected_hit = bool(names & selected_clubs)
    competition_name, competition_country = _competition_parts(event)

    # A configured club match is an unconditional include, independent of stage.
    if selected_hit:
        return "selected_club"

    for entry in config.get("competitions", []):
        if not _competition_match(competition_name, entry, catalog):
            continue

        mode = str(entry.get("mode") or "").lower()
        extra_names = {_team_norm(x) for x in entry.get("extra_teams", [])}
        extra_countries = {_norm(x) for x in countries}
        extra_team_hit = bool(names & extra_names)
        configured_country = _norm(entry.get("extra_country"))
        country_hit = bool(configured_country and (
            configured_country in extra_countries
            or configured_country == _norm(competition_country)
        ))

        if mode == "all":
            return f"competition:{entry.get('id')}:all"
        if mode == "team_only":
            if extra_team_hit:
                return f"competition:{entry.get('id')}:extra_team"
            continue
        if mode == "final_only":
            if _event_stage(event) == "final":
                return f"competition:{entry.get('id')}:final"
            if extra_team_hit or country_hit:
                return f"competition:{entry.get('id')}:exception"
            continue
        if mode == "from":
            if extra_team_hit or country_hit:
                return f"competition:{entry.get('id')}:exception"
            actual = _event_stage(event)
            threshold = normalize_stage(entry.get("stage"))
            if actual is None or threshold is None:
                continue
            if STAGE_RANK[actual] <= STAGE_RANK[threshold]:
                return f"competition:{entry.get('id')}:stage:{actual}"

    return None


def unmapped_competitions(config: dict[str, Any] | None = None, catalog: dict[str, Any] | None = None) -> list[str]:
    if config is None or catalog is None:
        config, catalog = load_selection()
    mapped = {str(row.get("id")) for row in catalog.get("competitions", []) if row.get("source_name")}
    return [str(row.get("id")) for row in config.get("competitions", []) if str(row.get("id")) not in mapped]


if __name__ == "__main__":
    cfg, cat = load_selection()
    print(f"Configured teams: {len(_team_names(cfg, cat))}")
    print(f"Configured competitions: {len(cfg.get('competitions', []))}")
    missing = unmapped_competitions(cfg, cat)
    if missing:
        print("Unmapped source competition IDs (must be resolved against BSD catalogue): " + ", ".join(missing))
