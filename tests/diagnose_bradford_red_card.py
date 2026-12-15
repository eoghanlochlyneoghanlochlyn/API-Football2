from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from typing import Any

from bsd_client import BSDClient

EVENT_ID = 649358
TARGET_IDS = {"5562bf3ef00aafb9", "929cc25c195f25f4"}


def rows_from(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        for key in ("commentary", "events", "items", "results", "data"):
            value = payload.get(key)
            if isinstance(value, list):
                return [row for row in value if isinstance(row, dict)]
        if any(key in payload for key in ("id", "event_id", "type")):
            return [payload]
    return []


def main() -> None:
    client = BSDClient()
    event = client.event(EVENT_ID)
    commentary_payload = client.event_resource(EVENT_ID, "commentary")
    commentary_rows = rows_from(commentary_payload)
    incidents_payload = client.event_resource(EVENT_ID, "incidents")

    matches = []
    for row in commentary_rows:
        row_id = str(row.get("id", row.get("event_id", "")))
        if row_id in TARGET_IDS:
            matches.append(row)

    report = {
        "event_id": EVENT_ID,
        "event": event,
        "commentary_response_raw": commentary_payload,
        "target_commentary_rows": matches,
        "all_commentary_rows_count": len(commentary_rows),
        "incidents_response_raw": incidents_payload,
        "target_ids_found": sorted({str(r.get("id", r.get("event_id", ""))) for r in matches}),
        "target_ids_missing": sorted(TARGET_IDS - {str(r.get("id", r.get("event_id", ""))) for r in matches}),
    }
    output = Path("reports/bradford-red-card-raw-diagnosis.json")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\\n", encoding="utf-8")

    print(f"Event: {event.get('home_team', {}).get('name')} vs {event.get('away_team', {}).get('name')}")
    print(f"Commentary rows fetched: {len(commentary_rows)}")
    print(f"Target rows found: {len(matches)}")
    for row in matches:
        print(json.dumps(row, ensure_ascii=False, indent=2, default=str))
    print("Raw event/commentary/incidents saved to reports/bradford-red-card-raw-diagnosis.json")
    print(f"BSD requests: {client.request_count}; successful: {client.success_count}; failed: {client.failed_count}")


if __name__ == "__main__":
    main()
