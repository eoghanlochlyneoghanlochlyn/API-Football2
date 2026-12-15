#!/usr/bin/env python3
"""Efficient live-match notifier for the BSD Football API."""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from bsd_client import BSDAPIError, BSDClient, BSDQuotaExhausted
from match_selection import fixture_selection_reason, load_selection, load_bsd_mapping, event_team_parts
from state_manager import RuntimeState, load_manual_matches
from telegram_sender import send_text, send_photo, edit_photo, TelegramError
from match_helpers import (
    first, person_name, side_name, fmt_minute_caption, _timeline_second,
    lineup_text, score_text, team_stats_text, top_rated_players, lineup_player_index,
)
from hooshball_telegram_design import match_card, goal_card, result_card, stats_card, top_players_card
from hooshball_name_translations import translate_team, translate_competition, competition_name


IRAN_TZ = "Asia/Tehran"
DISCOVERY_INTERVAL_MINUTES = 60
FIXTURE_CHANGES_INTERVAL_MINUTES = 5
STATUS_RECHECK_MINUTES = 5
LINEUP_RECHECK_MINUTES = 5
STATS_SETTLE_MINUTES = 5
STATS_RECHECK_MINUTES = 5
# Target the first delivery within one hour, but do not stop retrying if
# BSD publishes player ratings late. Back off to protect the daily API quota.
STATS_DEADLINE_MINUTES = 55
STATS_POST_DEADLINE_RECHECK_MINUTES = 15
STATS_SLOW_RECHECK_MINUTES = 60
STATS_MAX_RETRY_HOURS = 48


def stats_recheck_interval_minutes(age: timedelta) -> int:
    if age <= timedelta(minutes=STATS_DEADLINE_MINUTES):
        return STATS_RECHECK_MINUTES
    if age <= timedelta(hours=3):
        return STATS_POST_DEADLINE_RECHECK_MINUTES
    return STATS_SLOW_RECHECK_MINUTES


POSTPONED_RECHECK_MINUTES = 60
POSTPONED_RECHECK_AFTER_DAY_MINUTES = 360
POSTPONED_WITHOUT_REPLACEMENT_RETENTION_DAYS = 14

LIVE_STATUSES = {
    "inprogress", "in_progress", "live", "playing", "1h", "2h", "ht", "et", "pen",
    "first_half", "second_half", "half_time", "extra_time", "penalties",
}
FINISHED_STATUSES = {
    "finished", "ft", "aet", "ap", "full_time", "completed", "ended",
}
DISRUPTED_STATUSES = {
    "postponed", "cancelled", "canceled", "unresolved", "abandoned", "suspended", "walkover", "awarded",
}


def utc_iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def parse_date(value: Any) -> datetime | None:
    raw = str(value or "").strip().replace("Z", "+00:00").removesuffix(" UTC")
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
    except ValueError:
        return None


def event_datetime(event: dict[str, Any]) -> datetime | None:
    return parse_date(first(event, "event_date", "date", "kickoff", "start_time"))


def in_discovery_window(event: dict[str, Any], now: datetime, hours: float) -> bool:
    kickoff = event_datetime(event)
    if kickoff is None:
        return False
    start = now.astimezone(timezone.utc)
    return start <= kickoff <= start + timedelta(hours=hours)


def interval_due(value: Any, now: datetime, minutes: float) -> bool:
    checked = parse_date(value)
    return checked is None or now.astimezone(timezone.utc) - checked >= timedelta(minutes=minutes)


def discovery_due(last_scan: dict[str, Any] | None, now: datetime, interval_minutes: float = DISCOVERY_INTERVAL_MINUTES) -> bool:
    return interval_due((last_scan or {}).get("at"), now, interval_minutes)


def status_text(value: Any) -> str:
    if isinstance(value, dict):
        value = first(value, "name", "status", "short_name", default="")
    return str(value or "").strip().lower().replace("-", "_").replace(" ", "_")


def is_live(event: dict[str, Any]) -> bool:
    status = status_text(event.get("status"))
    return status in LIVE_STATUSES or any(
        token in status for token in ("in_progress", "inprogress", "playing", "first_half",
                                      "second_half", "half_time", "extra_time", "penalt")
    )


def is_finished(event: dict[str, Any]) -> bool:
    status = status_text(event.get("status"))
    return status in FINISHED_STATUSES or any(
        token in status for token in ("finished", "full_time", "after_penalties", "after_extra_time", "completed")
    )


def is_disrupted(event: dict[str, Any]) -> bool:
    return status_text(event.get("status")) in DISRUPTED_STATUSES


def event_key(row: dict[str, Any], index: int, kind: str) -> str:
    stable = first(row, "id", "event_id", "incident_id")
    if stable is not None:
        return f"{kind}:{stable}"
    player = first(row, "player_id", "player_name", default=person_name(row.get("player")))
    return f"{kind}:{player}:{first(row, 'minute', 'min', default='?')}:{index}"


def goal_fingerprint(row: dict[str, Any], side: str, kind: str) -> str:
    """Identify a goal by match facts, not the provider's mutable event ID."""
    player_id = first(
        row, "player_id",
        default=(row.get("player") or {}).get("id") if isinstance(row.get("player"), dict) else None,
    )
    player = person_name(first(row, "player", "scorer", "player_name", default=""))
    player_key = str(player_id) if player_id is not None else re.sub(r"[^a-z0-9]", "", player.casefold())
    minute = first(row, "minute", "min", default="?")
    added = first(row, "added_time", "addedTime", default=0)
    return f"{kind}|{side}|{player_key}|{minute}|{added}"

def goal_identity(row: dict[str, Any]) -> str | None:
    """Stable identity shared by conflicting goal/own-goal records for one incident."""
    player_id = first(
        row, "player_id",
        default=(row.get("player") or {}).get("id") if isinstance(row.get("player"), dict) else None,
    )
    player = person_name(first(row, "player", "scorer", "player_name", default=""))
    player_key = str(player_id) if player_id is not None else re.sub(r"[^a-z0-9]", "", player.casefold())
    if not player_key:
        return None
    minute = first(row, "minute", "min", default="?")
    added = first(row, "added_time", "addedTime", default=0)
    return f"{player_key}|{minute}|{added}"


def preferred_goal_duplicate_indices(rows: list[dict[str, Any]]) -> set[int]:
    """Suppress duplicate goal rows, preferring explicit own-goal classification."""
    groups: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    priority = {"goal": 0, "penalty_goal": 1, "own_goal": 2}
    for index, row in enumerate(rows):
        if status_text(row.get("type")) not in priority:
            continue
        identity = goal_identity(row)
        if identity:
            groups.setdefault(identity, []).append((index, row))
    duplicates: set[int] = set()
    for entries in groups.values():
        if len(entries) < 2:
            continue
        winner = max(entries, key=lambda item: priority.get(status_text(item[1].get("type")), 0))[0]
        duplicates.update(index for index, _row in entries if index != winner)
    return duplicates


def competition_mapping_for_event(event: dict[str, Any], mapping: dict) -> tuple[str | None, Any]:
    league = event.get("league") or event.get("competition") or event.get("tournament") or {}
    bsd_id = str((league.get("id") or league.get("league_id")) if isinstance(league, dict)
                 else first(event, "league_id", "competition_id", default=""))
    for source_id, row in mapping.get("competitions", {}).items():
        if row.get("status") == "MATCHED" and str(row.get("bsd_id")) == bsd_id:
            return source_id, row.get("stages") or []
    return None, []


def discover(client: BSDClient, state: RuntimeState, dry_run: bool = False) -> int:
    config, catalog = load_selection()
    mapping = load_bsd_mapping()
    now = datetime.now(timezone.utc)
    if not discovery_due(state.data.get("last_scan"), now):
        for manual in load_manual_matches():
            match_id = first(manual, "event_id", "id", "match_id")
            if match_id is not None:
                # A manual pin must also promote an already-queued automatic fixture.
                state.upsert_match(manual, "manual_override", "manual", force_refresh=True)
        print(
            "Discovery skipped: cached fixture queue is fresh "
            f"({state.data.get('last_scan', {}).get('at')}); {len(state.matches)} saved match(es)."
        )
        return 0

    window_hours = float(config.get("window_hours", 24))
    date_from = now.date().isoformat()
    date_to = (now + timedelta(hours=window_hours)).date().isoformat()
    # Do not constrain this scan to "upcoming": events can cross into live
    # status between scans and must still be discoverable by date.
    fixtures = client.all_pages(
        "/events/",
        {"date_from": date_from, "date_to": date_to},
        page_size=200,
        keys=("results", "events", "fixtures", "matches", "data"),
    )
    selected = 0
    for fixture in fixtures:
        if not in_discovery_window(fixture, now, window_hours):
            continue
        if is_disrupted(fixture) or is_finished(fixture):
            continue
        _, stages = competition_mapping_for_event(fixture, mapping)
        reason = fixture_selection_reason(fixture, config, catalog, mapping, stages)
        if not reason:
            continue
        match_id = first(fixture, "id", "event_id")
        if match_id is None:
            continue
        state.upsert_match(fixture, reason, "auto")
        selected += 1

    for manual in load_manual_matches():
        match_id = first(manual, "event_id", "id", "match_id")
        if match_id is not None:
            # Refresh metadata while preserving delivery markers and manual priority.
            state.upsert_match(manual, "manual_override", "manual", force_refresh=True)

    # Keep completed/disrupted records briefly for audit, then remove old
    # automatic entries. A postponed fixture with a replacement is retained
    # until that replacement has actually been added to the queue.
    for key, record in list(state.matches.items()):
        if record.get("source") == "manual":
            continue
        record_status = status_text(
            record.get("api_status") or first(record.get("event", {}), "status", default=record.get("status"))
        )
        if record_status in DISRUPTED_STATUSES:
            disrupted_at = parse_date(record.get("disrupted_at") or record.get("last_status_change_at"))
            replacement_id = first(record.get("event", {}), "replaced_by")
            replacement_missing = replacement_id is not None and str(replacement_id) not in state.matches
            age = now - disrupted_at if disrupted_at else timedelta(0)
            if record_status == "postponed":
                prune_postponed = (
                    age > timedelta(days=POSTPONED_WITHOUT_REPLACEMENT_RETENTION_DAYS)
                    and replacement_id is None
                ) or (age > timedelta(hours=48) and replacement_id is not None and not replacement_missing)
                if prune_postponed:
                    del state.matches[key]
            elif disrupted_at and age > timedelta(hours=48):
                del state.matches[key]
            continue
        if record.get("status") not in {"finished", "finished_pending_stats"}:
            continue
        finished_at = parse_date(record.get("finished_at"))
        if finished_at and now - finished_at > timedelta(hours=48):
            if record.get("final_stats_closed") or all(
                k in record.get("sent", {}) for k in ("full_time", "team_stats", "top_players")
            ):
                del state.matches[key]

    state.data["last_scan"] = {
        "at": utc_iso(now),
        "window_from": date_from,
        "window_to": date_to,
        "fixtures_seen": len(fixtures),
        "eligible_added_or_refreshed": selected,
    }
    state.save()
    print(f"Discovery: {len(fixtures)} fixtures scanned; {selected} eligible; manual matches retained.")
    return selected


def event_images(client: BSDClient, detail: dict[str, Any]) -> tuple[bytes | None, bytes | None, bytes | None]:
    home = detail.get("home_team") if isinstance(detail.get("home_team"), dict) else {}
    away = detail.get("away_team") if isinstance(detail.get("away_team"), dict) else {}
    league = first(detail, "league", "competition", "tournament", default={})
    league_id = league.get("id") if isinstance(league, dict) else first(detail, "league_id")
    return (
        client.image("team", first(detail, "home_team_id", default=first(home, "id", "team_id"))),
        client.image("team", first(detail, "away_team_id", default=first(away, "id", "team_id"))),
        client.image("league", league_id),
    )


def send_once(
    state: RuntimeState,
    event_id: str,
    key: str,
    kind: str,
    content: Any,
    caption: str = "",
    dry_run: bool = False,
) -> bool:
    record = state.get(event_id)
    if not record or key in record.setdefault("sent", {}):
        return False
    if dry_run:
        print(f"DRY RUN: would send {key} for match {event_id}")
        return False
    if kind == "photo":
        if not content:
            raise RuntimeError(f"Cannot send {key}: image renderer returned no photo")
        send_photo(content, caption)
    else:
        send_text(str(content))
    # Telegram acknowledgement is the commit point for this individual message.
    state.mark_sent(event_id, key)
    state.save()
    print(f"Sent {key} for match {event_id}")
    return True

def deliver_goal_notification(
    state: RuntimeState,
    event_id: str,
    key: str,
    identity: str,
    fingerprint: str,
    kind: str,
    side: str,
    photo: bytes,
    caption: str,
    dry_run: bool = False,
) -> bool:
    """Send a goal once, or edit its existing Telegram photo when its attribution changes."""
    record = state.get(event_id)
    if not record:
        return False
    existing = record.setdefault("goal_notifications", {}).get(identity)
    if dry_run:
        action = "edit" if existing and existing.get("message_id") else "send"
        print(f"DRY RUN: would {action} goal {identity} for match {event_id}")
        return False

    if existing and existing.get("fingerprint") == fingerprint:
        state.mark_sent(event_id, key)
        state.save()
        return False

    message_id = existing.get("message_id") if existing else None
    if message_id:
        try:
            edit_photo(int(message_id), photo, caption)
            action = "edited"
            print(f"Edited goal message {message_id} for match {event_id}")
        except TelegramError as exc:
            detail = str(exc).lower()
            if "message is not modified" in detail:
                action = "already_current"
            elif detail.startswith("telegram http "):
                # Telegram explicitly rejected the edit (e.g. deleted/inaccessible message).
                # Network errors remain retryable and must not trigger a duplicate send.
                message_id = send_photo(photo, caption)
                action = "replacement_sent"
                print(f"Could not edit old goal message; sent replacement for match {event_id}")
            else:
                raise
    else:
        message_id = send_photo(photo, caption)
        action = "sent"
        print(f"Sent goal {key} for match {event_id}")

    state.mark_sent(event_id, key)
    record["goal_notifications"][identity] = {
        "message_id": message_id or (existing or {}).get("message_id"),
        "fingerprint": fingerprint,
        "kind": kind,
        "side": side,
        "caption": caption,
    }
    fingerprints = record.setdefault("sent_goal_fingerprints", [])
    if fingerprint not in fingerprints:
        fingerprints.append(fingerprint)
    state.save()
    return action in {"sent", "edited", "replacement_sent"}


def has_final_score(detail: dict[str, Any], fallback: dict[str, Any] | None = None) -> bool:
    fallback = fallback or {}
    home = first(detail, "home_score", default=first(fallback, "home_score"))
    away = first(detail, "away_score", default=first(fallback, "away_score"))
    try:
        float(home)
        float(away)
        return True
    except (TypeError, ValueError):
        return False


def final_score_text(detail: dict[str, Any], fallback: dict[str, Any] | None = None) -> str:
    """Format the final score, adding extra-time goals and an explicit shootout score."""
    fallback = fallback or {}
    home = first(detail, "home_score", default=first(fallback, "home_score"))
    away = first(detail, "away_score", default=first(fallback, "away_score"))
    try:
        home_total, away_total = int(home), int(away)
    except (TypeError, ValueError):
        return score_text(detail, fallback)

    extra = detail.get("extra_time_score")
    if isinstance(extra, dict):
        extra_home = first(extra, "home", "home_score")
        extra_away = first(extra, "away", "away_score")
        try:
            if extra_home is not None and extra_away is not None:
                home_total += int(extra_home)
                away_total += int(extra_away)
        except (TypeError, ValueError):
            pass

    result = f"{home_total} - {away_total}"
    penalties = detail.get("penalty_shootout")
    if isinstance(penalties, dict):
        pen_home = first(penalties, "home_score", "home", "home_goals")
        pen_away = first(penalties, "away_score", "away", "away_goals")
        if isinstance(pen_home, dict):
            pen_home = first(pen_home, "score", "goals")
        if isinstance(pen_away, dict):
            pen_away = first(pen_away, "score", "goals")
        try:
            result += f" (pen. {int(pen_home)} - {int(pen_away)})"
        except (TypeError, ValueError):
            pass
    return result


def _unpack_names(record: dict[str, Any], detail: dict[str, Any] | None = None) -> tuple[str, str, str, str, str, str]:
    event = detail or record.get("event", {})
    saved = record.get("event", {})
    home = side_name(event, "home") or side_name(saved, "home") or "Home"
    away = side_name(event, "away") or side_name(saved, "away") or "Away"
    home_obj = event.get("home_team") if isinstance(event.get("home_team"), dict) else {}
    away_obj = event.get("away_team") if isinstance(event.get("away_team"), dict) else {}
    competition_obj = first(event, "league", "competition", "tournament", default={})
    comp_id = first(competition_obj, "id", "league_id", "competition_id") if isinstance(competition_obj, dict) else None
    if comp_id is None:
        comp_id = first(event, "league_id", "competition_id", "tournament_id")
    # BSD often supplies only league_id. Resolve that ID to the verified
    # English name first, then translate using the corresponding source ID.
    competition = competition_name(competition_obj, comp_id)
    home_fa = translate_team(home, first(home_obj, "id", "team_id", default=first(event, "home_team_id")))
    away_fa = translate_team(away, first(away_obj, "id", "team_id", default=first(event, "away_team_id")))
    competition_fa = translate_competition(competition_obj, comp_id)
    return home, away, competition, home_fa, away_fa, competition_fa


def _line_side(row: dict[str, Any], home: str, away: str) -> str:
    if isinstance(row.get("is_home"), bool):
        return "home" if row["is_home"] else "away"
    team = row.get("team")
    if isinstance(team, dict):
        team = first(team, "name", "side", "id")
    value = str(team or row.get("side") or "").strip().lower()
    if value in {"home", home.lower()}:
        return "home"
    if value in {"away", away.lower()}:
        return "away"
    return "unknown"


def _commentary_rows(payload: Any) -> list[dict[str, Any]]:
    return BSDClient.rows(payload, keys=("commentary", "results", "events", "data"))


def _is_goal_cancellation(row: dict[str, Any]) -> bool:
    decision = str(first(row, "decision", "outcome", default="")).lower().replace("_", "").replace("-", "")
    if decision in {"goalnotawarded", "disallowedgoal", "goaloverturned"}:
        return True
    text = str(first(row, "text", "commentary", "description", default="")).lower()
    patterns = (
        "goal disallowed", "goal is disallowed", "goal has been disallowed",
        "goal not awarded", "goal is not awarded", "goal overturned", "goal is overturned",
        "goal ruled out", "goal is ruled out", "goal has been ruled out",
        "goal cancelled", "goal is cancelled", "goal canceled", "goal is canceled",
        "disallowed goal", "not awarded", "overturned goal",
    )
    return any(pattern in text for pattern in patterns)


def _is_red_card_incident(row: dict[str, Any]) -> bool:
    kind = status_text(first(row, "type", "incident_type", "event_type", default=""))
    card = first(row, "card", "card_type", "colour", "color", "incident_subtype", default="")
    if isinstance(card, dict):
        card = first(card, "name", "type", "color", default="")
    marker = f"{kind} {card}".lower().replace("-", "_").replace(" ", "_")
    return "red" in marker or "second_yellow" in marker


def _is_red_card_rescission(row: dict[str, Any]) -> bool:
    if status_text(row.get("type")) != "var":
        return False
    text = " ".join(str(row.get(key) or "") for key in ("text", "commentary", "description", "decision")).lower()
    card_terms = ("red card", "sending off", "second yellow", "second-yellow")
    reversal_terms = ("rescinded", "overturned", "withdrawn", "annulled", "cancelled", "canceled", "reversed")
    return any(term in text for term in card_terms) and any(term in text for term in reversal_terms)


def _same_card(row: dict[str, Any], incident: dict[str, Any]) -> bool:
    row_player = first(row, "player_id", default=first(row.get("player", {}) if isinstance(row.get("player"), dict) else {}, "id"))
    inc_player = first(incident, "player_id", default=first(incident.get("player", {}) if isinstance(incident.get("player"), dict) else {}, "id"))
    if row_player is not None and inc_player is not None and str(row_player) != str(inc_player):
        return False
    row_min = first(row, "minute", "min")
    inc_min = first(incident, "minute", "min")
    try:
        if row_min is not None and inc_min is not None and abs(float(row_min) - float(inc_min)) > 1:
            return False
    except (TypeError, ValueError):
        pass
    if _line_side(row, "home", "away") != "unknown" and _line_side(incident, "home", "away") != "unknown":
        if _line_side(row, "home", "away") != _line_side(incident, "home", "away"):
            return False
    return row_player is not None or (
        person_name(row.get("player")) and person_name(row.get("player")) == person_name(incident.get("player"))
    )


def _card_is_rescinded(row: dict[str, Any], incidents: Any) -> bool:
    if row.get("rescinded") is True:
        return True
    incident_rows = BSDClient.rows(incidents, keys=("incidents", "events", "results", "data"))
    return any(
        _is_red_card_incident(incident)
        and _same_card(row, incident)
        and incident.get("rescinded") is True
        for incident in incident_rows
    )


def process_commentary(client: BSDClient, state: RuntimeState, event_id: str, dry_run: bool) -> int:
    record = state.get(event_id)
    if not record:
        return 0
    last_id = record.get("last_dry_run_commentary_id") if dry_run else record.get("last_commentary_id")
    params = {"since": last_id} if last_id else None
    payload = client.event_resource(event_id, "commentary", params)
    rows = _commentary_rows(payload)
    if not rows:
        return 0

    home, away, competition, home_fa, away_fa, _ = _unpack_names(record)
    detail = record.get("event", {})
    home_obj = detail.get("home_team") if isinstance(detail.get("home_team"), dict) else {}
    away_obj = detail.get("away_team") if isinstance(detail.get("away_team"), dict) else {}
    cache: dict[str, Any] = {}

    def assets() -> tuple[bytes | None, bytes | None, bytes | None]:
        if "images" not in cache:
            cache["images"] = event_images(client, detail)
        return cache["images"]

    new_cards = [
        row for row in rows
        if status_text(row.get("type")) in {"red_card", "second_yellow_card"}
        and row.get("rescinded") is not True
    ]
    red_card_reversals = [row for row in rows if _is_red_card_rescission(row)]
    incidents = client.event_resource(event_id, "incidents") if (new_cards or red_card_reversals) else []
    sent_count = 0
    duplicate_goal_indices = preferred_goal_duplicate_indices(rows)

    for index, row in enumerate(rows):
        kind = status_text(row.get("type"))
        stable_id = first(row, "id", "event_id")
        if stable_id is None:
            stable_id = event_key(row, index, "commentary")
        key = f"commentary:{stable_id}"
        minute = fmt_minute_caption(row)
        side = _line_side(row, home, away)
        player = person_name(first(row, "player", "scorer", "player_name", default=""))
        is_goal = kind in {"goal", "penalty_goal", "own_goal"}
        fingerprint = goal_fingerprint(row, side, kind) if is_goal else None
        if key in record.get("sent", {}):
            continue
        if is_goal and index in duplicate_goal_indices:
            # One provider snapshot can contain both a goal and own_goal row
            # for the same player/minute. Keep the explicit own-goal row only.
            state.mark_sent(event_id, key)
            record.setdefault("seen_goal_commentary_ids", []).append(str(stable_id))
            state.save()
            continue
        if fingerprint and fingerprint in record.get("sent_goal_fingerprints", []) and not record.get("goal_notifications", {}).get(goal_identity(row) or ""):
            record.setdefault("seen_goal_commentary_ids", []).append(str(stable_id))
            continue

        if is_goal:
            score = row.get("score") if isinstance(row.get("score"), dict) else {}
            score_value = f"{first(score, 'home', default='?')} - {first(score, 'away', default='?')}"
            team = home if side == "home" else away if side == "away" else "Unknown team"
            assist = person_name(first(row, "related_player", "assist", "assisted_by", default=""))
            caption = (
                f"⚽️ گل برای {home_fa if side == 'home' else away_fa if side == 'away' else 'تیم نامشخص'}\n"
                f"👤 {player or 'گلزن نامشخص'}\n⏱ دقیقه {minute}\n"
                f"📊 {home_fa} {score_value} {away_fa}"
            )
            portrait = client.image(
                "player",
                first(row, "player_id", default=(row.get("player") or {}).get("id") if isinstance(row.get("player"), dict) else None),
            )
            home_logo, away_logo, _ = assets()
            photo = goal_card(home, away, team, player or "Unknown player", assist, f"{minute}′",
                              score_value, home_logo, away_logo, portrait)
            identity = goal_identity(row) or fingerprint
            if deliver_goal_notification(
                state, event_id, key, identity, fingerprint, kind, side,
                photo, caption, dry_run,
            ):
                sent_count += 1

        elif kind == "var" and _is_goal_cancellation(row):
            team_fa = home_fa if side == "home" else away_fa if side == "away" else "تیم نامشخص"
            score = row.get("score") if isinstance(row.get("score"), dict) else {}
            result_line = ""
            if score.get("home") is not None and score.get("away") is not None:
                result_line = f"\n📊 نتیجه پس از بازبینی: {score['home']} - {score['away']}"
            message = (
                f"❌ گل {team_fa} مردود اعلام شد!\n"
                f"👤 {player or 'بازیکن نامشخص'}\n⏱ دقیقه {minute}\n"
                f"📺 تصمیم نهایی VAR: گل پذیرفته نشد.{result_line}"
            )
            if send_once(state, event_id, key, "text", message, dry_run=dry_run):
                sent_count += 1

        elif kind in {"red_card", "second_yellow_card"}:
            if _card_is_rescinded(row, incidents):
                record.setdefault("rescinded_commentary_ids", []).append(str(stable_id))
                continue
            team_fa = home_fa if side == "home" else away_fa if side == "away" else "تیم نامشخص"
            message = (
                f"🟥 کارت قرمز | دقیقه {minute}\n"
                f"{player or 'بازیکن نامشخص'} — {team_fa}"
            )
            sent_now = send_once(state, event_id, key, "text", message, dry_run=dry_run)
            if sent_now:
                sent_count += 1
            if not dry_run and (sent_now or key in record.get("sent", {})):
                announced = record.setdefault("announced_red_cards", {})
                announced[str(stable_id)] = {
                    "commentary_id": str(stable_id),
                    "player_id": first(row, "player_id", default=(row.get("player") or {}).get("id") if isinstance(row.get("player"), dict) else None),
                    "player": player,
                    "minute": first(row, "minute", "min"),
                    "side": side,
                    "correction_sent": False,
                }
                state.save()

        elif kind == "var" and _is_red_card_rescission(row):
            announced = record.setdefault("announced_red_cards", {})
            player_id = first(row, "player_id", default=(row.get("player") or {}).get("id") if isinstance(row.get("player"), dict) else None)
            minute_value = first(row, "minute", "min")
            matching_id = None
            for card_id, card in announced.items():
                if card.get("correction_sent"):
                    continue
                if player_id is not None and card.get("player_id") is not None:
                    if str(player_id) != str(card.get("player_id")):
                        continue
                elif player and str(card.get("player") or "").casefold() != player.casefold():
                    continue
                if side != "unknown" and card.get("side") not in (None, "unknown", side):
                    continue
                try:
                    if minute_value is not None and card.get("minute") is not None:
                        if abs(float(minute_value) - float(card["minute"])) > 2:
                            continue
                except (TypeError, ValueError):
                    pass
                matching_id = card_id
                break
            if matching_id is not None:
                card = announced[matching_id]
                team_fa = home_fa if card.get("side") == "home" else away_fa if card.get("side") == "away" else "تیم نامشخص"
                message = (
                    f"⚠️ کارت قرمز {team_fa} پس از بازبینی VAR لغو شد.\n"
                    f"👤 {card.get('player') or player or 'بازیکن نامشخص'}\n"
                    f"⏱ دقیقه {card.get('minute') or minute_value or '?'}\n"
                    "📺 تصمیم نهایی: اخراج تأیید نشد."
                )
                correction_key = f"red-card-correction:{stable_id}"
                if send_once(state, event_id, correction_key, "text", message, dry_run=dry_run):
                    sent_count += 1
                    card["correction_sent"] = True
                    state.save()

    # Advance only after every new line has been processed. If Telegram fails,
    # already-acknowledged lines remain idempotent and the rest are retried.
    last_row_id = first(rows[-1], "id", "event_id")
    if last_row_id is not None:
        if dry_run:
            record["last_dry_run_commentary_id"] = str(last_row_id)
        else:
            record["last_commentary_id"] = str(last_row_id)
    state.save()
    return sent_count


def _lineup_sheet_data(sheet: dict[str, Any]) -> tuple[list[Any], list[Any], bool]:
    """Return starters, substitutes and whether the substitute list was supplied."""
    starters = first(sheet, "starting_xi", "starting", "lineup", "xi")
    if isinstance(starters, dict):
        starters = first(starters, "players", "items", "lineup", default=[])
    if not isinstance(starters, list):
        starters = []

    all_players = first(sheet, "players")
    if not starters and isinstance(all_players, list):
        tagged_starters = [
            row for row in all_players if isinstance(row, dict)
            and any(row.get(flag) is True for flag in ("is_starting", "is_starter", "starting"))
        ]
        if tagged_starters:
            starters = tagged_starters
        elif len(all_players) == 11:
            starters = all_players

    bench_marker = next(
        (key for key in ("bench", "substitutes", "substitute_players") if key in sheet),
        None,
    )
    bench_known = bench_marker is not None and sheet.get(bench_marker) is not None
    bench = sheet.get(bench_marker) if bench_known else []
    if isinstance(bench, dict):
        bench = first(bench, "players", "substitutes", "items", default=[])
    if not isinstance(bench, list):
        bench_known = False
        bench = []

    if not bench and isinstance(all_players, list):
        tagged_bench = [
            row for row in all_players if isinstance(row, dict)
            and any(row.get(flag) is True for flag in ("is_substitute", "is_bench", "is_reserve"))
        ]
        if tagged_bench:
            bench = tagged_bench
            bench_known = True
    return starters, bench, bench_known


def lineup_is_publishable(payload: Any, allow_incomplete_bench: bool = False) -> bool:
    root = payload if isinstance(payload, dict) else {}
    sheets = root.get("lineups") if isinstance(root.get("lineups"), dict) else root
    home = sheets.get("home") if isinstance(sheets.get("home"), dict) else {}
    away = sheets.get("away") if isinstance(sheets.get("away"), dict) else {}
    home_starters, home_bench, home_bench_known = _lineup_sheet_data(home)
    away_starters, away_bench, away_bench_known = _lineup_sheet_data(away)
    valid_home = sum(bool(person_name(row)) for row in home_starters)
    valid_away = sum(bool(person_name(row)) for row in away_starters)
    if valid_home < 11 or valid_away < 11:
        return False
    # Inside the final 30 minutes, confirmed starting XIs are sufficient.
    # Bench data may be absent or empty and must not block publication.
    if allow_incomplete_bench:
        return True

    # Earlier than 30 minutes before kickoff, require actual substitutes
    # for both teams and a supplied bench list.
    home_subs = sum(bool(person_name(person)) for person in home_bench)
    away_subs = sum(bool(person_name(person)) for person in away_bench)
    return home_bench_known and away_bench_known and home_subs > 0 and away_subs > 0


def _team_stats_complete(payload: Any) -> bool:
    root = payload if isinstance(payload, dict) else {}
    stats = root.get("stats") if isinstance(root.get("stats"), dict) else root
    home = stats.get("home") if isinstance(stats, dict) else None
    away = stats.get("away") if isinstance(stats, dict) else None
    if not isinstance(home, dict) or not isinstance(away, dict):
        return False
    return any(value is not None for value in home.values()) and any(
        value is not None for value in away.values()
    )


def _player_stats_complete(home_top: list[Any], away_top: list[Any]) -> bool:
    # The published player panel promises the three highest-rated players
    # from each side; do not publish a one-sided or partial panel.
    return len(home_top) >= 3 and len(away_top) >= 3


def maybe_send_lineups(client: BSDClient, state: RuntimeState, event_id: str, dry_run: bool) -> None:
    record = state.get(event_id)
    if not record or record.get("sent", {}).get("lineups"):
        return

    # Revalidate selected-club fixtures against stable BSD team IDs before
    # publishing a lineup. This also protects old persisted queues created
    # before strict ID matching was introduced.
    if record.get("selection_reason") == "selected_club":
        config, catalog = load_selection()
        mapping = load_bsd_mapping()
        current_reason = fixture_selection_reason(
            record.get("event", {}), config, catalog, mapping
        )
        if current_reason != "selected_club":
            record["selection_rejected_reason"] = "selected_club_team_id_mismatch"
            state.save()
            print(f"Skipped lineup for {event_id}: selected club name did not match its BSD team ID.")
            return

    kickoff = event_datetime(record.get("event", {}))
    if kickoff is None:
        return
    now = datetime.now(timezone.utc)
    delta = kickoff - now
    if delta > timedelta(minutes=75) or delta < timedelta(minutes=-15):
        return
    checked_key = "lineup_dry_run_checked_at" if dry_run else "lineup_checked_at"
    if not interval_due(record.get(checked_key), now, LINEUP_RECHECK_MINUTES):
        return
    record[checked_key] = utc_iso(now)

    availability = client.event_resource(event_id, "availability")
    if not isinstance(availability, dict):
        state.save()
        return
    lineup_status = str(availability.get("lineup_status") or "").strip().lower()
    available = availability.get("available") if isinstance(availability.get("available"), dict) else {}
    if lineup_status != "confirmed" and available.get("lineups") is not True:
        state.save()
        return

    lineups = client.event_resource(event_id, "lineups")
    home, away, competition, home_fa, away_fa, comp_fa = _unpack_names(record)
    sheets = lineups.get("lineups", {}) if isinstance(lineups, dict) else {}
    home_sheet = sheets.get("home", {}) if isinstance(sheets, dict) else {}
    away_sheet = sheets.get("away", {}) if isinstance(sheets, dict) else {}
    home_players = first(home_sheet, "players", "starting_xi", default=[]) if isinstance(home_sheet, dict) else []
    away_players = first(away_sheet, "players", "starting_xi", default=[]) if isinstance(away_sheet, dict) else []
    # Both teams must have at least eleven identifiable starters. Bench
    # completeness is mandatory until 30 minutes before kickoff; inside that
    # window, starters remain mandatory but a missing bench is tolerated.
    allow_incomplete_bench = delta <= timedelta(minutes=30)
    confirmed = (
        str(lineups.get("lineup_status", lineup_status)).lower() == "confirmed"
        and lineup_is_publishable(lineups, allow_incomplete_bench)
    )
    if not confirmed:
        state.save()
        return

    detail = record.get("event", {})
    home_obj = detail.get("home_team") if isinstance(detail.get("home_team"), dict) else {}
    away_obj = detail.get("away_team") if isinstance(detail.get("away_team"), dict) else {}
    # BSD stores current coach metadata at event-level keys, not inside
    # home_team / away_team. Merge both shapes so the renderer always receives it.
    home_coach = first(detail, "home_coach", "home_manager", default={})
    away_coach = first(detail, "away_coach", "away_manager", default={})
    home_lineup_meta = {**home_obj, "coach": home_coach}
    away_lineup_meta = {**away_obj, "coach": away_coach}
    lineup = lineup_text(lineups, home, away, home_lineup_meta, away_lineup_meta)
    kickoff_value = str(first(detail, "event_date", "date", "kickoff", default=""))
    caption = f"🏟 ترکیب رسمی مسابقه\n{home_fa} vs {away_fa}\n🏆 {comp_fa}"
    home_logo, away_logo, league_logo = event_images(client, detail)
    send_once(
        state, event_id, "lineups", "photo",
        match_card(home, away, competition, kickoff_value, "VS", lineup, home_logo, away_logo, league_logo),
        caption, dry_run,
    )


def _send_kickoff(state: RuntimeState, event_id: str, dry_run: bool) -> None:
    record = state.get(event_id)
    if not record or record.get("sent", {}).get("kickoff"):
        return
    home, away, _, home_fa, away_fa, _ = _unpack_names(record)
    send_once(
        state, event_id, "kickoff", "text",
        f"🟢 سوت آغاز بازی!\n🏟 {home_fa} vs {away_fa}",
        dry_run=dry_run,
    )


def process_live_snapshot(
    client: BSDClient,
    state: RuntimeState,
    event_id: str,
    live_event: dict[str, Any],
    dry_run: bool,
) -> None:
    record = state.get(event_id)
    if not record:
        return
    event = record.get("event", {})
    # Keep only dynamic fields from the aggregate feed; static match metadata
    # already stored by discovery is retained.
    for key in (
        "status", "period", "home_score", "away_score", "home_score_ht",
        "away_score_ht", "extra_time_score", "penalty_shootout",
    ):
        if key in live_event:
            event[key] = live_event[key]
    event["status"] = live_event.get("status") or "inprogress"
    record["event"] = event
    record["api_status"] = status_text(event.get("status"))
    record["status"] = "live"
    _send_kickoff(state, event_id, dry_run)
    process_commentary(client, state, event_id, dry_run)


def _handle_replacement(
    client: BSDClient,
    state: RuntimeState,
    event_id: str,
    detail: dict[str, Any],
) -> None:
    record = state.get(event_id)
    replacement_id = first(detail, "replaced_by")
    if not record or replacement_id is None or str(replacement_id) == str(event_id):
        return
    record["replacement_event_id"] = str(replacement_id)
    if str(replacement_id) in state.matches:
        return
    try:
        replacement = client.event(replacement_id)
    except BSDAPIError as exc:
        print(f"Replacement lookup for {event_id} -> {replacement_id} failed: {exc}")
        return
    config, catalog = load_selection()
    mapping = load_bsd_mapping()
    _, stages = competition_mapping_for_event(replacement, mapping)
    reason = fixture_selection_reason(replacement, config, catalog, mapping, stages)
    # A provider-linked replacement inherits the original selection decision
    # when the source's stage metadata is incomplete for the replacement row.
    reason = reason or record.get("selection_reason") or "replaced_fixture"
    state.upsert_match(replacement, reason, record.get("source", "auto"))
    record["replacement_event_id"] = str(replacement_id)
    record["replacement_added_at"] = utc_iso(datetime.now(timezone.utc))
    print(f"Replacement fixture added: {event_id} -> {replacement_id}")


def process_event_detail(
    client: BSDClient,
    state: RuntimeState,
    event_id: str,
    detail: dict[str, Any],
    dry_run: bool,
) -> None:
    record = state.get(event_id)
    if not record:
        return
    current = record.get("event", {})
    compact_detail = {name: value for name, value in detail.items() if name != "head_to_head"}
    if isinstance(current, dict):
        merged = {**current, **compact_detail}
    else:
        merged = compact_detail
    record["event"] = merged
    status = status_text(detail.get("status"))
    record["api_status"] = status

    if status in DISRUPTED_STATUSES:
        record["status"] = status
        record["disrupted_at"] = record.get("disrupted_at") or utc_iso(datetime.now(timezone.utc))
        record["replacement_lookup_at"] = utc_iso(datetime.now(timezone.utc))
        _handle_replacement(client, state, event_id, detail)
        state.save()
        return

    if is_live({"status": status}):
        process_live_snapshot(client, state, event_id, detail, dry_run)
        return

    if is_finished({"status": status}):
        record["finished_at"] = record.get("finished_at") or utc_iso(datetime.now(timezone.utc))
        record["status"] = "finished_pending_stats"
        process_commentary(client, state, event_id, dry_run)
        _send_kickoff(state, event_id, dry_run)
        if not record.get("sent", {}).get("full_time"):
            if has_final_score(detail, current):
                home, away, competition, home_fa, away_fa, comp_fa = _unpack_names(record, detail)
                home_logo, away_logo, league_logo = event_images(client, detail)
                final_score = final_score_text(detail, current)
                caption = f"🏁 نتیجهٔ نهایی مسابقه\n🏟 {home_fa} {final_score} {away_fa}\n🏆 {comp_fa}"
                send_once(
                    state, event_id, "full_time", "photo",
                    result_card(home, away, competition, final_score, home_logo, away_logo, league_logo),
                    caption, dry_run,
                )
                record.pop("full_time_score_pending", None)
            else:
                record["full_time_score_pending"] = True
                record["full_time_score_checked_at"] = utc_iso(datetime.now(timezone.utc))
                print(f"Final score is not available yet for match {event_id}; will retry in five minutes.")
        maybe_send_final_stats(client, state, event_id, dry_run)
        state.save()


def maybe_send_final_stats(client: BSDClient, state: RuntimeState, event_id: str, dry_run: bool) -> None:
    record = state.get(event_id)
    if not record or record.get("final_stats_closed"):
        return
    finished_at = parse_date(record.get("finished_at"))
    if finished_at is None:
        return
    now = datetime.now(timezone.utc)
    age = now - finished_at
    if age < timedelta(minutes=STATS_SETTLE_MINUTES):
        return
    if age > timedelta(hours=STATS_MAX_RETRY_HOURS):
        missing = [
            key for key in ("team_stats", "top_players")
            if not record.get("sent", {}).get(key)
        ]
        record["final_stats_closed"] = True
        record["final_stats_closed_reason"] = "provider_stats_not_ready_within_48h"
        record["final_stats_missing"] = missing
        record["status"] = "finished"
        state.save()
        print(
            f"Final-stat retry window expired for match {event_id} after "
            f"{STATS_MAX_RETRY_HOURS} hours; still missing: {', '.join(missing) or 'none'}."
        )
        return

    recheck_minutes = stats_recheck_interval_minutes(age)
    print(
        f"Final-stat check for match {event_id}: age={int(age.total_seconds() // 60)}m, "
        f"retry_interval={recheck_minutes}m."
    )
    # Team statistics and top-player ratings have independent retry clocks.
    # A successful team-stats post must never suppress retries for player ratings.
    checked_suffix = "_dry_run_checked_at" if dry_run else "_checked_at"
    home, away, _, home_fa, away_fa, _ = _unpack_names(record)
    detail = record.get("event", {})
    home_obj = detail.get("home_team") if isinstance(detail.get("home_team"), dict) else {}
    away_obj = detail.get("away_team") if isinstance(detail.get("away_team"), dict) else {}

    team_checked_key = "team_stats" + checked_suffix
    if (
        not record.get("sent", {}).get("team_stats")
        and interval_due(record.get(team_checked_key), now, recheck_minutes)
    ):
        record[team_checked_key] = utc_iso(now)
        state.save()
        try:
            stats = client.event_resource(event_id, "stats")
        except BSDQuotaExhausted:
            raise
        except BSDAPIError as exc:
            stats = {}
            print(f"Team statistics request failed for match {event_id}: {exc}; will retry.")
        team_text = team_stats_text(stats, home, away)
        if _team_stats_complete(stats) and team_text and not team_text.lower().startswith("no displayable"):
            logos = event_images(client, detail)
            send_once(
                state, event_id, "team_stats", "photo",
                stats_card(home, away, team_text, logos[0], logos[1]),
                f"📊 آمار مسابقه\n🏟 {home_fa} vs {away_fa}", dry_run,
            )
        else:
            print(f"Team statistics are incomplete for match {event_id}; will retry.")

    player_checked_key = "top_players" + checked_suffix
    if (
        not record.get("sent", {}).get("top_players")
        and interval_due(record.get(player_checked_key), now, recheck_minutes)
    ):
        record[player_checked_key] = utc_iso(now)
        state.save()
        try:
            player_stats = client.event_resource(event_id, "player-stats")
        except BSDQuotaExhausted:
            raise
        except BSDAPIError as exc:
            player_stats = {}
            print(f"Player statistics request failed for match {event_id}: {exc}; will retry.")
        # Match the proven Real Madrid-Arsenal replay path: player-stats rows
        # can expose only player_id/team_id, so resolve both through lineups.
        lineups: Any = {}
        try:
            lineups = client.event_resource(event_id, "lineups")
        except BSDAPIError as exc:
            print(f"Lineup lookup for player ratings failed on match {event_id}: {exc}")
        lineup_home_id, lineup_away_id, player_names = lineup_player_index(lineups)
        sheets = lineups.get("lineups", {}) if isinstance(lineups, dict) else {}
        home_sheet = sheets.get("home", {}) if isinstance(sheets, dict) else {}
        away_sheet = sheets.get("away", {}) if isinstance(sheets, dict) else {}
        home_id = first(home_sheet, "team_id", default=first(
            detail, "home_team_id", default=first(home_obj, "id", "team_id")
        )) if isinstance(home_sheet, dict) else first(
            detail, "home_team_id", default=first(home_obj, "id", "team_id")
        )
        away_id = first(away_sheet, "team_id", default=first(
            detail, "away_team_id", default=first(away_obj, "id", "team_id")
        )) if isinstance(away_sheet, dict) else first(
            detail, "away_team_id", default=first(away_obj, "id", "team_id")
        )
        home_id = home_id if home_id is not None else lineup_home_id
        away_id = away_id if away_id is not None else lineup_away_id
        print(
            f"Player rating identity map for match {event_id}: "
            f"home_team_id={home_id}, away_team_id={away_id}, named_players={len(player_names)}"
        )
        if isinstance(player_stats, dict):
            shape = {
                "keys": sorted(str(key) for key in player_stats.keys()),
                "home": (
                    {"type": "list", "count": len(player_stats["home"]),
                     "row_keys": sorted(player_stats["home"][0].keys()) if player_stats["home"] and isinstance(player_stats["home"][0], dict) else []}
                    if isinstance(player_stats.get("home"), list)
                    else {"type": "dict", "keys": sorted(str(key) for key in player_stats["home"].keys())}
                    if isinstance(player_stats.get("home"), dict)
                    else {"type": type(player_stats.get("home")).__name__}
                ),
                "away": (
                    {"type": "list", "count": len(player_stats["away"]),
                     "row_keys": sorted(player_stats["away"][0].keys()) if player_stats["away"] and isinstance(player_stats["away"][0], dict) else []}
                    if isinstance(player_stats.get("away"), list)
                    else {"type": "dict", "keys": sorted(str(key) for key in player_stats["away"].keys())}
                    if isinstance(player_stats.get("away"), dict)
                    else {"type": type(player_stats.get("away")).__name__}
                ),
            }
            print(f"Player-stats payload structure for match {event_id}: {json.dumps(shape, ensure_ascii=False)}")
        else:
            print(f"Player-stats payload for match {event_id} has type {type(player_stats).__name__}")
        home_top, away_top, diagnostics = top_rated_players(
            player_stats, home, away, home_id, away_id, player_names,
        )
        print(
            f"Player rating extraction for match {event_id}: "
            f"{json.dumps(diagnostics, ensure_ascii=False, sort_keys=True)}"
        )
        if _player_stats_complete(home_top, away_top):
            logos = event_images(client, detail)
            player_photos: dict[str, bytes] = {}
            for player in home_top + away_top:
                player_id = player.get("player_id")
                if player_id is None:
                    continue
                portrait = client.image("player", player_id)
                if portrait:
                    player_photos[player["name"]] = portrait
            print(
                f"Player portraits for match {event_id}: "
                f"{len(player_photos)}/{len(home_top) + len(away_top)} downloaded"
            )
            send_once(
                state, event_id, "top_players", "photo",
                top_players_card(home, away, home_top, away_top, logos[0], logos[1], player_photos),
                f"⭐️ برترین بازیکنان مسابقه\n🏟 {home_fa} و {away_fa}", dry_run,
            )
        else:
            print(
                f"Player ratings are incomplete for match {event_id}: "
                f"home={diagnostics.get('rated_home', 0)}, "
                f"away={diagnostics.get('rated_away', 0)}; will retry."
            )

    if all(record.get("sent", {}).get(k) for k in ("team_stats", "top_players")) and not dry_run:
        record["final_stats_closed"] = True
        record["status"] = "finished"
    state.save()


def apply_fixture_changes(client: BSDClient, state: RuntimeState) -> int:
    """Apply the provider's disruption/kickoff change feed without rescanning all fixtures."""
    now = datetime.now(timezone.utc)
    changes_state = state.data.setdefault("fixture_changes", {"since": None, "last_poll_at": None, "seen": []})
    if not state.matches or not interval_due(changes_state.get("last_poll_at"), now, FIXTURE_CHANGES_INTERVAL_MINUTES):
        return 0

    since = changes_state.get("since") or utc_iso(now - timedelta(hours=24))
    payload = client.get("/fixtures/changes/", {"since": since, "limit": 500})
    rows = BSDClient.rows(payload, keys=("changes", "results", "data"))
    seen = set(str(x) for x in changes_state.get("seen", []))
    applied = 0

    for change in rows:
        event_id = first(change, "event_id", "id")
        if event_id is None:
            continue
        event_id = str(event_id)
        record = state.get(event_id)
        if not record:
            continue
        signature = f"{event_id}|{change.get('change')}|{change.get('changed_at')}|{change.get('new_value')}"
        if signature in seen:
            continue
        seen.add(signature)
        kind = str(change.get("change") or "").lower()
        new_value = change.get("new_value")
        event = record.setdefault("event", {})

        if kind == "kickoff" and new_value:
            event["event_date"] = new_value
            record["kickoff_changed_at"] = change.get("changed_at")
            applied += 1
        elif kind == "status" and new_value:
            status = status_text(new_value)
            event["status"] = status
            record["api_status"] = status
            if status in DISRUPTED_STATUSES:
                record["status"] = status
                record["disrupted_at"] = change.get("changed_at") or utc_iso(now)
                try:
                    detail = client.event(event_id)
                    compact_detail = {name: value for name, value in detail.items() if name != "head_to_head"}
                    record["event"] = {**event, **compact_detail}
                    _handle_replacement(client, state, event_id, detail)
                except BSDAPIError as exc:
                    print(f"Could not inspect changed fixture {event_id}: {exc}")
            elif is_live({"status": status}):
                record["status"] = "live"
            elif status in {"upcoming", "notstarted"}:
                record["status"] = "scheduled"
            applied += 1

    changes_state["seen"] = list(seen)[-2000:]
    until = payload.get("until") if isinstance(payload, dict) else None
    truncated = bool(payload.get("truncated")) if isinstance(payload, dict) else False
    if truncated:
        last_changed = first(rows[-1], "changed_at") if rows else since
        changes_state["since"] = last_changed or since
    else:
        changes_state["since"] = until or utc_iso(now)
    changes_state["last_poll_at"] = utc_iso(now)
    state.save()
    print(f"Fixture change feed: {len(rows)} row(s), {applied} applied, truncated={truncated}.")
    return applied


def _live_events_by_id(payload: Any) -> dict[str, dict[str, Any]]:
    rows = BSDClient.rows(payload, keys=("events", "results", "fixtures", "matches", "data"))
    result: dict[str, dict[str, Any]] = {}
    for row in rows:
        event_id = first(row, "id", "event_id")
        if event_id is not None:
            result[str(event_id)] = row
    return result


def _write_report(state: RuntimeState, client: BSDClient, dry_run: bool) -> None:
    report = {
        "generated_at": utc_iso(datetime.now(timezone.utc)),
        "dry_run": dry_run,
        "last_scan": state.data.get("last_scan"),
        "eligible_queue_size": len(state.matches),
        "api": client.quota_report(),
        "live_discovery": state.data.get("live_discovery", {
            "received": 0, "selected": [], "already_queued": [], "rejected": []
        }),
        "matches": [
            {
                "event_id": key,
                "home": side_name(row.get("event", {}), "home"),
                "away": side_name(row.get("event", {}), "away"),
                "kickoff": first(row.get("event", {}), "event_date", "date", "kickoff"),
                "selection_reason": row.get("selection_reason"),
                "source": row.get("source"),
                "status": row.get("status"),
                "api_status": row.get("api_status") or first(row.get("event", {}), "status"),
                "notifications_sent": sorted((row.get("sent") or {}).keys()),
                "last_error": row.get("last_error"),
            }
            for key, row in sorted(state.matches.items())
        ],
    }
    report_path = ROOT / "reports" / "live-bot-run.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    summary_path = os.getenv("GITHUB_STEP_SUMMARY")
    if summary_path:
        lines = [
            "# Hooshball live bot",
            "",
            f"- Dry run: **{dry_run}**",
            f"- Queue size: **{len(state.matches)}**",
            f"- API requests this run: **{client.request_count}**",
            f"- Image download attempts: **{client.image_request_count}**",
            f"- Successful API requests: **{client.success_count}**",
            f"- Failed API requests: **{client.failed_count}**",
            "",
            "| Match | Status | Sent notifications | Last error |",
            "|---|---|---|---|",
        ]
        for key, row in sorted(state.matches.items()):
            sent = ", ".join(sorted((row.get("sent") or {}).keys())) or "—"
            error = str(row.get("last_error") or "—").replace("|", "/")
            lines.append(
                f"| {side_name(row.get('event', {}), 'home')} vs {side_name(row.get('event', {}), 'away')} "
                f"({key}) | {row.get('status')} | {sent} | {error} |"
            )
        Path(summary_path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def discover_live_matches(state: RuntimeState, live_by_id: dict[str, dict[str, Any]]) -> int:
    """Select unseen live matches and retain an auditable decision for every feed row."""
    config, catalog = load_selection()
    mapping = load_bsd_mapping()
    added = 0
    audit = {
        "received": len(live_by_id),
        "selected": [],
        "already_queued": [],
        "rejected": [],
    }
    for event_id, event in live_by_id.items():
        home, home_id, _ = event_team_parts(event, "home")
        away, away_id, _ = event_team_parts(event, "away")
        source_comp, _ = competition_mapping_for_event(event, mapping)
        base = {
            "event_id": str(event_id),
            "home": home,
            "away": away,
            "home_team_id": home_id or None,
            "away_team_id": away_id or None,
            "bsd_competition_id": _event_competition_id(event) or None,
            "mapped_source_competition_id": source_comp,
            "status": status_text(event.get("status")),
        }
        if state.get(event_id):
            audit["already_queued"].append(base)
            continue
        if is_disrupted(event) or is_finished(event):
            audit["rejected"].append({**base, "reason": "disrupted_or_finished"})
            continue
        _, stages = competition_mapping_for_event(event, mapping)
        reason = fixture_selection_reason(event, config, catalog, mapping, stages)
        if not reason:
            audit["rejected"].append({**base, "reason": "not_selected_by_team_or_competition"})
            continue
        state.upsert_match(event, reason, "auto")
        audit["selected"].append({**base, "selection_reason": reason})
        added += 1
    state.data["live_discovery"] = audit
    state.save()
    print(
        f"Live discovery audit: {audit['received']} received, {added} added, "
        f"{len(audit['already_queued'])} already queued, {len(audit['rejected'])} rejected."
    )
    return added


def _event_competition_id(event: dict[str, Any]) -> str:
    league = event.get("league") or event.get("competition") or event.get("tournament")
    if isinstance(league, dict):
        value = league.get("id") or league.get("league_id")
    else:
        value = first(event, "league_id", "competition_id")
    return str(value) if value is not None else ""


def _match_items_snapshot(state: RuntimeState) -> list[tuple[str, dict[str, Any]]]:
    """Return a stable match list so replacement discovery may safely add matches."""
    return list(state.matches.items())


def main() -> int:
    dry_run = os.getenv("DRY_RUN", "false").strip().lower() in {"1", "true", "yes"}
    state = RuntimeState()
    quota_state = state.data.setdefault("api_quota", {})
    client = BSDClient(quota_state=quota_state)

    if not dry_run and (not os.getenv("TELEGRAM_BOT_TOKEN") or not os.getenv("TELEGRAM_CHAT_ID")):
        raise RuntimeError("Telegram secrets are required unless DRY_RUN=true")

    try:
        discover(client, state, dry_run)
        apply_fixture_changes(client, state)

        # One live-feed request per workflow run closes the gap where a match
        # starts after the hourly fixture scan or was never in the saved queue.
        live_by_id = _live_events_by_id(client.get("/events/live/"))
        discover_live_matches(state, live_by_id)

        now = datetime.now(timezone.utc)
        candidates: list[str] = []
        needs_live_snapshot = bool(live_by_id)
        for key, record in _match_items_snapshot(state):
            event = record.get("event", {})
            api_status = record.get("api_status") or first(event, "status", default="")
            if is_disrupted({"status": api_status}):
                record["status"] = status_text(api_status)
                record["disrupted_at"] = record.get("disrupted_at") or utc_iso(now)
                if status_text(api_status) == "postponed":
                    disrupted_at = parse_date(record.get("disrupted_at")) or now
                    postponed_age = now - disrupted_at
                    retry_minutes = (
                        POSTPONED_RECHECK_MINUTES
                        if postponed_age < timedelta(hours=24)
                        else POSTPONED_RECHECK_AFTER_DAY_MINUTES
                    )
                    if interval_due(record.get("replacement_lookup_at"), now, retry_minutes):
                        record["replacement_lookup_at"] = utc_iso(now)
                        replacement_id = first(event, "replaced_by")
                        if replacement_id is None:
                            # BSD may attach the replacement after the original
                            # postponed row was first observed. Refresh only these
                            # disrupted records on a bounded backoff.
                            try:
                                refreshed = client.event(key)
                                record["event"] = {**event, **refreshed}
                                record["api_status"] = status_text(refreshed.get("status") or api_status)
                                event = record["event"]
                                replacement_id = first(event, "replaced_by")
                            except BSDAPIError as exc:
                                print(f"Postponed event refresh for {key} failed: {exc}")
                        if replacement_id is not None and str(replacement_id) not in state.matches:
                            _handle_replacement(client, state, key, event)
                        state.save()
                continue
            if is_finished({"status": api_status}) or record.get("status") in {"finished_pending_stats", "finished"}:
                all_final_sent = all(record.get("sent", {}).get(k) for k in ("full_time", "team_stats", "top_players"))
                if (record.get("final_stats_closed") and record.get("sent", {}).get("full_time")) or all_final_sent:
                    continue
                candidates.append(key)
                continue
            kickoff = event_datetime(event)
            if record.get("status") == "live" or (
                kickoff is not None and kickoff <= now + timedelta(minutes=75)
            ):
                candidates.append(key)
                needs_live_snapshot = True

        print(f"Live aggregate: {len(live_by_id)} live event(s) returned.")

        for event_id in candidates:
            record = state.get(event_id)
            if not record:
                continue
            try:
                now = datetime.now(timezone.utc)

                # Revalidate persisted selected-club fixtures on every poll.
                # Old queue entries may have been accepted by name before
                # stable BSD team-ID matching was enforced.
                if record.get("selection_reason") == "selected_club":
                    config, catalog = load_selection()
                    mapping = load_bsd_mapping()
                    current_reason = fixture_selection_reason(
                        record.get("event", {}), config, catalog, mapping
                    )
                    if current_reason != "selected_club":
                        record["status"] = "rejected"
                        record["selection_rejected_reason"] = "selected_club_team_id_mismatch"
                        state.save()
                        print(f"Rejected stale fixture {event_id}: selected club name did not match its BSD team ID.")
                        continue

                api_status = record.get("api_status") or first(record.get("event", {}), "status", default="")
                if is_disrupted({"status": api_status}):
                    continue
                if is_finished({"status": api_status}) or record.get("status") in {"finished_pending_stats", "finished"}:
                    if not record.get("sent", {}).get("full_time"):
                        detail = record.get("event", {})
                        if record.get("full_time_score_pending"):
                            if not interval_due(
                                record.get("full_time_score_checked_at"), now, STATUS_RECHECK_MINUTES
                            ):
                                maybe_send_final_stats(client, state, event_id, dry_run)
                                record.pop("last_error", None)
                                state.save()
                                continue
                            record["full_time_score_checked_at"] = utc_iso(now)
                            state.save()
                            detail = client.event(event_id)
                        process_event_detail(client, state, event_id, detail, dry_run)
                    else:
                        maybe_send_final_stats(client, state, event_id, dry_run)
                    record.pop("last_error", None)
                    state.save()
                    continue

                kickoff = event_datetime(record.get("event", {}))
                if kickoff is not None and kickoff <= now + timedelta(minutes=75):
                    maybe_send_lineups(client, state, event_id, dry_run)

                live_event = live_by_id.get(str(event_id))
                if live_event:
                    process_live_snapshot(client, state, event_id, live_event, dry_run)
                    record.pop("last_error", None)
                    state.save()
                    continue

                # If the fixture should have started, or was previously live but
                # disappeared from the aggregate endpoint, verify its real state.
                if kickoff is not None and kickoff <= now + timedelta(minutes=2):
                    status_check_key = "status_dry_run_checked_at" if dry_run else "status_checked_at"
                    if interval_due(record.get(status_check_key), now, STATUS_RECHECK_MINUTES):
                        record[status_check_key] = utc_iso(now)
                        detail = client.event(event_id)
                        process_event_detail(client, state, event_id, detail, dry_run)
                record.pop("last_error", None)
                state.save()
            except BSDQuotaExhausted:
                raise
            except Exception as exc:
                safe_error = f"{type(exc).__name__}: {exc}"
                record["last_error"] = safe_error
                print(f"Match {event_id} processing failed: {safe_error}")
                state.save()

    except BSDQuotaExhausted as exc:
        print(f"API quota exhausted; safely stopping this run. Retry after approximately {exc.retry_after}s.")
    except BSDAPIError as exc:
        state.save()
        raise RuntimeError(f"BSD API request failed: {exc}") from exc

    state.save()
    _write_report(state, client, dry_run)
    print(
        f"Finished. Matches in queue: {len(state.matches)}. "
        f"API requests this run: {client.request_count}. dry_run={dry_run}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
