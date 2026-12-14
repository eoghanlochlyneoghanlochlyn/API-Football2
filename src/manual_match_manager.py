"""Resolve user-requested fixtures against BSD and pin unique matches."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import unicodedata
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from bsd_client import BSDClient
from state_manager import RuntimeState, atomic_write
from hooshball_name_translations import translate_team

REQUESTS_PATH = ROOT / "data" / "manual_match_requests.json"
MANUAL_PATH = ROOT / "data" / "manual_matches.json"
IRAN_TZ = ZoneInfo("Asia/Tehran")
RETRY_HOURS = 6
FINISHED = {"finished", "ft", "aet", "ap", "full_time", "completed", "ended"}
DISRUPTED = {"postponed", "cancelled", "canceled", "abandoned", "suspended", "walkover", "awarded"}


def _first(row: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = row.get(key)
        if value not in (None, ""):
            return value
    return None


def _team_name(event: dict[str, Any], side: str) -> str:
    value = event.get(f"{side}_team")
    if isinstance(value, dict):
        value = _first(value, "name", "short_name", "display_name")
    if not value:
        value = _first(event, side, f"{side}_team_name", f"{side}_name")
    return str(value or "").strip()


def _normalize_name(value: Any) -> str:
    raw = unicodedata.normalize("NFKD", str(value or "").casefold())
    raw = "".join(char for char in raw if not unicodedata.combining(char))
    return "".join(char for char in raw if char.isalnum())


def _name_score(requested: str, actual: str) -> int:
    left = _normalize_name(requested)
    actual_names = {str(actual or "")}
    if actual:
        # The repository already has verified English-to-Persian team names.
        # This lets requests written in Persian match the provider's English name.
        actual_names.add(translate_team(actual))
    right_names = {_normalize_name(name) for name in actual_names}
    right_names.discard("")
    if not left or not right_names:
        return 0
    if left in right_names:
        return 2
    if any(min(len(left), len(right)) >= 4 and (left in right or right in left) for right in right_names):
        return 1
    return 0


def _kickoff(event: dict[str, Any]) -> datetime | None:
    raw = _first(event, "event_date", "date", "kickoff", "start_time")
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except ValueError:
        return None


def _local_match_date(event: dict[str, Any]) -> str | None:
    kickoff = _kickoff(event)
    return kickoff.astimezone(IRAN_TZ).date().isoformat() if kickoff else None


def _status(event: dict[str, Any]) -> str:
    value = event.get("status", "")
    if isinstance(value, dict):
        value = _first(value, "name", "status", "short_name") or ""
    return str(value).strip().lower().replace("-", "_").replace(" ", "_")


def _request_id(request: dict[str, Any]) -> str:
    raw = "|".join((
        _normalize_name(request.get("home")),
        _normalize_name(request.get("away")),
        str(request.get("date") or ""),
    ))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _read_object(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    if not path.exists():
        return dict(default)
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise RuntimeError(f"Expected a JSON object in {path}")
    return value


def _candidate_matches(events: list[dict[str, Any]], request: dict[str, Any]) -> list[tuple[int, dict[str, Any]]]:
    found: list[tuple[int, dict[str, Any]]] = []
    for event in events:
        if _local_match_date(event) != request["date"]:
            continue
        if _status(event) in FINISHED | DISRUPTED:
            continue
        home_score = _name_score(request["home"], _team_name(event, "home"))
        away_score = _name_score(request["away"], _team_name(event, "away"))
        if home_score and away_score:
            found.append((home_score + away_score, event))
    if not found:
        return []
    best = max(score for score, _ in found)
    return [(score, event) for score, event in found if score == best]


def resolve_requests(
    client: BSDClient,
    requests_path: Path = REQUESTS_PATH,
    manual_path: Path = MANUAL_PATH,
    now: datetime | None = None,
) -> dict[str, int]:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)

    requests_payload = _read_object(requests_path, {"requests": []})
    manual_payload = _read_object(manual_path, {"matches": []})
    requests = requests_payload.get("requests")
    manual_matches = manual_payload.get("matches")
    if not isinstance(requests, list) or not isinstance(manual_matches, list):
        raise RuntimeError("Both manual-match files must contain a 'requests'/'matches' list.")

    counts = {"checked": 0, "resolved": 0, "not_found": 0, "ambiguous": 0, "skipped": 0}
    events_by_date: dict[str, list[dict[str, Any]]] = {}
    manual_ids = {
        str(_first(row, "event_id", "id", "match_id"))
        for row in manual_matches if isinstance(row, dict)
        and _first(row, "event_id", "id", "match_id") is not None
    }
    changed_requests = False
    changed_manual = False

    for request in requests:
        if not isinstance(request, dict) or request.get("status", "pending") != "pending":
            continue
        home, away, match_date = (
            str(request.get("home") or "").strip(),
            str(request.get("away") or "").strip(),
            str(request.get("date") or "").strip(),
        )
        try:
            date.fromisoformat(match_date)
        except ValueError:
            request["status"] = "invalid"
            request["error"] = "date must be YYYY-MM-DD"
            changed_requests = True
            continue
        if not home or not away:
            request["status"] = "invalid"
            request["error"] = "home and away team names are required"
            changed_requests = True
            continue

        request.setdefault("request_id", _request_id(request))
        last_checked = request.get("last_checked_at")
        if last_checked:
            try:
                previous = datetime.fromisoformat(str(last_checked).replace("Z", "+00:00"))
                if previous.tzinfo is None:
                    previous = previous.replace(tzinfo=timezone.utc)
                if now - previous.astimezone(timezone.utc) < timedelta(hours=RETRY_HOURS):
                    counts["skipped"] += 1
                    continue
            except ValueError:
                pass

        if match_date not in events_by_date:
            target = date.fromisoformat(match_date)
            # Include adjacent UTC dates because a Tehran calendar day crosses UTC midnight.
            events_by_date[match_date] = client.all_pages(
                "/events/",
                {
                    "date_from": (target - timedelta(days=1)).isoformat(),
                    "date_to": (target + timedelta(days=1)).isoformat(),
                },
                page_size=200,
                keys=("results", "events", "fixtures", "matches", "data"),
            )

        counts["checked"] += 1
        request["last_checked_at"] = now.isoformat()
        candidates = _candidate_matches(events_by_date[match_date], request)
        if not candidates:
            request["last_result"] = "not_found"
            request["last_result_at"] = now.isoformat()
            counts["not_found"] += 1
            changed_requests = True
            continue

        if len(candidates) > 1:
            request["status"] = "needs_disambiguation"
            request["candidates"] = [
                {
                    "event_id": str(_first(event, "id", "event_id")),
                    "home": _team_name(event, "home"),
                    "away": _team_name(event, "away"),
                    "kickoff": _first(event, "event_date", "date", "kickoff"),
                    "league_id": _first(event, "league_id", "competition_id"),
                }
                for _, event in candidates
            ]
            counts["ambiguous"] += 1
            changed_requests = True
            continue

        fixture = candidates[0][1]
        event_id = _first(fixture, "id", "event_id")
        if event_id is None:
            request["status"] = "invalid"
            request["error"] = "BSD returned a matching fixture without an event ID"
            changed_requests = True
            continue
        event_id = str(event_id)
        if event_id not in manual_ids:
            manual_matches.append({
                **fixture,
                "event_id": event_id,
                "manual_request_id": request["request_id"],
                "manual_requested_at": request.get("requested_at") or now.isoformat(),
            })
            manual_ids.add(event_id)
            changed_manual = True
        request["status"] = "resolved"
        request["resolved_event_id"] = event_id
        request["resolved_at"] = now.isoformat()
        request["resolved_fixture"] = {
            "home": _team_name(fixture, "home"),
            "away": _team_name(fixture, "away"),
            "kickoff": _first(fixture, "event_date", "date", "kickoff"),
            "league_id": _first(fixture, "league_id", "competition_id"),
        }
        request.pop("last_result", None)
        counts["resolved"] += 1
        changed_requests = True

    if changed_requests:
        atomic_write(requests_path, requests_payload)
    if changed_manual:
        atomic_write(manual_path, manual_payload)
    return counts


def main() -> int:
    requests_payload = _read_object(REQUESTS_PATH, {"requests": []})
    pending = [
        row for row in requests_payload.get("requests", [])
        if isinstance(row, dict) and row.get("status", "pending") == "pending"
    ]
    if not pending:
        print("Manual match resolver: no pending requests.")
        return 0

    state = RuntimeState()
    client = BSDClient(quota_state=state.data.setdefault("api_quota", {}))
    try:
        counts = resolve_requests(client)
    finally:
        # Persist account cooldowns even if the resolver exits on a quota/API error.
        state.save()
    print(
        "Manual match resolver: "
        + json.dumps(counts, ensure_ascii=False, sort_keys=True)
        + f"; BSD API requests={client.request_count}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
