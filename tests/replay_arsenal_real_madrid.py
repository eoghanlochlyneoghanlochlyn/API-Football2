#!/usr/bin/env python3
"""Send a chronological, historical match recap to Telegram using BSD data."""
from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from typing import Any
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hooshball_telegram_design import _iran_kickoff, goal_card, match_card, result_card, stats_card, top_players_card
from hooshball_name_translations import translate_team, translate_competition, translate_country
from goal_adjudication import adjudicate_goals

BASE = "https://sports.bzzoiro.com/api/v2"
API_KEY = os.getenv("BZZOIRO_API_KEY", "").strip()
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
MATCH_DATE = os.getenv("MATCH_DATE", "2026-12-09").strip()
MATCH_DATE_FROM = os.getenv("MATCH_DATE_FROM", MATCH_DATE).strip()
MATCH_DATE_TO = os.getenv("MATCH_DATE_TO", MATCH_DATE).strip()
HOME_QUERY = os.getenv("MATCH_HOME", "Arsenal").strip()
AWAY_QUERY = os.getenv("MATCH_AWAY", "Real Madrid").strip()
HOME_ALIASES = [x.strip() for x in os.getenv("MATCH_HOME_ALIASES", HOME_QUERY).split(",") if x.strip()]
AWAY_ALIASES = [x.strip() for x in os.getenv("MATCH_AWAY_ALIASES", AWAY_QUERY).split(",") if x.strip()]
REPORT = os.getenv("REPORT_PATH", "reports/arsenal-real-madrid-telegram-test.json").strip()


def request_json(url: str, *, token: str | None = None, body: dict[str, Any] | None = None) -> Any:
    headers = {"Accept": "application/json", "User-Agent": "API-Football2-Telegram-Replay/1.0"}
    data = None
    if token:
        headers["Authorization"] = f"Token {token}"
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = Request(url, headers=headers, data=data, method="POST" if data else "GET")
    try:
        with urlopen(req, timeout=30) as response:
            raw = response.read()
            if response.status < 200 or response.status >= 300:
                raise RuntimeError(f"HTTP {response.status}")
            return json.loads(raw.decode("utf-8")) if raw else {}
    except HTTPError as exc:
        # Telegram's JSON description is safe diagnostic text; never print request data.
        if "api.telegram.org" in url:
            try:
                error_payload = json.loads(exc.read().decode("utf-8"))
                description = str(error_payload.get("description") or "Telegram rejected the request")
            except Exception:
                description = "Telegram rejected the request"
            raise RuntimeError(f"Telegram HTTP {exc.code}: {description}") from None
        raise RuntimeError(f"HTTP {exc.code} from {url.split('?')[0]}") from None
    except (URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(f"Network error ({type(exc).__name__})") from None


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

    # Some endpoints group rows by side instead of returning one flat list.
    grouped: list[dict[str, Any]] = []
    for side in ("home", "away"):
        value = payload.get(side)
        if isinstance(value, list):
            grouped.extend({**row, "_team_side": side} for row in value if isinstance(row, dict))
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


def event_id(event: dict[str, Any]) -> int | None:
    try:
        return int(event.get("id", event.get("event_id")))
    except (TypeError, ValueError):
        return None


def _matches_alias(value: str, aliases: list[str]) -> bool:
    candidate = norm(value)
    if not candidate:
        return False
    return any(
        candidate == norm(alias) or norm(alias) in candidate or candidate in norm(alias)
        for alias in aliases
    )


def pick_match(rows: list[dict[str, Any]]) -> dict[str, Any]:
    for row in rows:
        home, away = side_name(row, "home"), side_name(row, "away")
        if (
            _matches_alias(home, HOME_ALIASES) and _matches_alias(away, AWAY_ALIASES)
        ) or (
            _matches_alias(home, AWAY_ALIASES) and _matches_alias(away, HOME_ALIASES)
        ):
            return row
    raise RuntimeError(
        f"No {HOME_QUERY} vs {AWAY_QUERY} fixture found between {MATCH_DATE_FROM} and {MATCH_DATE_TO}; "
        f"received {len(rows)} finished matches. No Telegram posts were sent."
    )



def get_image(kind: str, entity_id: Any) -> bytes | None:
    """Load the provider's standard image, retaining the player's original background."""
    if entity_id in (None, "", 0, "0"):
        return None
    # Player portraits deliberately use the plain endpoint: no sor/cut-out query.
    # Team badges may use a transparent canvas; player photos must keep their background.
    variants = ["?bg=transparent", ""] if kind == "team" else [""]
    for query in variants:
        url = f"https://sports.bzzoiro.com/img/{kind}/{entity_id}/{query}"
        for attempt in range(3):
            try:
                req = Request(url, headers={"User-Agent": "Hooshball-Graphics/2.0"})
                with urlopen(req, timeout=18) as response:
                    raw = response.read()
                    if response.status == 200 and (raw[:8] == bytes.fromhex("89504e470d0a1a0a") or raw[:4] == b"RIFF" or raw[:3] == bytes.fromhex("ffd8ff")):
                        print(f"Image loaded: {kind} id={entity_id} bytes={len(raw)} (standard background)")
                        return raw
                    break
            except (URLError, TimeoutError, OSError) as exc:
                if attempt == 2:
                    print(f"Optional {kind} image unavailable for id={entity_id}: {type(exc).__name__}")
                else:
                    time.sleep(attempt + 1)
    return None


def get_api(path: str, params: dict[str, Any] | None = None) -> Any:
    query = urlencode(params or {})
    url = f"{BASE}{path}" + (f"?{query}" if query else "")
    for attempt in range(3):
        try:
            return request_json(url, token=API_KEY)
        except RuntimeError as exc:
            transient = any(code in str(exc) for code in ("HTTP 502", "HTTP 503", "HTTP 504"))
            if not transient or attempt == 2:
                raise
            delay = 1.5 * (attempt + 1)
            print(f"Transient BSD API error on {path}: {exc}; retrying in {delay:.1f}s")
            time.sleep(delay)


def fetch_all_pages(path: str, params: dict[str, Any], keys: tuple[str, ...], page_size: int = 200) -> list[dict[str, Any]]:
    """Read every page; the API's default first page can omit older/specific fixtures."""
    output: list[dict[str, Any]] = []
    offset = 0
    while True:
        page_params = {**params, "limit": page_size, "offset": offset}
        payload = get_api(path, page_params)
        page = collection(payload, keys)
        output.extend(page)
        count = payload.get("count") if isinstance(payload, dict) else None
        print(f"BSD pagination {path}: offset={offset}, received={len(page)}, total={count if count is not None else 'unknown'}")
        if len(page) < page_size:
            break
        offset += len(page)
        if count is not None:
            try:
                if offset >= int(count):
                    break
            except (TypeError, ValueError):
                pass
        # A hard safety bound prevents a malformed count from causing an endless loop.
        if offset >= 10000:
            print(f"Stopped pagination safety limit for {path}")
            break
    return output


def find_match_in_team_fixtures(team_id: int) -> dict[str, Any] | None:
    params = {
        "date_from": MATCH_DATE_FROM,
        "date_to": MATCH_DATE_TO,
        "limit": 200,
        "offset": 0,
    }
    payload = get_api(f"/teams/{team_id}/fixtures/", params)
    fixtures = collection(payload, ("fixtures", "matches", "events", "results", "data"))
    print(f"BSD team fixtures for team_id={team_id}: received={len(fixtures)}")
    try:
        return pick_match(fixtures)
    except RuntimeError:
        return None


def search_team_fixture_candidates(names: list[str]) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    diagnostics: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for name in names:
        payload = get_api("/teams/", {"name": name, "gender": "M", "limit": 50, "offset": 0})
        teams = collection(payload, ("teams", "results", "data"))
        print(f"BSD team search '{name}': {len(teams)} candidates")
        for team in teams:
            team_id = first(team, "id", "team_id")
            team_name = text(team)
            if team_id is None or str(team_id) in seen_ids:
                continue
            seen_ids.add(str(team_id))
            params = {
                "date_from": MATCH_DATE_FROM,
                "date_to": MATCH_DATE_TO,
                "limit": 200,
                "offset": 0,
            }
            fixture_payload = get_api(f"/teams/{team_id}/fixtures/", params)
            fixtures = collection(fixture_payload, ("fixtures", "matches", "events", "results", "data"))
            diagnostics.append({
                "team_id": team_id,
                "team_name": team_name,
                "fixture_count": len(fixtures),
            })
            print(f"BSD candidate fixtures: {team_name} (id={team_id}) -> {len(fixtures)}")
            try:
                return pick_match(fixtures), diagnostics
            except RuntimeError:
                continue
    return None, diagnostics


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
        starters = [person_name(p) for p in players if isinstance(p, (dict, str))]
        starters = [p for p in starters if p]
        bench = first(team, "bench", "substitutes", "substitute_players", default=[])
        if isinstance(bench, dict):
            bench = first(bench, "players", "substitutes", default=[])
        bench_names = [person_name(p) for p in bench if isinstance(p, (dict, str))] if isinstance(bench, list) else []
        coach = first(team, "coach", "manager", "head_coach", "coach_name", "manager_name", "coach_data", default=None)
        if coach in (None, ""):
            coach = first(metadata, "coach", "manager", "head_coach", "coach_name", "manager_name", "coach_data", default="")
        coach_name = person_name(coach) if isinstance(coach, dict) else str(coach or "").strip()
        lines.append(f"\n<b>{label}</b>" + (f" — {formation}" if formation else ""))
        lines.append(", ".join(starters) if starters else "Starting lineup unavailable.")
        if bench_names:
            lines.append("SUBSTITUTES: " + ", ".join(bench_names))
        if coach_name:
            lines.append("COACH: " + coach_name)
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


def _event_side(decision: dict[str, Any], goal: dict[str, Any]) -> str | None:
    for row in (decision, goal):
        if isinstance(row.get("is_home"), bool):
            return "home" if row["is_home"] else "away"
        side = str(first(row, "team", "side", default="")).lower()
        if side in {"home", "away"}:
            return side
    return None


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


def player_stats_text(
    payload: Any, home_name: str, away_name: str,
    home_id: Any = None, away_id: Any = None,
    player_names: dict[str, str] | None = None,
) -> tuple[list[str], dict[str, int]]:
    rows = collection(payload, ("player_stats", "players", "stats", "results", "data"))
    player_names = player_names or {}
    grouped: dict[str, list[str]] = {home_name: [], away_name: []}
    diagnostics = {"rows_received": len(rows), "home_players": 0, "away_players": 0, "unassigned_players": 0}

    def nested_id(value: Any) -> Any:
        if isinstance(value, dict):
            return first(value, "id", "team_id")
        return value

    for row in rows:
        # BSD /player-stats/ rows are flat: metrics live beside player_id/team_id.
        stats = first(row, "stats", "statistics", "values", default=row)
        if not isinstance(stats, dict):
            stats = row
        minutes = first(row, "minutes_played", "minutes", default=first(stats, "minutes_played", "minutes", default=0))
        try:
            if int(minutes or 0) <= 0:
                continue
        except (TypeError, ValueError):
            pass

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
            diagnostics["unassigned_players"] += 1
            continue

        player_id = first(row, "player_id", default=first(row.get("player", {}) if isinstance(row.get("player"), dict) else {}, "id"))
        name = player_names.get(str(player_id), "")
        if not name:
            player_obj = first(row, "player", "athlete", "participant", "person", default={})
            name = person_name(player_obj) or person_name(first(row, "player_name", "name", "full_name", default=""))
        if not name:
            diagnostics["unassigned_players"] += 1
            continue

        parts = [f"{k}: {v}" for k, v in (
            ("Minutes", minutes), ("Goals", first(stats, "goals")),
            ("Assists", first(stats, "goal_assist", "assists")),
            ("Shots", first(stats, "total_shots", "shots")),
            ("Passes", first(stats, "total_pass", "total_passes", "passes")),
            ("Tackles", first(stats, "total_tackle", "tackles")),
            ("Rating", first(row, "rating", default=first(stats, "rating"))),
        ) if v is not None]
        grouped[target].append(f"• {name} — " + "، ".join(parts))

    diagnostics["home_players"] = len(grouped[home_name])
    diagnostics["away_players"] = len(grouped[away_name])
    messages = []
    for team in (home_name, away_name):
        body = "\n".join(grouped[team]) if grouped[team] else "Player statistics unavailable for this team."
        messages.append(f"<b>{team}</b>\n{body}")
    return messages, diagnostics


def top_rated_players(
    payload: Any, home_name: str, away_name: str,
    home_id: Any = None, away_id: Any = None,
    player_names: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, int]]:
    rows = collection(payload, ("player_stats", "players", "stats", "results", "data"))
    player_names = player_names or {}
    teams: dict[str, list[dict[str, Any]]] = {home_name: [], away_name: []}
    diagnostics = {"rated_home": 0, "rated_away": 0, "missing_rating": 0}

    def nested_id(value: Any) -> Any:
        return first(value, "id", "team_id") if isinstance(value, dict) else value

    for row in rows:
        stats = first(row, "stats", "statistics", "values", default=row)
        if not isinstance(stats, dict):
            stats = row
        minutes = first(row, "minutes_played", "minutes", default=first(stats, "minutes_played", "minutes", default=0))
        try:
            if float(minutes or 0) <= 0:
                continue
        except (TypeError, ValueError):
            continue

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
            continue

        raw_rating = first(row, "rating", "rating_score", "average_rating", "rating_value",
                           default=first(stats, "rating", "rating_score", "average_rating", "rating_value"))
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

        player_id = first(row, "player_id", default=nested_id(first(row, "player", default={})))
        name = player_names.get(str(player_id), "")
        if not name:
            name = person_name(first(row, "player", "athlete", "participant", "person", default={}))
        if not name:
            name = person_name(first(row, "player_name", "name", "full_name", default=""))
        if not name:
            continue

        teams[target].append({"name": name, "rating": rating})
    diagnostics["rated_home"] = len(teams[home_name])
    diagnostics["rated_away"] = len(teams[away_name])
    return teams[home_name], teams[away_name], diagnostics


def channel_post(message: str) -> str:
    """Append the channel identity once, as the final line of every Telegram post."""
    footer = "🧠⚽️ @Hooshball"
    plain = str(message).rstrip()
    return plain if plain.splitlines()[-1:] == [footer] else f"{plain}\n\n{footer}"


def telegram_send(message: str) -> None:
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    # Plain text avoids parse failures from special characters in player names.
    plain = re.sub(r"</?b>", "", message)
    payload = {"chat_id": CHAT_ID, "text": plain, "disable_web_page_preview": True}
    last_error = None
    for attempt in range(4):
        try:
            response = request_json(url, body=payload)
            if isinstance(response, dict) and response.get("ok") is True:
                time.sleep(0.7)
                return
            raise RuntimeError("Telegram API rejected a message")
        except RuntimeError as exc:
            last_error = exc
            transient = any(code in str(exc) for code in ("Network error", "HTTP 429", "HTTP 500", "HTTP 502", "HTTP 503", "HTTP 504"))
            if not transient or attempt == 3:
                raise
            delay = min(2 ** attempt, 8)
            print(f"Transient Telegram message failure; retry {attempt + 1}/3 in {delay}s: {exc}")
            time.sleep(delay)
    raise last_error or RuntimeError("Telegram message failed")

def telegram_send_photo(photo: bytes, caption: str = "") -> None:
    boundary = f"----Hooshball{time.time_ns()}"
    chunks = []
    def field(name: str, value: str) -> None:
        chunks.extend([
            f"--{boundary}\r\n".encode(),
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode(),
            value.encode("utf-8"), b"\r\n",
        ])
    field("chat_id", CHAT_ID)
    if caption:
        field("caption", caption[:900])
    chunks.extend([
        f"--{boundary}\r\n".encode(),
        b'Content-Disposition: form-data; name="photo"; filename="hooshball.png"\r\n',
        b"Content-Type: image/png\r\n\r\n", photo, b"\r\n",
        f"--{boundary}--\r\n".encode(),
    ])
    req = Request(
        f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto",
        data=b"".join(chunks),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}", "User-Agent": "API-Football2-Telegram-Replay/1.0"},
        method="POST",
    )
    try:
        with urlopen(req, timeout=45) as response:
            result = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode("utf-8")).get("description", "Telegram rejected the photo")
        except Exception:
            detail = "Telegram rejected the photo"
        raise RuntimeError(f"Telegram photo HTTP {exc.code}: {detail}") from None
    except (URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(f"Telegram photo network error ({type(exc).__name__})") from None
    if not isinstance(result, dict) or result.get("ok") is not True:
        raise RuntimeError("Telegram API rejected a photo")
    time.sleep(0.8)


def send_chunked(message: str, limit: int = 3800) -> None:
    if len(message) <= limit:
        telegram_send(message)
        time.sleep(0.7)
        return
    lines = message.splitlines()
    chunk = ""
    for line in lines:
        if len(chunk) + len(line) + 1 > limit and chunk:
            telegram_send(chunk)
            time.sleep(0.7)
            chunk = ""
        chunk += ("\n" if chunk else "") + line
    if chunk:
        telegram_send(chunk)
        time.sleep(0.7)


def main() -> int:
    missing = [name for name, value in (
        ("BZZOIRO_API_KEY", API_KEY), ("TELEGRAM_BOT_TOKEN", BOT_TOKEN), ("TELEGRAM_CHAT_ID", CHAT_ID)
    ) if not value]
    if missing:
        raise RuntimeError("Missing GitHub Actions secret(s): " + ", ".join(missing))

    print(f"Looking up {HOME_QUERY} vs {AWAY_QUERY} between {MATCH_DATE_FROM} and {MATCH_DATE_TO} (UTC)")
    rows = fetch_all_pages(
        "/events/",
        {"date_from": MATCH_DATE_FROM, "date_to": MATCH_DATE_TO, "status": "finished"},
        ("results", "events", "data"),
    )
    print(f"BSD finished events collected across pages: {len(rows)}")
    try:
        match = pick_match(rows)
    except RuntimeError:
        # First use the previously identified Esteghlal ID, then independently search
        # BSD's team catalogue for both sides instead of assuming a team ID or alias.
        match = find_match_in_team_fixtures(2321)
        candidate_diagnostics: list[dict[str, Any]] = []
        if match is None:
            match, candidate_diagnostics = search_team_fixture_candidates(
                HOME_ALIASES + AWAY_ALIASES
            )
        if match is None:
            # Retry the event catalogue without a status filter in case BSD labels
            # this completed match with a different status value.
            all_status_rows = fetch_all_pages(
                "/events/",
                {"date_from": MATCH_DATE_FROM, "date_to": MATCH_DATE_TO},
                ("results", "events", "data"),
            )
            print(f"BSD events without status filter: {len(all_status_rows)}")
            try:
                match = pick_match(all_status_rows)
            except RuntimeError:
                report_data = {
                    "status": "match_not_found",
                    "home_query": HOME_QUERY,
                    "away_query": AWAY_QUERY,
                    "date_from": MATCH_DATE_FROM,
                    "date_to": MATCH_DATE_TO,
                    "finished_events_checked": len(rows),
                    "all_status_events_checked": len(all_status_rows),
                    "team_fixture_candidates": candidate_diagnostics,
                    "note": "No Telegram posts were sent because BSD did not return a verified matching fixture.",
                }
                os.makedirs(os.path.dirname(REPORT) or ".", exist_ok=True)
                with open(REPORT, "w", encoding="utf-8") as report_file:
                    json.dump(report_data, report_file, ensure_ascii=False, indent=2)
                raise RuntimeError(
                    f"No {HOME_QUERY} vs {AWAY_QUERY} fixture found in BSD events "
                    f"({len(rows)} finished / {len(all_status_rows)} all-status rows), "
                    f"or in searched team fixtures. Diagnostic report saved to {REPORT}. "
                    "No Telegram posts were sent."
                )
    mid = event_id(match)
    if mid is None:
        raise RuntimeError("Matched fixture has no numeric event id")
    print(f"Found match id={mid}: {side_name(match, 'home')} vs {side_name(match, 'away')}")

    detail = get_api(f"/events/{mid}/")
    availability = get_api(f"/events/{mid}/availability/")
    lineups = get_api(f"/events/{mid}/lineups/")
    incidents = get_api(f"/events/{mid}/incidents/")
    stats = get_api(f"/events/{mid}/stats/")
    player_stats = get_api(f"/events/{mid}/player-stats/")

    home = side_name(detail, "home") or side_name(match, "home") or HOME_QUERY
    away = side_name(detail, "away") or side_name(match, "away") or AWAY_QUERY
    home_obj = detail.get("home_team") if isinstance(detail.get("home_team"), dict) else {}
    away_obj = detail.get("away_team") if isinstance(detail.get("away_team"), dict) else {}
    competition_obj = first(detail, "league", "competition", "tournament", default=first(match, "league", "competition", default="UEFA Champions League"))
    competition = text(competition_obj)
    competition_id = first(competition_obj, "id", "competition_id", "league_id") if isinstance(competition_obj, dict) else first(detail, "league_id", "competition_id")
    home_fa = translate_team(home, first(home_obj, "id", "team_id"))
    away_fa = translate_team(away, first(away_obj, "id", "team_id"))
    competition_fa = translate_competition(competition_obj, competition_id)
    competition_country = first(competition_obj, "country", "country_name", "region") if isinstance(competition_obj, dict) else first(detail, "country", "country_name")
    country_fa = translate_country(competition_country)
    kickoff = str(first(detail, "event_date", "date", "kickoff", default=first(match, "event_date", "date", default=MATCH_DATE)))
    kickoff = kickoff.replace("T", " ").replace("Z", " UTC")
    final_score = score_text(detail, match)

    home_meta = {**home_obj}
    away_meta = {**away_obj}
    for key in ("coach", "manager", "head_coach", "coach_name", "manager_name", "coach_data"):
        for prefix, meta in (("home", home_meta), ("away", away_meta)):
            value = first(detail, f"{prefix}_{key}", default=None)
            if value not in (None, "") and key not in meta:
                meta[key] = value
    iran_kickoff = _iran_kickoff(kickoff)
    iran_time_text = iran_kickoff.strftime("%H:%M") if iran_kickoff else "زمان نامشخص"
    lineup_message = (
        f"🏟 <b>{home} vs {away}</b>\n"
        f"🏆 {competition}\n"
        f"🕒 ساعت شروع: {iran_time_text} به وقت ایران\n"
        f"{lineup_text(lineups, home, away, home_meta, away_meta)}"
    )
    _, all_goal_rows = goals_text(incidents, home, away)
    goals, disallowed_goals = adjudicate_goals(all_goal_rows, incidents)
    red_card_messages, red_cards = red_cards_text(incidents, home_fa, away_fa)
    lineup_sheets = lineups.get("lineups", {}) if isinstance(lineups, dict) else {}
    home_sheet = lineup_sheets.get("home", {}) if isinstance(lineup_sheets, dict) else {}
    away_sheet = lineup_sheets.get("away", {}) if isinstance(lineup_sheets, dict) else {}
    home_team_id = first(home_sheet, "team_id", default=first(detail, "home_team_id", default=first(home_obj, "id", "team_id")))
    away_team_id = first(away_sheet, "team_id", default=first(detail, "away_team_id", default=first(away_obj, "id", "team_id")))
    player_names: dict[str, str] = {}
    player_ids: dict[str, Any] = {}
    for sheet in (home_sheet, away_sheet):
        if not isinstance(sheet, dict):
            continue
        for list_key in ("players", "starting_xi", "substitutes", "bench"):
            people = sheet.get(list_key)
            if isinstance(people, list):
                for person in people:
                    if isinstance(person, dict) and person.get("id") is not None and person.get("name"):
                        player_names[str(person["id"])] = str(person["name"])
                        player_ids[str(person["name"])] = person["id"]
    player_messages, player_diagnostics = player_stats_text(
        player_stats, home, away, home_team_id, away_team_id, player_names
    )
    home_top_players, away_top_players, rating_diagnostics = top_rated_players(
        player_stats, home, away, home_team_id, away_team_id, player_names
    )

    available = availability.get("available", {}) if isinstance(availability, dict) else {}
    if isinstance(available, dict) and available.get("lineups") and lineups.get("lineup_status") == "confirmed":
        if not (home_sheet.get("players") or home_sheet.get("starting_xi")) or not (away_sheet.get("players") or away_sheet.get("starting_xi")):
            raise RuntimeError("API confirms lineups are available, but one team's starting XI could not be parsed")
    if isinstance(available, dict) and available.get("player_stats"):
        if not player_diagnostics["home_players"] or not player_diagnostics["away_players"]:
            raise RuntimeError("API confirms player statistics are available, but both teams could not be mapped to named players")

    print(f"Availability: {json.dumps(availability, ensure_ascii=False, sort_keys=True)[:1200]}")
    print(f"Lineup status: {lineups.get('lineup_status') if isinstance(lineups, dict) else 'unknown'}")
    print(f"Valid goal events: {len(goals)}; overturned by VAR: {len(disallowed_goals)}")
    print(f"Red-card events extracted: {len(red_cards)}")
    print(f"Player stats diagnostics: {json.dumps(player_diagnostics, ensure_ascii=False, sort_keys=True)}")
    print(f"Player rating diagnostics: {json.dumps(rating_diagnostics, ensure_ascii=False, sort_keys=True)}")

    stats_message = team_stats_text(stats, home, away)
    home_logo_id = first(detail, "home_team_id", default=first(home_obj, "id", "team_id"))
    away_logo_id = first(detail, "away_team_id", default=first(away_obj, "id", "team_id"))
    league_obj = first(detail, "league", "competition", "tournament", default={})
    league_id = first(league_obj, "id") if isinstance(league_obj, dict) else None
    home_logo = get_image("team", home_logo_id)
    away_logo = get_image("team", away_logo_id)
    league_logo = get_image("league", league_id)
    player_photos = {name: get_image("player", pid) for name, pid in player_ids.items()}
    messages: list[tuple[str, str, Any, str]] = [
        ("Match header + lineups", "photo", match_card(home, away, competition, kickoff, "VS", lineup_message, home_logo, away_logo, league_logo), f"🏟 ترکیب رسمی پیش از بازی\n{home_fa} vs {away_fa}\n🏆 {competition_fa}" + (f"\n🌍 {country_fa}" if country_fa else "") + f"\n🕒 ساعت شروع: {iran_time_text} به وقت ایران"),
        ("Kick-off announcement", "text", f"🟢 سوت آغاز بازی!\n🏟 {home_fa} vs {away_fa}", ""),
    ]
    timeline = []
    running_score = {"home": 0, "away": 0}
    # Publish the original goal first, then its later VAR correction if overturned.
    for row in all_goal_rows:
        team_value = first(row, "team", "side", default="")
        side = str(team_value).lower()
        side_norm = norm(team_value)
        is_home = row.get("is_home")
        scoring_side = (
            "home" if is_home is True or side == "home" or side_norm == norm(home)
            else "away" if is_home is False or side == "away" or side_norm == norm(away)
            else None
        )
        scoring_team = home_fa if scoring_side == "home" else away_fa if scoring_side == "away" else "تیم نامشخص"
        player = person_name(first(row, "player", "scorer", "player_name", default=""))
        assist = person_name(first(row, "related_player", "assist", "assisted_by", default=""))
        score_data = row.get("score") if isinstance(row.get("score"), dict) else {}
        event_home = first(score_data, "home", "home_score", default=first(row, "home_score"))
        event_away = first(score_data, "away", "away_score", default=first(row, "away_score"))
        try:
            event_score = (
                int(float(event_home)) if event_home is not None else None,
                int(float(event_away)) if event_away is not None else None,
            )
        except (TypeError, ValueError):
            event_score = (None, None)
        if event_score[0] is not None and event_score[1] is not None:
            running_score = {"home": event_score[0], "away": event_score[1]}
        elif scoring_side:
            running_score[scoring_side] += 1
        score = f"{running_score['home']} - {running_score['away']}"
        goal_player_id = first(row, "player_id", default=first(row.get("player", {}), "id") if isinstance(row.get("player"), dict) else None)
        portrait = get_image("player", goal_player_id) or player_photos.get(player)
        card = goal_card(home, away, scoring_team, player, assist, fmt_minute(row), score, home_logo, away_logo, portrait)
        goal_caption = f"⚽️گل برای {scoring_team}\n👤 {player or 'گلزن نامشخص'}\n⏱ دقیقه {fmt_minute_caption(row)}\n📊 {home_fa} {score} {away_fa}"
        timeline.append((_timeline_second(row), "goal", card, goal_caption))
    for row, message in zip(red_cards, red_card_messages):
        timeline.append((_timeline_second(row), "red-card", message, f"🟥 کارت قرمز در بازی {home_fa} vs {away_fa}"))
    for goal_row, decision in disallowed_goals:
        side = _event_side(decision, goal_row)
        cancelled_team = home_fa if side == "home" else away_fa if side == "away" else "تیم نامشخص"
        player = person_name(first(decision, "player", "player_name", default=first(goal_row, "player", "scorer", "player_name", default="")))
        minute_row = decision if first(decision, "minute", "min") is not None else goal_row
        correction = (
            f"❌ گل {cancelled_team} مردود اعلام شد!\n"
            f"👤 {player or 'گلزن نامشخص'}\n"
            f"⏱ دقیقه {fmt_minute_caption(minute_row)}\n"
            f"📺 تصمیم نهایی VAR: گل پذیرفته نشد."
        )
        timeline.append((
            _timeline_second(decision),
            "goal-disallowed", correction, f"❌ گل {cancelled_team} مردود شد | {home_fa} vs {away_fa}"
        ))
    # At identical timestamps, publish the goal before its VAR correction.
    timeline.sort(key=lambda item: (item[0], 0 if item[1] == "goal" else 1))
    for index, (_, kind, content, caption) in enumerate(timeline, 1):
        label = "Goal event" if kind == "goal" else "Red card" if kind == "red-card" else "VAR disallowed-goal correction"
        messages.append((f"{label} {index}", "photo" if kind == "goal" else "text", content, caption))
    if not goals and not red_cards and not disallowed_goals:
        messages.append(("Match incidents", "text", f"ℹ️ رویداد مهمی در بازی {home_fa} vs {away_fa} ثبت نشده است.", ""))
    messages.extend([
        ("نتیجهٔ نهایی مسابقه", "photo", result_card(home, away, competition, final_score, home_logo, away_logo, league_logo), f"🏁 نتیجهٔ نهایی بازی\n🏟 {home_fa} {final_score} {away_fa}\n🏆 {competition_fa}" + (f"\n🌍 {country_fa}" if country_fa else "")),
        ("Team statistics", "photo", stats_card(home, away, stats_message, home_logo, away_logo), f"📊 آمار مسابقه\n🏟 {home_fa} vs {away_fa}"),
    ])
    messages.append(("Top-rated players", "photo", top_players_card(home, away, home_top_players, away_top_players, home_logo, away_logo, player_photos), f"⭐️ برترین بازیکنان مسابقه\n🏟 {home_fa} و {away_fa}"))

    sent = []
    for label, kind, content, caption in messages:
        print(f"Sending: {label} ({kind})")
        if kind == "photo":
            telegram_send_photo(content, channel_post(caption))
        else:
            send_chunked(channel_post(str(content)))
        sent.append(label)

    import pathlib
    pathlib.Path(REPORT).parent.mkdir(parents=True, exist_ok=True)
    pathlib.Path(REPORT).write_text(json.dumps({
        "match_id": mid, "date": MATCH_DATE, "home": home, "away": away,
        "competition": competition, "kickoff": kickoff, "final_score": final_score,
        "goals": len(goals), "disallowed_goals": len(disallowed_goals), "red_cards": len(red_cards), "messages_sent": sent, "sent_at": datetime.now(timezone.utc).isoformat(),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Successfully sent {len(sent)} ordered Telegram messages, including image cards.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        # Deliberately print only a sanitized error string; never dump request headers or secrets.
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
