from __future__ import annotations

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from bsd_client import BSDClient
from state_manager import RuntimeState

EVENT_ID = "213783"


def rows(payload):
    return BSDClient.rows(payload, keys=("commentary", "results", "events", "data"))


def compact(row):
    return {
        key: row.get(key)
        for key in (
            "id", "event_id", "type", "minute", "min", "period",
            "text", "commentary", "description", "decision",
            "score", "player", "player_id", "team", "team_id",
            "side", "timestamp", "created_at", "updated_at",
        )
        if key in row
    }


def main():
    client = BSDClient()
    state = RuntimeState()
    record = state.get(EVENT_ID) or {}
    cursor = record.get("last_commentary_id")
    detail = client.event(EVENT_ID)
    all_payload = client.event_resource(EVENT_ID, "commentary")
    incremental_payload = client.event_resource(
        EVENT_ID, "commentary", {"since": cursor} if cursor else None
    )
    all_rows = rows(all_payload)
    incremental_rows = rows(incremental_payload)
    report = {
        "event_id": EVENT_ID,
        "saved_status": record.get("api_status"),
        "saved_score": {
            "home": (record.get("event") or {}).get("home_score"),
            "away": (record.get("event") or {}).get("away_score"),
        },
        "saved_last_commentary_id": cursor,
        "detail": {
            key: detail.get(key)
            for key in (
                "id", "status", "period", "home_score", "away_score",
                "home_score_ht", "away_score_ht", "current_minute",
                "event_date", "updated_at",
            )
            if key in detail
        },
        "all_commentary": {
            "root_type": type(all_payload).__name__,
            "root_keys": sorted(all_payload) if isinstance(all_payload, dict) else [],
            "row_count": len(all_rows),
            "rows": [compact(row) for row in all_rows],
        },
        "incremental_commentary": {
            "cursor": cursor,
            "row_count": len(incremental_rows),
            "rows": [compact(row) for row in incremental_rows],
        },
        "api_requests": client.request_count,
    }
    out = ROOT / "reports" / "hoffenheim-bayern-raw-diagnostic.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
