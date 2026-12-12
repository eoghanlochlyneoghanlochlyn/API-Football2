from __future__ import annotations

import json
import tempfile
from pathlib import Path
from datetime import datetime, timedelta, timezone
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from state_manager import RuntimeState, load_manual_matches
from live_bot import in_discovery_window


def test_state_preserves_sent_markers_and_manual_source():
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "state.json"
        state = RuntimeState(path)
        state.upsert_match({"id": 123, "home_team": {"name": "A"}, "away_team": {"name": "B"}},
                           "manual_override", "manual")
        state.mark_sent("123", "kickoff")
        state.save()
        loaded = RuntimeState(path)
        record = loaded.get(123)
        assert record["source"] == "manual"
        assert "kickoff" in record["sent"]
        loaded.upsert_match({"id": 123, "status": "live"}, "competition:all", "auto")
        assert loaded.get(123)["source"] == "manual"
        assert "kickoff" in loaded.get(123)["sent"]


def test_manual_match_file_accepts_object_or_list():
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "manual.json"
        path.write_text(json.dumps({"matches": [{"event_id": 7}]}), encoding="utf-8")
        assert load_manual_matches(path) == [{"event_id": 7}]
        path.write_text(json.dumps([{"id": 8}]), encoding="utf-8")
        assert load_manual_matches(path) == [{"id": 8}]


def test_discovery_window_is_exactly_rolling_24_hours():
    now = datetime(2026, 12, 12, 5, 0, tzinfo=timezone.utc)
    assert in_discovery_window({"event_date": (now + timedelta(hours=24)).isoformat()}, now, 24)
    assert not in_discovery_window({"event_date": (now + timedelta(hours=24, seconds=1)).isoformat()}, now, 24)
    assert not in_discovery_window({"event_date": (now - timedelta(seconds=1)).isoformat()}, now, 24)
    assert not in_discovery_window({"id": 123}, now, 24)


if __name__ == "__main__":
    test_state_preserves_sent_markers_and_manual_source()
    test_manual_match_file_accepts_object_or_list()
    test_discovery_window_is_exactly_rolling_24_hours()
    print("Runtime persistence and exact-window tests passed.")
