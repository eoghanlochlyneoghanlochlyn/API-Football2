#!/usr/bin/env python3
"""Production discovery + live match notifier for the BSD Football API."""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(TESTS))

from bsd_client import BSDClient
from match_selection import fixture_selection_reason, load_selection, load_bsd_mapping
from state_manager import RuntimeState, load_manual_matches
from telegram_sender import send_text, send_photo
from goal_adjudication import adjudicate_goals
from replay_arsenal_real_madrid import (
    first, person_name, side_name, fmt_minute_caption, _timeline_second,
    lineup_text, goals_text, red_cards_text, score_text, team_stats_text,
    top_rated_players,
)
from telegram_design import match_card, goal_card, result_card, stats_card, top_players_card
from name_translations import translate_team, translate_competition, translate_country

IRAN_TZ = "Asia/Tehran"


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


def discovery_due(last_scan: dict[str, Any] | None, now: datetime, interval_minutes: float = 60) -> bool:
    """Return whether the persisted fixture discovery cache has expired."""
    scanned_at = parse_date((last_scan or {}).get("at"))
    if scanned_at is None:
        return True
    return now.astimezone(timezone.utc) - scanned_at >= timedelta(minutes=interval_minutes)


def event_key(row: dict[str, Any], index: int, kind: str) -> str:
    stable = first(row, "id", "event_id", "incident_id")
    if stable is not None:
        return f"{kind}:{stable}"
    player = first(row, "player_id", "player_name", default=person_name(row.get("player")))
    return f"{kind}:{player}:{first(row, 'minute', 'min', default='?')}:{index}"


def status_text(value: Any) -> str:
    if isinstance(value, dict):
        value = first(value, "name", "status", "short_name", default="")
    return str(value or "").strip().lower().replace("_", " ").replace("-", " ")


def is_live(event: dict[str, Any]) -> bool:
    status = status_text(event.get("status"))
    return status in {"1h", "2h", "ht", "et", "pen", "playing"} or any(
        x in status for x in ("live", "in progress", "in play", "playing",
                              "1st half", "2nd half", "first half", "second half",
                              "half time", "extra time", "penalt")
    )


def is_finished(event: dict[str, Any]) -> bool:
    status = status_text(event.get("status"))
    return status in {"ft", "aet", "ap", "finished"} or any(
        x in status for x in ("finished", "full time", "after penalties", "after extra time", "ended", "completed")
    )


def competition_mapping_for_event(event: dict[str, Any], config: dict, mapping: dict) -> tuple[str | None, Any]:
    league = event.get("league") or event.get("competition") or event.get("tournament") or {}
    bsd_id = str((league.get("id") or league.get("league_id")) if isinstance(league, dict)
                 else first(event, "league_id", "competition_id", default=""))
    for source_id, row in mapping.get("competitions", {}).items():
        if row.get("status") == "MATCHED" and str(row.get("bsd_id")) == bsd_id:
            return source_id, row.get("stages") or []
    return None, []


def discover(client: BSDClient, state: RuntimeState, dry_run: bool) -> int:
    config, catalog = load_selection()
    mapping = load_bsd_mapping()
    now = datetime.now(timezone.utc)
    if not discovery_due(state.data.get("last_scan"), now, 60):
        manual_added = 0
        for manual in load_manual_matches():
            match_id = first(manual, "event_id", "id", "match_id")
            if match_id is None:
                continue
            if str(match_id) not in state.matches:
                state.upsert_match(manual, "manual_override", "manual")
                manual_added += 1
        print(
            "Discovery skipped: persisted fixture list is still fresh "
            f"(last scan: {state.data.get('last_scan', {}).get('at')}); "
            f"{len(state.matches)} saved match(es) retained."
        )
        return 0
    window_hours = float(config.get("window_hours", 24))
    date_from = now.date().isoformat()
    date_to = (now + timedelta(hours=window_hours)).date().isoformat()
    fixtures = client.all_pages(
        "/events/",
        {"date_from": date_from, "date_to": date_to, "status": "upcoming"},
        page_size=200,
    )
    selected = 0
    for fixture in fixtures:
        # BSD date filters are calendar-day based; enforce the exact rolling
        # 24-hour boundary locally so tomorrow-night fixtures are not included.
        if not in_discovery_window(fixture, now, window_hours):
            continue
        source_comp, stages = competition_mapping_for_event(fixture, config, mapping)
        # A selected mapped club overrides competition/stage; all other fixtures
        # must satisfy the exact configured competition mode and verified stage.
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
        if match_id is None:
            continue
        if str(match_id) not in state.matches:
            state.upsert_match(manual, "manual_override", "manual")
    # Retain finished automatic matches for six hours after kickoff for audit,
    # then prune them. Manual entries are never pruned by this rule.
    prune_hours = float(config.get("prune_auto_after_hours", 6))
    for key, record in list(state.matches.items()):
        if record.get("source") == "manual" or record.get("status") != "finished":
            continue
        kickoff = event_datetime(record.get("event", {}))
        if kickoff and now > kickoff + timedelta(hours=prune_hours):
            del state.matches[key]

    state.data["last_scan"] = {
        "at": utc_iso(now), "window_from": date_from, "window_to": date_to,
        "fixtures_seen": len(fixtures), "eligible_added_or_refreshed": selected,
    }
    state.save()
    print(f"Discovery: {len(fixtures)} fixtures scanned; {selected} eligible; manual matches retained.")
    return selected


def event_images(client: BSDClient, detail: dict) -> tuple[bytes | None, bytes | None, bytes | None]:
    home = detail.get("home_team") if isinstance(detail.get("home_team"), dict) else {}
    away = detail.get("away_team") if isinstance(detail.get("away_team"), dict) else {}
    league = first(detail, "league", "competition", "tournament", default={})
    league_id = league.get("id") if isinstance(league, dict) else None
    return (
        client.image("team", first(detail, "home_team_id", default=first(home, "id", "team_id"))),
        client.image("team", first(detail, "away_team_id", default=first(away, "id", "team_id"))),
        client.image("league", league_id),
    )


def send_once(state: RuntimeState, event_id: str, key: str, kind: str, content: Any, caption: str = "") -> bool:
    record = state.get(event_id)
    if not record:
        return False
    if key in record.setdefault("sent", {}):
        return False
    if kind == "photo":
        send_photo(content, caption)
    else:
        send_text(str(content))
    # Persist only after the Telegram API has acknowledged the send.
    state.mark_sent(event_id, key)
    state.save()
    print(f"Sent {key} for match {event_id}")
    return True


def process_match(client: BSDClient, state: RuntimeState, event_id: str, dry_run: bool) -> None:
    record = state.get(event_id)
    if not record:
        return
    detail = client.event(event_id)
    incidents = client.event_resource(event_id, "incidents")
    kickoff_dt = event_datetime(detail) or event_datetime(record.get("event", {}))
    need_lineups = not record.get("sent", {}).get("lineups") and kickoff_dt is not None and kickoff_dt > datetime.now(timezone.utc)
    lineups = client.event_resource(event_id, "lineups") if need_lineups else {}
    home = side_name(detail, "home") or side_name(record.get("event", {}), "home") or "Home"
    away = side_name(detail, "away") or side_name(record.get("event", {}), "away") or "Away"
    home_obj = detail.get("home_team") if isinstance(detail.get("home_team"), dict) else {}
    away_obj = detail.get("away_team") if isinstance(detail.get("away_team"), dict) else {}
    competition_obj = first(detail, "league", "competition", "tournament", default={})
    competition = person_name(competition_obj) or str(competition_obj or "Football")
    comp_id = first(competition_obj, "id", "league_id") if isinstance(competition_obj, dict) else None
    home_fa = translate_team(home, first(home_obj, "id", "team_id"))
    away_fa = translate_team(away, first(away_obj, "id", "team_id"))
    comp_fa = translate_competition(competition_obj, comp_id)
    kickoff = str(first(detail, "event_date", "date", "kickoff", default=""))
    home_logo, away_logo, league_logo = event_images(client, detail)
    status = detail.get("status") or record.get("event", {}).get("status")
    live = is_live({"status": status})
    finished = is_finished({"status": status})

    sheets = lineups.get("lineups", {}) if isinstance(lineups, dict) else {}
    home_sheet = sheets.get("home", {}) if isinstance(sheets, dict) else {}
    away_sheet = sheets.get("away", {}) if isinstance(sheets, dict) else {}
    home_players = first(home_sheet, "players", "starting_xi", default=[]) if isinstance(home_sheet, dict) else []
    away_players = first(away_sheet, "players", "starting_xi", default=[]) if isinstance(away_sheet, dict) else []
    confirmed = (str(lineups.get("lineup_status", "")).lower() == "confirmed"
                 and isinstance(home_players, list) and len(home_players) == 11
                 and isinstance(away_players, list) and len(away_players) == 11)
    if confirmed and not record.get("sent", {}).get("lineups"):
        lineup = lineup_text(lineups, home, away, home_obj, away_obj)
        caption = f"🏟 ترکیب رسمی مسابقه\n{home_fa} vs {away_fa}\n🏆 {comp_fa}"
        if not dry_run:
            send_once(state, event_id, "lineups", "photo",
                      match_card(home, away, competition, kickoff, "VS", lineup, home_logo, away_logo, league_logo), caption)

    if (live or finished) and not record.get("sent", {}).get("kickoff"):
        if not dry_run:
            send_once(state, event_id, "kickoff", "text",
                      f"🟢 سوت آغاز بازی!\n🏟 {home_fa} vs {away_fa}")

    _, all_goals = goals_text(incidents, home, away)
    _, overturned = adjudicate_goals(all_goals, incidents)
    red_messages, red_cards = red_cards_text(incidents, home_fa, away_fa)
    red_message_by_id = {id(row): message for row, message in zip(red_cards, red_messages)}
    timeline: list[tuple[float, int, str, int, Any]] = []
    for index, row in enumerate(all_goals):
        timeline.append((_timeline_second(row), 0, "goal", index, row))
    for index, pair in enumerate(overturned):
        goal, decision = pair
        timeline.append((_timeline_second(decision), 1, "var", index, pair))
    for index, row in enumerate(red_cards):
        timeline.append((_timeline_second(row), 2, "red-card", index, row))
    timeline.sort(key=lambda item: (item[0], item[1]))

    running_home = 0
    running_away = 0
    for _, _, kind, index, payload in timeline:
        if kind == "goal":
            goal = payload
            key = event_key(goal, index, "goal")
            is_home = goal.get("is_home")
            team_value = str(first(goal, "team", "side", default="")).strip().lower()
            if is_home is True or team_value in {"home", home.lower()}:
                side = "home"
            elif is_home is False or team_value in {"away", away.lower()}:
                side = "away"
            else:
                side = "unknown"
            score_data = goal.get("score") if isinstance(goal.get("score"), dict) else {}
            raw_home = first(score_data, "home", "home_score", default=first(goal, "home_score"))
            raw_away = first(score_data, "away", "away_score", default=first(goal, "away_score"))
            try:
                if raw_home is not None and raw_away is not None:
                    running_home, running_away = int(float(raw_home)), int(float(raw_away))
                elif side == "home":
                    running_home += 1
                elif side == "away":
                    running_away += 1
            except (TypeError, ValueError):
                pass
            if key in record.get("sent", {}):
                continue
            scorer = person_name(first(goal, "player", "scorer", "player_name", default="")) or "گلزن نامشخص"
            assist = person_name(first(goal, "related_player", "assist", "assisted_by", default=""))
            minute = fmt_minute_caption(goal)
            score_value = f"{running_home} - {running_away}"
            team_fa = home_fa if side == "home" else away_fa if side == "away" else "تیم نامشخص"
            team_en = home if side == "home" else away if side == "away" else "Unknown team"
            caption = f"⚽️ گل برای {team_fa}\\n👤 {scorer}\\n⏱ دقیقه {minute}\\n📊 {home_fa} {score_value} {away_fa}"
            player_id = first(goal, "player_id", default=(goal.get("player") or {}).get("id") if isinstance(goal.get("player"), dict) else None)
            portrait = client.image("player", player_id)
            if not dry_run:
                send_once(state, event_id, key, "photo",
                          goal_card(home, away, team_en, scorer, assist, f"{minute}′", score_value, home_logo, away_logo, portrait), caption)

        elif kind == "var":
            goal, decision = payload
            key = event_key(decision, index, "var")
            is_home = first(decision, "is_home", default=goal.get("is_home"))
            side_value = str(first(decision, "team", "side", default=first(goal, "team", "side", default=""))).strip().lower()
            if is_home is True or side_value in {"home", home.lower()}:
                side = "home"
            elif is_home is False or side_value in {"away", away.lower()}:
                side = "away"
            else:
                side = "unknown"
            corrected = goal.get("score") if isinstance(goal.get("score"), dict) else {}
            corrected_home = first(corrected, "home", "home_score", default=None)
            corrected_away = first(corrected, "away", "away_score", default=None)
            try:
                if corrected_home is not None and corrected_away is not None:
                    running_home, running_away = int(float(corrected_home)), int(float(corrected_away))
                if side == "home":
                    running_home = max(0, running_home - 1)
                elif side == "away":
                    running_away = max(0, running_away - 1)
                corrected_score = f"\\n📊 نتیجه پس از بازبینی: {running_home} - {running_away}"
            except (TypeError, ValueError):
                corrected_score = ""
            player = person_name(first(decision, "player", "player_name", default=first(goal, "player", "scorer", default="")))
            minute_row = decision if first(decision, "minute", "min") is not None else goal
            minute = fmt_minute_caption(minute_row)
            team_fa = home_fa if side == "home" else away_fa if side == "away" else "تیم نامشخص"
            message = f"❌ گل {team_fa} مردود اعلام شد!\\n👤 {player or 'بازیکن نامشخص'}\\n⏱ دقیقه {minute}\\n📺 تصمیم نهایی VAR: گل پذیرفته نشد.{corrected_score}"
            if not dry_run:
                send_once(state, event_id, key, "text", message)

        else:
            row = payload
            key = event_key(row, index, "red-card")
            if not dry_run:
                send_once(state, event_id, key, "text",
                          red_message_by_id.get(id(row), "🟥 کارت قرمز ثبت شد."))

    if finished:
        final_score = score_text(detail, record.get("event", {}))
        if not dry_run and not record.get("sent", {}).get("full_time"):
            send_once(state, event_id, "full_time", "photo",
                      result_card(home, away, competition, final_score, home_logo, away_logo, league_logo),
                      f"🏁 نتیجهٔ نهایی مسابقه\n🏟 {home_fa} {final_score} {away_fa}\n🏆 {comp_fa}")
        if not dry_run and not record.get("sent", {}).get("team_stats"):
            stats = client.event_resource(event_id, "stats")
            send_once(state, event_id, "team_stats", "photo",
                      stats_card(home, away, team_stats_text(stats, home, away), home_logo, away_logo),
                      f"📊 آمار مسابقه\n🏟 {home_fa} vs {away_fa}")
        if not dry_run and not record.get("sent", {}).get("top_players"):
            player_stats = client.event_resource(event_id, "player-stats")
            home_top, away_top, _ = top_rated_players(player_stats, home, away,
                first(home_obj, "id", "team_id"), first(away_obj, "id", "team_id"))
            send_once(state, event_id, "top_players", "photo",
                      top_players_card(home, away, home_top, away_top, home_logo, away_logo),
                      f"⭐️ برترین بازیکنان مسابقه\n🏟 {home_fa} و {away_fa}")
        if dry_run or all(record.get("sent", {}).get(k) for k in ("full_time", "team_stats", "top_players")):
            record["status"] = "finished"
    elif live:
        record["status"] = "live"
    state.save()


def main() -> int:
    dry_run = os.getenv("DRY_RUN", "false").strip().lower() in {"1", "true", "yes"}
    client = BSDClient()
    state = RuntimeState()
    if not dry_run and (not os.getenv("TELEGRAM_BOT_TOKEN") or not os.getenv("TELEGRAM_CHAT_ID")):
        raise RuntimeError("Telegram secrets are required unless DRY_RUN=true")
    discover(client, state, dry_run)
    now = datetime.now(timezone.utc)
    candidates = []
    for key, record in state.matches.items():
        event = record.get("event", {})
        kickoff = event_datetime(event)
        if record.get("status") == "finished":
            continue
        if kickoff and kickoff > now + timedelta(hours=26):
            continue
        candidates.append(key)
    print(f"Monitoring {len(candidates)} eligible/manual match(es). dry_run={dry_run}")
    for event_id in candidates:
        try:
            process_match(client, state, event_id, dry_run)
            state.get(event_id).pop("last_error", None)
            state.get(event_id)["last_checked_at"] = utc_iso(datetime.now(timezone.utc))
        except Exception as exc:
            # One malformed or temporarily unavailable match must not block others.
            safe_error = f"{type(exc).__name__}: {exc}"
            state.get(event_id)["last_error"] = safe_error
            state.get(event_id)["last_checked_at"] = utc_iso(datetime.now(timezone.utc))
            print(f"Match {event_id} processing failed: {safe_error}")
    state.save()
    report = {
        "generated_at": utc_iso(datetime.now(timezone.utc)),
        "dry_run": dry_run,
        "last_scan": state.data.get("last_scan"),
        "eligible_queue_size": len(state.matches),
        "matches": [
            {
                "event_id": key,
                "home": side_name(row.get("event", {}), "home"),
                "away": side_name(row.get("event", {}), "away"),
                "kickoff": first(row.get("event", {}), "event_date", "date", "kickoff"),
                "selection_reason": row.get("selection_reason"),
                "source": row.get("source"),
                "status": row.get("status"),
                "notifications_sent": sorted((row.get("sent") or {}).keys()),
                "last_checked_at": row.get("last_checked_at"),
                "last_error": row.get("last_error"),
            }
            for key, row in sorted(state.matches.items())
        ],
    }
    report_path = ROOT / "reports" / "live-bot-run.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\\n", encoding="utf-8")
    summary_path = os.getenv("GITHUB_STEP_SUMMARY")
    if summary_path:
        lines = [
            "# Hooshball live bot run",
            "",
            f"- Dry run: **{dry_run}**",
            f"- Fixtures scanned: **{(state.data.get('last_scan') or {}).get('fixtures_seen', 0)}**",
            f"- Eligible queue: **{len(state.matches)}**",
            "",
            "| Event | Match | Selection reason | Status | Sent keys | Last error |",
            "|---|---|---|---|---|---|",
        ]
        for row in report["matches"]:
            label = f"{row['home']} vs {row['away']}".replace("|", "/")
            lines.append(
                f"| {row['event_id']} | {label} | {row['selection_reason']} | "
                f"{row['status']} | {', '.join(row['notifications_sent'])} | "
                f"{str(row['last_error'] or '').replace('|', '/')} |"
            )
        Path(summary_path).write_text("\\n".join(lines) + "\\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
