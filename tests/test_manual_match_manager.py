from __future__ import annotations

import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from manual_match_manager import resolve_requests


class FakeClient:
    def __init__(self, events):
        self.events = events
        self.calls = []

    def all_pages(self, path, params, page_size=200, keys=()):
        self.calls.append((path, params))
        return self.events


def test_unique_manual_request_resolves_by_teams_and_tehran_date():
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        requests = root / "requests.json"
        manual = root / "manual.json"
        requests.write_text(json.dumps({"requests": [{
            "home": "Ajax", "away": "Feyenoord", "date": "2027-01-18", "status": "pending"
        }]}), encoding="utf-8")
        manual.write_text(json.dumps({"matches": []}), encoding="utf-8")
        client = FakeClient([{
            "id": 1234,
            "home_team": {"name": "AFC Ajax"},
            "away_team": {"name": "Feyenoord"},
            "event_date": "2027-01-18T18:00:00+00:00",
            "league_id": 88,
            "status": "notstarted",
        }])
        result = resolve_requests(
            client, requests, manual,
            now=datetime(2027, 1, 1, tzinfo=timezone.utc),
        )
        assert result["resolved"] == 1
        saved = json.loads(manual.read_text(encoding="utf-8"))["matches"]
        assert saved[0]["event_id"] == "1234"
        queue = json.loads(requests.read_text(encoding="utf-8"))["requests"][0]
        assert queue["status"] == "resolved"
        assert queue["resolved_event_id"] == "1234"
        assert client.calls[0][1]["date_from"] == "2027-01-17"
        assert client.calls[0][1]["date_to"] == "2027-01-19"


def test_persian_team_names_match_verified_provider_translations():
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        requests = root / "requests.json"
        manual = root / "manual.json"
        requests.write_text(json.dumps({"requests": [{
            "home": "آژاکس", "away": "فاینورد", "date": "2027-01-18"
        }]}), encoding="utf-8")
        manual.write_text(json.dumps({"matches": []}), encoding="utf-8")
        client = FakeClient([{
            "id": 1235, "home_team": "AFC Ajax", "away_team": "Feyenoord",
            "event_date": "2027-01-18T18:00:00+00:00", "status": "notstarted",
        }])
        result = resolve_requests(
            client, requests, manual,
            now=datetime(2027, 1, 1, tzinfo=timezone.utc),
        )
        assert result["resolved"] == 1
        assert json.loads(manual.read_text(encoding="utf-8"))["matches"][0]["event_id"] == "1235"


def test_manual_request_does_not_guess_when_multiple_fixtures_match():
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        requests = root / "requests.json"
        manual = root / "manual.json"
        requests.write_text(json.dumps({"requests": [{
            "home": "Ajax", "away": "Feyenoord", "date": "2027-01-18"
        }]}), encoding="utf-8")
        manual.write_text(json.dumps({"matches": []}), encoding="utf-8")
        events = [
            {"id": 1, "home_team": "Ajax", "away_team": "Feyenoord",
             "event_date": "2027-01-18T10:00:00+03:30", "status": "notstarted"},
            {"id": 2, "home_team": "Ajax", "away_team": "Feyenoord",
             "event_date": "2027-01-18T20:00:00+03:30", "status": "notstarted"},
        ]
        result = resolve_requests(
            FakeClient(events), requests, manual,
            now=datetime(2027, 1, 1, tzinfo=timezone.utc),
        )
        assert result["ambiguous"] == 1
        assert json.loads(requests.read_text(encoding="utf-8"))["requests"][0]["status"] == "needs_disambiguation"
        assert json.loads(manual.read_text(encoding="utf-8"))["matches"] == []


def test_not_found_request_waits_six_hours_before_retry():
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        requests = root / "requests.json"
        manual = root / "manual.json"
        requests.write_text(json.dumps({"requests": [{
            "home": "Ajax", "away": "Feyenoord", "date": "2027-01-18"
        }]}), encoding="utf-8")
        manual.write_text(json.dumps({"matches": []}), encoding="utf-8")
        first = datetime(2027, 1, 1, tzinfo=timezone.utc)
        client = FakeClient([])
        result = resolve_requests(client, requests, manual, now=first)
        assert result["not_found"] == 1
        retry = resolve_requests(
            client, requests, manual, now=first.replace(hour=5)
        )
        assert retry["skipped"] == 1
        assert len(client.calls) == 1


if __name__ == "__main__":
    test_unique_manual_request_resolves_by_teams_and_tehran_date()
    test_persian_team_names_match_verified_provider_translations()
    test_manual_request_does_not_guess_when_multiple_fixtures_match()
    test_not_found_request_waits_six_hours_before_retry()
    print("PASS: manual match request resolution tests")
