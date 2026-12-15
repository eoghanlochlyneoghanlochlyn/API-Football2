from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from bsd_client import BSDClient

EVENT_IDS = ("649358", "656648")
FIELDS = (
    "league", "competition", "tournament", "league_id", "competition_id",
    "tournament_id", "season", "season_id", "round", "round_name",
    "round_label", "stage", "stage_name", "group_name",
)

def compact(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: compact(item)
            for key, item in value.items()
            if key.lower() not in {"logo", "image", "url", "description"}
        }
    if isinstance(value, list):
        return [compact(item) for item in value[:30]]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)

def main() -> None:
    client = BSDClient()
    report: dict[str, Any] = {"test": "read-only lineup competition diagnosis", "matches": []}
    for event_id in EVENT_IDS:
        try:
            event = client.event(event_id)
            competition_fields = {key: compact(event.get(key)) for key in FIELDS if key in event}
            report["matches"].append({
                "event_id": event_id,
                "home": event.get("home_team"),
                "away": event.get("away_team"),
                "top_level_keys": sorted(event.keys()),
                "competition_fields": competition_fields,
                "competition_candidates": {
                    key: compact(value)
                    for key, value in event.items()
                    if any(term in key.lower() for term in ("league", "competition", "tournament"))
                },
            })
        except Exception as exc:
            report["matches"].append({"event_id": event_id, "error": f"{type(exc).__name__}: {exc}"})
    Path("reports").mkdir(exist_ok=True)
    Path("reports/lineup-competition-diagnosis.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"BSD requests: {client.request_count}; successes: {client.success_count}; failures: {client.failed_count}")

if __name__ == "__main__":
    main()
