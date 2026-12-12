"""Persistent local state for discovery and per-match notification idempotency."""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
STATE_PATH = ROOT / "data" / "runtime_state.json"
MANUAL_PATH = ROOT / "data" / "manual_matches.json"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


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


class RuntimeState:
    def __init__(self, path: Path = STATE_PATH):
        self.path = path
        self.data = load_json(path, {
            "schema_version": 1,
            "updated_at": None,
            "matches": {},
            "last_scan": None,
        })
        self.data.setdefault("matches", {})

    @property
    def matches(self) -> dict[str, dict[str, Any]]:
        return self.data["matches"]

    def get(self, event_id: Any) -> dict[str, Any] | None:
        return self.matches.get(str(event_id))

    def upsert_match(self, event: dict[str, Any], reason: str, source: str = "auto") -> dict[str, Any]:
        event_id = event.get("id") or event.get("event_id")
        if event_id is None:
            raise ValueError("Cannot persist a match without an event ID")
        key = str(event_id)
        existing = self.matches.get(key, {})
        record = {
            **existing,
            "event_id": key,
            "selection_reason": existing.get("selection_reason") or reason,
            "source": existing.get("source") or source,
            "event": event,
            "discovered_at": existing.get("discovered_at") or utc_now().isoformat(),
            "sent": existing.get("sent") or {},
            "sent_event_ids": existing.get("sent_event_ids") or [],
            "status": existing.get("status") or "scheduled",
        }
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

    def save(self) -> None:
        self.data["updated_at"] = utc_now().isoformat()
        atomic_write(self.path, self.data)


def load_manual_matches(path: Path = MANUAL_PATH) -> list[dict[str, Any]]:
    payload = load_json(path, {"matches": []})
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict) and isinstance(payload.get("matches"), list):
        return [x for x in payload["matches"] if isinstance(x, dict)]
    return []
