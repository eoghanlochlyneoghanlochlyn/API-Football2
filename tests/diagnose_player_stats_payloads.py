#!/usr/bin/env python3
"""One-shot raw BSD player-stat diagnostics for three regression fixtures.

This script is run only by a specifically tagged main-branch push. It writes
provider responses to an Actions artifact and never prints API credentials.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from bsd_client import BSDAPIError, BSDClient

TARGETS = {
    "215670": "Atlético Madrid vs Valencia",
    "209675": "Arsenal vs Bournemouth",
    "210200": "Inter vs Torino",
}


def collection_shapes(value: Any, path: str = "$") -> list[dict[str, Any]]:
    """Describe nested arrays of objects without flattening or altering raw data."""
    found: list[dict[str, Any]] = []
    if isinstance(value, list):
        object_rows = [row for row in value if isinstance(row, dict)]
        if object_rows:
            found.append({
                "path": path,
                "type": "list",
                "rows": len(value),
                "object_rows": len(object_rows),
                "first_row_keys": sorted(str(key) for key in object_rows[0]),
            })
        for index, row in enumerate(value[:3]):
            if isinstance(row, (dict, list)):
                found.extend(collection_shapes(row, f"{path}[{index}]"))
    elif isinstance(value, dict):
        for key, child in value.items():
            if isinstance(child, (dict, list)):
                found.extend(collection_shapes(child, f"{path}.{key}"))
    return found


def safe_fetch(client: BSDClient, event_id: str, resource: str) -> dict[str, Any]:
    try:
        payload = client.event_resource(event_id, resource)
        return {"ok": True, "payload": payload}
    except BSDAPIError as exc:
        return {
            "ok": False,
            "error": str(exc),
            "http_status": exc.status,
            "error_code": exc.code,
        }


def main() -> int:
    client = BSDClient()
    report: dict[str, Any] = {
        "purpose": "Compare raw player-stats responses for one successful and two failed fixtures",
        "fixtures": {},
    }

    for event_id, label in TARGETS.items():
        availability = safe_fetch(client, event_id, "availability")
        lineups = safe_fetch(client, event_id, "lineups")
        player_stats = safe_fetch(client, event_id, "player-stats")
        raw = player_stats.get("payload")
        report["fixtures"][event_id] = {
            "label": label,
            "availability": availability,
            "lineups": lineups,
            "player_stats": player_stats,
            "player_stats_root_type": type(raw).__name__,
            "player_stats_root_keys": sorted(str(key) for key in raw) if isinstance(raw, dict) else [],
            "player_stats_collection_shapes": collection_shapes(raw),
        }
        shapes = report["fixtures"][event_id]["player_stats_collection_shapes"]
        print(
            f"PLAYER-STATS DIAGNOSTIC {event_id} {label}: "
            f"ok={player_stats.get('ok')} root={type(raw).__name__} "
            f"keys={report['fixtures'][event_id]['player_stats_root_keys']} "
            f"collections={json.dumps(shapes, ensure_ascii=False)}"
        )

    report["api_usage"] = client.quota_report()
    output = ROOT / "reports" / "player-stats-diagnostic.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"DIAGNOSTIC REPORT: {output}")
    print(f"API REQUESTS: {client.request_count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
