"""Persistent queue and idempotency state for the Hooshball live bot."""
from __future__ import annotations

import json
import os
import tempfile
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
STATE_PATH = ROOT / "data" / "runtime_state.json"
MANUAL_PATH = ROOT / "data" / "manual_matches.json"

TERMINAL_EVENT_STATUSES = {
    "finished", "ft", "aet", "ap", "cancelled", "postponed", "unresolved",
    "abandoned", "suspended", "walkover", "awarded",
}
LIVE_EVENT_STATUSES = {
    "inprogress", "in_progress", "live", "playing", "1h", "2h", "ht", "et", "pen",
}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return deepcopy(default)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Persistent JSON state is malformed: {path} ({exc})") from exc


def atomic_write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name, dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def normalized_status(event: dict[str, Any]) -> str:
    value = event.get("status", "")
    if isinstance(value, dict):
        value = value.get("name") or value.get("status") or value.get("short_name") or ""
    return str(value or "").strip().lower().replace("-", "_").replace(" ", "_")


class RuntimeState:
    def __init__(self, path: Path = STATE_PATH):
        self.path = path
        self.data = load_json(path, {
            "schema_version": 2,
            "updated_at": None,
            "matches": {},
            "last_scan": None,
            "fixture_changes": {"since": None, "last_poll_at": None, "seen": []},
            "api_quota": {},
        })
        if not isinstance(self.data, dict):
            raise RuntimeError(f"Persistent state root must be a JSON object: {path}")
        self.data.setdefault("schema_version", 2)
        self.data.setdefault("matches", {})
        self.data.setdefault("fixture_changes", {"since": None, "last_poll_at": None, "seen": []})
        self.data.setdefault("api_quota", {})
        self.data["schema_version"] = 2

    @property
    def matches(self) -> dict[str, dict[str, Any]]:
        return self.data["matches"]

    def get(self, event_id: Any) -> dict[str, Any] | None:
        return self.matches.get(str(event_id))

    def upsert_match(
        self,
        event: dict[str, Any],
        reason: str,
        source: str = "auto",
        force_refresh: bool = True,
    ) -> dict[str, Any]:
        event_id = event.get("id") or event.get("event_id")
        if event_id is None:
            raise ValueError("Cannot persist a match without an event ID")
        key = str(event_id)
        existing = self.matches.get(key, {})
        compact_event = {name: value for name, value in event.items() if name != "head_to_head"}
        record = {
            **existing,
            "event_id": key,
            "selection_reason": "manual_override" if source == "manual" else (existing.get("selection_reason") or reason),
            "source": "manual" if source == "manual" else (existing.get("source") or source),
            "event": compact_event if force_refresh or not existing.get("event") else existing["event"],
            "discovered_at": existing.get("discovered_at") or utc_now().isoformat(),
            "sent": existing.get("sent") or {},
            "sent_event_ids": existing.get("sent_event_ids") or [],
            "status": existing.get("status") or "scheduled",
        }

        api_status = normalized_status(event)
        record["api_status"] = api_status or record.get("api_status", "")
        if api_status in TERMINAL_EVENT_STATUSES:
            record["status"] = api_status
            if api_status in {"finished", "ft", "aet", "ap"}:
                record.setdefault("finished_at", utc_now().isoformat())
        elif api_status in LIVE_EVENT_STATUSES:
            record["status"] = "live"

        self.matches[key] = record
        return record

    def mark_sent(self, event_id: Any, notification_key: str) -> None:
        record = self.matches[str(event_id)]
        record.setdefault("sent", {})[notification_key] = utc_now().isoformat()

    def mark_event_sent(self, event_id: Any, stable_id: str) -> None:
        record = self.matches[str(event_id)]
        sent = record.setdefault("sent_event_ids", [])
        if stable_id not in sent:
            sent.append(stable_id)

    def save(self) -> bool:
        """Write only semantic changes; skip heartbeat-only commits."""
        candidate = deepcopy(self.data)
        candidate.pop("updated_at", None)
        current = load_json(self.path, None)
        if isinstance(current, dict):
            current_compare = deepcopy(current)
            current_compare.pop("updated_at", None)
        else:
            current_compare = current
        if current_compare == candidate:
            return False
        self.data["updated_at"] = utc_now().isoformat()
        atomic_write(self.path, self.data)
        return True


def load_manual_matches(path: Path = MANUAL_PATH) -> list[dict[str, Any]]:
    payload = load_json(path, {"matches": []})
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict) and isinstance(payload.get("matches"), list):
        return [x for x in payload["matches"] if isinstance(x, dict)]
    return []
