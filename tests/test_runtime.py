from __future__ import annotations

import json
import tempfile
from pathlib import Path
from datetime import datetime, timedelta, timezone
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from state_manager import RuntimeState, load_manual_matches
from live_bot import in_discovery_window, discovery_due
from bsd_client import BSDClient, BSDAPIError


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


def test_discovery_due_respects_ten_minute_interval():
    now = datetime(2026, 12, 12, 7, 0, tzinfo=timezone.utc)
    assert discovery_due(None, now)
    assert not discovery_due({"at": (now - timedelta(minutes=9)).isoformat()}, now)
    assert discovery_due({"at": (now - timedelta(minutes=10)).isoformat()}, now)
    assert not discovery_due({"at": (now - timedelta(minutes=5)).isoformat()}, now)
    assert discovery_due({"at": "invalid"}, now)


def test_client_loads_up_to_twenty_api_keys():
    import os
    from unittest.mock import patch

    env = {"BZZOIRO_API_KEY": "key-one"}
    env.update({f"BZZOIRO_API_KEY{i}": f"key-{i}" for i in range(2, 21)})
    with patch.dict(os.environ, env, clear=True):
        client = BSDClient()
    assert len(client.tokens) == 20
    assert client.tokens[0] == "key-one"
    assert client.tokens[1] == "key-2"
    assert client.tokens[-1] == "key-20"

    with patch.dict(os.environ, {"BZZOIRO_API_KEY2": "secondary-only"}, clear=True):
        client = BSDClient()
    assert client.tokens == ["secondary-only"]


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
    test_discovery_due_respects_ten_minute_interval()
    test_client_loads_up_to_twenty_api_keys()
    print("Runtime persistence, exact-window and 20-key configuration tests passed.")
