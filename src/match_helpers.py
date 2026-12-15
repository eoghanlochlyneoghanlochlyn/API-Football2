"""Pure match formatting and data helpers shared by the live bot and offline replay tests."""
from __future__ import annotations

import re
from typing import Any

def collection(payload: Any, keys: tuple[str, ...]) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if not isinstance(payload, dict):
        return []

    for key in keys:
        value = payload.get(key)
        if isinstance(value, list):
            return [x for x in value if isinstance(x, dict)]
        if isinstance(value, dict):
            nested = collection(value, keys)
            if nested:
                return nested

    # BSD responses may group player rows directly by side, or nest them
    # one level deeper (for example: {"home": {"players": [...]}}).
    grouped: list[dict[str, Any]] = []
    for side in ("home", "away"):
        value = payload.get(side)
        if isinstance(value, list):
            grouped.extend({**row, "_team_side": side} for row in value if isinstance(row, dict))
        elif isinstance(value, dict):
            nested_rows = collection(value, keys)
            grouped.extend({**row, "_team_side": side} for row in nested_rows)
    if grouped:
        return grouped

    return []

def text(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("name") or value.get("team_name") or value.get("short_name") or "")
    return str(value or "")

def norm(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", text(value).lower())

def side_name(event: dict[str, Any], side: str) -> str:
    candidates = (
        event.get(f"{side}_team"), event.get(side), event.get(f"{side}_name"),
        event.get(f"{side}_team_name"),
    )
    for candidate in candidates:
        value = text(candidate)
        if value:
            return value
    return ""

def first(mapping: dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        if mapping.get(key) is not None:
            return mapping[key]
    return default

def fmt_minute(row: dict[str, Any]) -> str:
    minute = first(row, "minute", "min", default="?")
    added = first(row, "added_time", "addedTime")
    return f"{minute}+{added}'" if added else f"{minute}'"

def fmt_minute_caption(row: dict[str, Any]) -> str:
    """Minute without ASCII apostrophe for Persian RTL captions."""
    return fmt_minute(row).removesuffix("'")

def person_name(value: Any) -> str:
    if isinstance(value, dict):
        for key in ("name", "player_name", "full_name", "display_name", "common_name", "short_name"):
            candidate = value.get(key)
            if candidate not in (None, ""):
                return str(candidate)
        for key in ("player", "athlete", "person", "participant"):
            nested = value.get(key)
            if isinstance(nested, dict):
                found = person_name(nested)
                if found:
                    return found
    if isinstance(value, str):
        return value
    return ""

def _coach_person_name(value: Any) -> str:
    """Read coach names from the common BSD team/staff object shapes."""
    if isinstance(value, (str, int)):
        return str(value).strip()
    if not isinstance(value, dict):
        return ""
    direct = person_name(value)
    if direct:
        return direct
    for key in ("coach", "manager", "head_coach", "coach_data", "manager_data",
                "coach_info", "manager_info", "coach_details", "manager_details",
                "technical_staff", "staff", "team_staff"):
        nested = value.get(key)
        if isinstance(nested, list):
            for item in nested:
                found = _coach_person_name(item)
                if found:
                    return found
        elif isinstance(nested, dict):
            found = _coach_person_name(nested)
            if found:
                return found
    return ""


def lineup_text(payload: Any, home_name: str, away_name: str, home_meta: dict[str, Any] | None = None, away_meta: dict[str, Any] | None = None) -> str:
    root = payload if isinstance(payload, dict) else {}
    lines: list[str] = []
    status = root.get("lineup_status")
    if status:
        lines.append(f"Lineup status: {status}")

    # BSD v2 stores both team sheets under the top-level "lineups" object.
    sheets = root.get("lineups")
    if not isinstance(sheets, dict):
        sheets = root

    for side, label, metadata in (("home", home_name, home_meta or {}), ("away", away_name, away_meta or {})):
        team = sheets.get(side)
        if not isinstance(team, dict):
            team = root.get(f"{side}_lineup")
        if not isinstance(team, dict):
            team = {}
        formation = first(team, "formation", "tactical_formation", default="")
        players = first(team, "starting_xi", "starting", "lineup", "xi", "players", default=[])
        if isinstance(players, dict):
            players = first(players, "starting_xi", "starting", "players", "lineup", default=[])
        if not isinstance(players, list):
            players = []
        starters = []
        for player in players:
            if not isinstance(player, (dict, str)):
                continue
            name = person_name(player)
            if not name:
                continue
            if isinstance(player, dict):
                nested_player = first(player, "player", "athlete", "person", default={})
                shirt_number = first(
                    player, "shirt_number", "shirtNumber", "jersey_number",
                    "jerseyNumber", "shirt_no", "shirtNo", "number", "shirt",
                    default=first(
                        nested_player,
                        "shirt_number", "shirtNumber", "jersey_number",
                        "jerseyNumber", "shirt_no", "shirtNo", "number", "shirt",
                    ) if isinstance(nested_player, dict) else None,
                )
                if isinstance(shirt_number, dict):
                    shirt_number = first(shirt_number, "number", "value", "name")
                if shirt_number not in (None, ""):
                    name = f"{str(shirt_number).strip()}  {name}"
            starters.append(name)
        bench = first(team, "bench", "substitutes", "substitute_players", default=[])
        if isinstance(bench, dict):
            bench = first(bench, "players", "substitutes", default=[])
        bench_names = [person_name(p) for p in bench if isinstance(p, (dict, str))] if isinstance(bench, list) else []

        # Coach data can be attached to the sheet, the event's team metadata,
        # or a side-keyed staff collection returned alongside the lineups.
        coach_sources = [team, metadata]
        for container_key in ("coaches", "managers", "technical_staff", "staff", "team_staff"):
            container = sheets.get(container_key, root.get(container_key))
            if isinstance(container, dict) and isinstance(container.get(side), (dict, list, str)):
                coach_sources.append(container[side])
        coach_name = next((name for source in coach_sources
                           if (name := _coach_person_name(source))), "")

        lines.append(f"\n<b>{label}</b>" + (f" — {formation}" if formation else ""))
        lines.append(", ".join(starters) if starters else "Starting lineup unavailable.")
        if bench_names:
            lines.append("SUBSTITUTES: " + ", ".join(bench_names))
        if coach_name:
            lines.append("سرمربی: " + coach_name)
    return "\n".join(lines)

def goals_text(payload: Any, home_name: str, away_name: str) -> tuple[list[str], list[dict[str, Any]]]:
    rows = collection(payload, ("incidents", "events", "results", "data"))
    goal_types = {"goal", "penalty_goal", "own_goal"}
    goals = [r for r in rows if str(first(r, "type", "incident_type", default="")).lower() in goal_types]
    goals.sort(key=lambda r: (float(r.get("period_second") or 0), float(r.get("minute") or r.get("min") or 0)))
    output: list[str] = []
    for goal in goals:
        side = str(first(goal, "team", "side", default="")).lower()
        is_home = goal.get("is_home")
        team = home_name if is_home is True or side == "home" else away_name if is_home is False or side == "away" else "تیم نامشخص"
        player = person_name(first(goal, "player", "scorer", "player_name", default=""))
        assist = person_name(first(goal, "related_player", "assist", "assisted_by", default=""))
        line = f"⚽ {fmt_minute(goal)} <b>{player or 'گلزن نامشخص'}</b> — {team}"
        if assist:
            line += f"\nپاس گل: {assist}"
        score = goal.get("score")
        if isinstance(score, dict) and score.get("home") is not None and score.get("away") is not None:
            line += f"\nنتیجه: {score['home']} - {score['away']}"
        output.append(line)
    return output, goals

def _timeline_second(row: dict[str, Any]) -> float:
    """Normalize BSD period_second / minute fields to match elapsed seconds."""
    raw = row.get("period_second")
    if raw is not None:
        try:
            return float(raw)
        except (TypeError, ValueError):
            pass
    minute = first(row, "minute", "min", default=0)
    added = first(row, "added_time", "addedTime", default=0)
    try:
        return (float(minute or 0) + float(added or 0)) * 60
    except (TypeError, ValueError):
        return 0.0

def red_cards_text(payload: Any, home_name: str, away_name: str) -> tuple[list[str], list[dict[str, Any]]]:
    rows = collection(payload, ("incidents", "events", "results", "data"))
    found = []
    for row in rows:
        kind = str(first(row, "type", "incident_type", "event_type", default="")).lower().replace("-", "_").replace(" ", "_")
        card = first(row, "card", "card_type", "colour", "color", "incident_subtype", default="")
        if isinstance(card, dict):
            card = first(card, "name", "type", "color", default="")
        card = str(card).lower()
        if not ("red" in kind or "red" in card or "second_yellow" in kind or "second_yellow" in card):
            continue
        found.append(row)
    found.sort(key=lambda r: (float(r.get("period_second") or 0), float(r.get("minute") or r.get("min") or 0)))
    output = []
    for row in found:
        side = str(first(row, "team", "side", default="")).lower()
        is_home = row.get("is_home")
        team = home_name if is_home is True or side == "home" else away_name if is_home is False or side == "away" else "تیم نامشخص"
        player = person_name(first(row, "player", "offender", "player_name", default=""))
        output.append(f"🟥 کارت قرمز | دقیقه {fmt_minute_caption(row)}\n{player or 'بازیکن نامشخص'} — {team}")
    return output, found

def score_text(detail: dict[str, Any], match: dict[str, Any]) -> str:
    home = first(detail, "home_score", default=first(match, "home_score", default="?"))
    away = first(detail, "away_score", default=first(match, "away_score", default="?"))
    return f"{home} - {away}"

def team_stats_text(payload: Any, home_name: str, away_name: str) -> str:
    root = payload if isinstance(payload, dict) else {}
    stats = root.get("stats") if isinstance(root.get("stats"), dict) else root
    home = stats.get("home", {}) if isinstance(stats, dict) else {}
    away = stats.get("away", {}) if isinstance(stats, dict) else {}
    if not isinstance(home, dict) or not isinstance(away, dict):
        return "Team statistics were returned in an unsupported format."
    labels = {
        "ball_possession": "Possession", "total_shots": "Total shots", "shots_on_target": "Shots on target",
        "shots_off_target": "Shots off target", "corner_kicks": "Corners", "fouls": "Fouls",
        "red_cards": "RED CARD", "offsides": "Offsides",
        "expected_goals": "Expected goals",
    }
    lines = [f"<b>{'TEAM STATISTICS'}</b>", f"{'Metric':<18} | {home_name} | {away_name}"]
    count = 0
    for key, label in labels.items():
        hv, av = home.get(key), away.get(key)
        if hv is None and av is None:
            continue
        if isinstance(hv, dict):
            hv = hv.get("actual", hv.get("value"))
        if isinstance(av, dict):
            av = av.get("actual", av.get("value"))
        lines.append(f"{label}: {hv if hv is not None else '—'} | {av if av is not None else '—'}")
        count += 1
    return "\n".join(lines) if count else "No displayable team statistics were returned by the API."


def lineup_player_index(payload: Any) -> tuple[Any, Any, dict[str, str]]:
    """Build the same team/player ID index used by the proven match replay."""
    root = payload if isinstance(payload, dict) else {}
    sheets = root.get("lineups") if isinstance(root.get("lineups"), dict) else root
    team_ids: dict[str, Any] = {"home": None, "away": None}
    names: dict[str, str] = {}
    for side in ("home", "away"):
        sheet = sheets.get(side) if isinstance(sheets, dict) else None
        if not isinstance(sheet, dict):
            continue
        team_ids[side] = first(sheet, "team_id")
        for key in ("players", "starting_xi", "substitutes", "bench"):
            people = sheet.get(key)
            if not isinstance(people, list):
                continue
            for person in people:
                if not isinstance(person, dict):
                    continue
                player_obj = first(person, "player", "athlete", "person", default={})
                player_id = first(
                    person, "id", "player_id",
                    default=first(player_obj, "id", "player_id") if isinstance(player_obj, dict) else None,
                )
                name = person_name(person) or person_name(player_obj)
                if player_id is not None and name:
                    names[str(player_id)] = name
    return team_ids["home"], team_ids["away"], names


def top_rated_players(
    payload: Any, home_name: str, away_name: str,
    home_id: Any = None, away_id: Any = None,
    player_names: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    rows = collection(payload, ("player_stats", "players", "stats", "results", "data"))
    player_names = player_names or {}

    def nested_id(value: Any) -> Any:
        return first(value, "id", "team_id") if isinstance(value, dict) else value

    def extract(rating_keys: tuple[str, ...], source_name: str):
        teams: dict[str, list[dict[str, Any]]] = {home_name: [], away_name: []}
        diagnostics: dict[str, Any] = {
            "rows_received": len(rows),
            "active_rows": 0,
            "rated_home": 0,
            "rated_away": 0,
            "missing_rating": 0,
            "unassigned_team": 0,
            "unassigned_player": 0,
            "rating_source": source_name,
        }

        for row in rows:
            stats = first(row, "stats", "statistics", "values", default=row)
            if not isinstance(stats, dict):
                stats = row

            minutes = first(
                row, "minutes_played", "minutes",
                default=first(stats, "minutes_played", "minutes"),
            )
            # BSD's match player-stat rows include unused substitutes with
            # zero minutes and null ratings. They must not enter the ranking.
            if minutes is not None:
                try:
                    if float(minutes or 0) <= 0:
                        continue
                except (TypeError, ValueError):
                    continue
            diagnostics["active_rows"] += 1

            team_obj = first(row, "team", "club", "team_data", default={})
            team_name = text(team_obj) or str(first(row, "team_name", "club_name", default=""))
            team_id = first(row, "team_id", "club_id", default=nested_id(team_obj))
            side = str(first(row, "side", "team_side", "_team_side", default="")).lower()
            if isinstance(team_obj, str) and team_obj.lower() in {"home", "away"}:
                side = team_obj.lower()

            if home_id is not None and str(team_id) == str(home_id):
                target = home_name
            elif away_id is not None and str(team_id) == str(away_id):
                target = away_name
            elif norm(team_name) == norm(home_name):
                target = home_name
            elif norm(team_name) == norm(away_name):
                target = away_name
            elif side == "home" or row.get("is_home") is True:
                target = home_name
            elif side == "away" or row.get("is_home") is False:
                target = away_name
            else:
                diagnostics["unassigned_team"] += 1
                continue

            raw_rating = first(
                row, *rating_keys,
                default=first(stats, *rating_keys),
            )
            if isinstance(raw_rating, dict):
                raw_rating = first(raw_rating, "actual", "value", "score")
            try:
                rating = float(str(raw_rating).replace(",", "."))
            except (TypeError, ValueError):
                diagnostics["missing_rating"] += 1
                continue
            if not 0 <= rating <= 10:
                diagnostics["missing_rating"] += 1
                continue

            player_id = first(
                row, "player_id",
                default=nested_id(first(row, "player", default={})),
            )
            name = player_names.get(str(player_id), "")
            if not name:
                name = person_name(first(row, "player", "athlete", "participant", "person", default={}))
            if not name:
                name = person_name(first(row, "player_name", "name", "full_name", default=""))
            if not name:
                diagnostics["unassigned_player"] += 1
                continue

            teams[target].append({
                "name": name,
                "rating": rating,
                "player_id": player_id,
            })

        for team_name in (home_name, away_name):
            teams[team_name].sort(key=lambda player: player["rating"], reverse=True)
        diagnostics["rated_home"] = len(teams[home_name])
        diagnostics["rated_away"] = len(teams[away_name])
        return teams[home_name][:3], teams[away_name][:3], diagnostics

    home_top, away_top, diagnostics = extract(
        ("rating", "rating_score", "average_rating", "rating_value"),
        "rating",
    )

    # Keep one rating scale per poster. Only switch the whole match to BSD's
    # own rating when the original source rating cannot produce 3 players per side.
    if len(home_top) < 3 or len(away_top) < 3:
        bsd_home, bsd_away, bsd_diagnostics = extract(("bsd_rating",), "bsd_rating")
        if len(bsd_home) >= 3 and len(bsd_away) >= 3:
            return bsd_home, bsd_away, bsd_diagnostics

    return home_top, away_top, diagnostics
