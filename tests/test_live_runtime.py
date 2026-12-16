from __future__ import annotations

import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
import sys
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from bsd_client import BSDAPIError, BSDClient, parse_rate_limit
from email.message import Message
from io import BytesIO
from urllib.error import HTTPError
from unittest.mock import patch
from state_manager import RuntimeState
from live_bot import (
    _is_goal_cancellation,
    discovery_due,
    interval_due,
    is_disrupted,
    is_finished,
    is_live,
    _card_is_rescinded,
    _is_red_card_rescission,
    final_score_text,
    has_final_score,
    _match_items_snapshot,
    lineup_is_publishable,
    _team_stats_complete,
    _player_stats_complete,
    _live_events_by_id,
    discover_live_matches,
    goal_identity,
    preferred_goal_duplicate_indices,
    deliver_goal_notification,
)


def test_status_normalization_matches_bsd_values():
    assert is_live({"status": "inprogress"})
    assert is_live({"status": "in_progress"})
    assert is_live({"status": "live"})
    assert is_finished({"status": "finished"})
    assert is_finished({"status": "full-time"})
    assert is_disrupted({"status": "postponed"})
    assert is_disrupted({"status": "cancelled"})
    assert is_disrupted({"status": "suspended"})
    assert not is_live({"status": "notstarted"})


def test_poll_intervals_use_utc_timestamps():
    now = datetime(2026, 12, 12, 7, 0, tzinfo=timezone.utc)
    assert discovery_due(None, now)
    assert not discovery_due({"at": (now - timedelta(minutes=9)).isoformat()}, now)
    assert discovery_due({"at": (now - timedelta(minutes=10)).isoformat()}, now)
    assert not discovery_due({"at": (now - timedelta(minutes=5)).isoformat()}, now)
    assert interval_due(None, now, 5)
    assert not interval_due((now - timedelta(minutes=4)).isoformat(), now, 5)


def test_goal_cancellation_requires_final_disallowance_language():
    assert _is_goal_cancellation({"type": "var", "text": "The goal is disallowed after VAR review."})
    assert _is_goal_cancellation({"decision": "goalNotAwarded"})
    assert not _is_goal_cancellation({"type": "var", "text": "VAR check complete. Play on."})
    assert not _is_goal_cancellation({"type": "var", "text": "Penalty awarded after VAR."})


def test_rate_limit_structured_header_parser():
    parsed = parse_rate_limit('"football";r=7213;t=52800')
    assert parsed == {"scope": "football", "remaining": 7213, "reset_seconds": 52800}
    assert parse_rate_limit(None) == {}
    assert parse_rate_limit('"football";r=0;t=10')["remaining"] == 0


def test_newline_key_list_and_account_groups():
    with patch.dict(os.environ, {
        "BZZOIRO_API_KEYS": "token-a\n token-b \ntoken-c\n",
        "BZZOIRO_API_KEY_GROUPS": "account-a\naccount-a\naccount-b\n",
    }, clear=True):
        client = BSDClient()
    assert client.tokens == ["token-a", "token-b", "token-c"]
    assert client.token_groups == ["account-a", "account-a", "account-b"]
    assert client.groups == ["account-a", "account-b"]
    assert len(client.group_keys["account-a"]) == 2


def test_unlabelled_keys_share_one_quota_group():
    with patch.dict(os.environ, {
        "BZZOIRO_API_KEYS": "token-a\ntoken-b\n",
    }, clear=True):
        client = BSDClient()
    assert client.groups == ["default"]
    assert client.token_groups == ["default", "default"]


def test_duplicate_token_is_allowed_in_separate_logical_groups():
    with patch.dict(os.environ, {
        "BZZOIRO_API_KEYS": "same-token\nsame-token\nsame-token",
        "BZZOIRO_API_KEY_GROUPS": "account-a\naccount-b\naccount-a",
    }, clear=True):
        client = BSDClient()

    # Same credential can occupy separate scheduler groups. Repeating it
    # inside one group is collapsed to avoid pointless identical retries.
    assert client.tokens == ["same-token", "same-token"]
    assert client.token_groups == ["account-a", "account-b"]
    assert client.groups == ["account-a", "account-b"]
    assert client.group_keys == {
        "account-a": ["same-token"],
        "account-b": ["same-token"],
    }
    assert client._select_group() == "account-a"
    assert client._select_group() == "account-b"


def test_account_group_line_count_must_match_key_count():
    with patch.dict(os.environ, {
        "BZZOIRO_API_KEYS": "token-a\ntoken-b\n",
        "BZZOIRO_API_KEY_GROUPS": "account-a\n",
    }, clear=True):
        try:
            BSDClient()
        except BSDAPIError as exc:
            assert "one non-empty account label" in str(exc)
        else:
            raise AssertionError("Mismatched account groups should fail closed")


def test_legacy_keys_remain_supported_and_grouped():
    with patch.dict(os.environ, {
        "BZZOIRO_API_KEY": "legacy-a",
        "BZZOIRO_API_KEY2": "legacy-b",
        "BZZOIRO_API_ACCOUNT": "bsd-one",
        "BZZOIRO_API_ACCOUNT2": "bsd-two",
    }, clear=True):
        client = BSDClient()
    assert client.tokens == ["legacy-a", "legacy-b"]
    assert client.token_groups == ["bsd-one", "bsd-two"]


def test_successful_quota_counters_do_not_dirty_persistent_state():
    quota_state = {}
    client = BSDClient(token="only-token", quota_state=quota_state)
    client._record_quota("default", {"RateLimit": '"football";r=7499;t=86300'})
    assert quota_state == {}
    assert client.quota_report()["accounts"]["default"]["remaining"] == 7499
    client._record_quota("default", {"RateLimit": '"football";r=0;t=3600'})
    assert quota_state["default"]["remaining"] == 0
    assert "reset_at" in quota_state["default"]


def test_exhausted_account_is_skipped_when_another_is_available():
    reset_at = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    quota_state = {"account-a": {"remaining": 0, "reset_at": reset_at}}
    with patch.dict(os.environ, {
        "BZZOIRO_API_KEYS": "token-a\ntoken-b\n",
        "BZZOIRO_API_KEY_GROUPS": "account-a\naccount-b\n",
    }, clear=True):
        client = BSDClient(quota_state=quota_state)
    assert client._select_group() == "account-b"


def test_account_rotation_persists_across_github_actions_runs():
    quota_state = {}
    env = {
        "BZZOIRO_API_KEYS": "token-a\ntoken-b",
        "BZZOIRO_API_KEY_GROUPS": "account-a\naccount-b",
    }
    with patch.dict(os.environ, env, clear=True):
        first_run = BSDClient(quota_state=quota_state)
    assert first_run._select_group() == "account-a"
    assert quota_state["_scheduler"]["next_group_index"] == 1

    # A new process/client must continue with the other independent quota.
    with patch.dict(os.environ, env, clear=True):
        next_run = BSDClient(quota_state=quota_state)
    assert next_run._select_group() == "account-b"
    assert quota_state["_scheduler"]["next_group_index"] == 0


def test_state_save_skips_heartbeat_only_writes_and_tracks_api_status():
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "state.json"
        state = RuntimeState(path)
        assert state.save() is True
        assert state.save() is False
        record = state.upsert_match(
            {
                "id": 123, "status": "postponed", "replaced_by": 456,
                "head_to_head": {"recent_matches": [{"id": 1}]},
            },
            "selected_club", "auto",
        )
        assert "head_to_head" not in record["event"]
        assert record["api_status"] == "postponed"
        assert record["status"] == "postponed"
        assert state.save() is True
        assert state.save() is False



def test_match_iteration_uses_snapshot_when_replacement_is_added():
    with tempfile.TemporaryDirectory() as folder:
        state = RuntimeState(Path(folder) / "state.json")
        state.upsert_match({"id": 209680, "status": "postponed"}, "selected_club")

        snapshot = _match_items_snapshot(state)
        state.upsert_match({"id": 642951, "status": "notstarted"}, "replacement")

        # Iterating the original snapshot remains safe after the live mapping grows.
        visited = [key for key, _record in snapshot]
        assert visited == ["209680"]
        assert "642951" in state.matches

def test_extra_time_and_penalty_score_formatting():
    assert has_final_score({"home_score": 0, "away_score": 0})
    assert not has_final_score({"home_score": None, "away_score": None})
    assert final_score_text({"home_score": 2, "away_score": 1}) == "2 - 1"
    assert final_score_text({
        "home_score": 1,
        "away_score": 1,
        "extra_time_score": {"home": 1, "away": 0},
        "penalty_shootout": {"home": 5, "away": 4},
    }) == "2 - 1 (pen. 5 - 4)"


def test_late_red_card_rescission_is_recognized_and_matched():
    assert _is_red_card_rescission({
        "type": "var",
        "text": "The red card was overturned after VAR review.",
    })
    assert not _is_red_card_rescission({
        "type": "var",
        "text": "The goal was disallowed after VAR review.",
    })
    red_card = {
        "type": "red_card", "player_id": 41, "is_home": True, "minute": 72,
    }
    rescinded_incident = {
        "type": "card", "card": "red", "player_id": 41,
        "is_home": True, "minute": 72, "rescinded": True,
    }
    assert _card_is_rescinded(red_card, [rescinded_incident])
    assert not _card_is_rescinded(red_card, [{
        **rescinded_incident, "card": "yellow",
    }])


def test_invalid_key_retries_next_key_in_same_account_group():
    class FakeResponse:
        headers = {"RateLimit": '"football";r=7000;t=3600'}

        def read(self):
            return b'{"ok": true}'

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    calls = []

    def fake_urlopen(request, timeout=25):
        auth = request.get_header("Authorization")
        calls.append(auth)
        if auth == "Token bad-token":
            raise HTTPError(
                request.full_url, 401, "unauthorized", Message(),
                BytesIO(b'{"code":"invalid_token"}'),
            )
        return FakeResponse()

    quota_state = {}
    with patch.dict(os.environ, {
        "BZZOIRO_API_KEYS": "bad-token\ngood-token",
        "BZZOIRO_API_KEY_GROUPS": "same-account\nsame-account",
    }, clear=True):
        client = BSDClient(quota_state=quota_state)
    with patch("bsd_client.urlopen", side_effect=fake_urlopen):
        payload = client.get("/events/live/")
    assert payload == {"ok": True}
    assert calls == ["Token bad-token", "Token good-token"]
    assert client.request_count == 2
    assert client.success_count == 1
    assert quota_state["same-account"]["preferred_key_index"] == 1

    # The next GitHub Actions run starts with the working key, not the bad one.
    calls.clear()
    with patch.dict(os.environ, {
        "BZZOIRO_API_KEYS": "bad-token\ngood-token",
        "BZZOIRO_API_KEY_GROUPS": "same-account\nsame-account",
    }, clear=True):
        next_run_client = BSDClient(quota_state=quota_state)
    with patch("bsd_client.urlopen", side_effect=fake_urlopen):
        assert next_run_client.get("/events/live/") == {"ok": True}
    assert calls == ["Token good-token"]





def _players(prefix, count):
    return [{"name": f"{prefix} {i}"} for i in range(count)]


def test_lineups_require_eleven_starters_for_both_teams():
    payload = {"lineup_status": "confirmed", "lineups": {
        "home": {"starting_xi": _players("H", 11), "bench": _players("HB", 7)},
        "away": {"starting_xi": _players("A", 10), "bench": _players("AB", 7)},
    }}
    assert not lineup_is_publishable(payload)
    payload["lineups"]["away"]["starting_xi"] = _players("A", 11)
    assert lineup_is_publishable(payload)


def test_lineup_bench_is_optional_inside_thirty_minutes():
    payload = {"lineup_status": "confirmed", "lineups": {
        "home": {"starting_xi": _players("H", 11), "bench": _players("HB", 7)},
        "away": {"starting_xi": _players("A", 11)},
    }}
    assert not lineup_is_publishable(payload, allow_incomplete_bench=False)
    assert lineup_is_publishable(payload, allow_incomplete_bench=True)

    # In the final 30 minutes, neither team needs a populated bench.
    payload["lineups"]["home"]["bench"] = []
    assert lineup_is_publishable(payload, allow_incomplete_bench=True)


def test_lineups_without_eleven_starters_never_publish_even_late():
    payload = {"lineup_status": "confirmed", "lineups": {
        "home": {"starting_xi": _players("H", 10), "bench": []},
        "away": {"starting_xi": _players("A", 11), "bench": []},
    }}
    assert not lineup_is_publishable(payload, allow_incomplete_bench=True)


def test_complete_stats_require_both_teams_and_three_rated_players_each():
    assert _team_stats_complete({"stats": {
        "home": {"possession": 55}, "away": {"possession": 45},
    }})
    assert not _team_stats_complete({"stats": {"home": {"possession": 55}, "away": {}}})
    assert _player_stats_complete(_players("H", 3), _players("A", 3))
    assert not _player_stats_complete(_players("H", 3), _players("A", 2))



def test_live_event_discovery_audits_every_event_and_adds_flat_liverpool_fixture():
    from unittest.mock import patch
    with tempfile.TemporaryDirectory() as folder:
        state = RuntimeState(Path(folder) / "state.json")
        raw = {
            "results": [
                {
                    "event_id": 213101,
                    "home": "Liverpool FC",
                    "away": "Leeds United",
                    "home_team_id": 1,
                    "away_team_id": 2,
                    "status": "live",
                    "league_id": 1,
                },
                {
                    "event_id": 213102,
                    "home": "Unselected FC",
                    "away": "Another FC",
                    "home_team_id": 90001,
                    "away_team_id": 90002,
                    "status": "live",
                    "league_id": 99999,
                },
            ]
        }
        live_by_id = _live_events_by_id(raw)
        assert set(live_by_id) == {"213101", "213102"}
        config = {"team_ids": ["8650"], "competitions": []}
        catalog = {"teams": [{"id": "8650", "name": "Liverpool"}]}
        mapping = {"teams": {"8650": {"bsd_id": 1, "status": "MATCHED"}}, "competitions": {}}
        with patch("live_bot.load_selection", return_value=(config, catalog)), \
             patch("live_bot.load_bsd_mapping", return_value=mapping):
            added = discover_live_matches(state, live_by_id)
        assert added == 1
        assert "213101" in state.matches
        audit = state.data["live_discovery"]
        assert audit["received"] == 2
        assert audit["selected"][0]["event_id"] == "213101"
        assert audit["selected"][0]["home_team_id"] == "1"
        assert audit["rejected"][0]["event_id"] == "213102"
        assert audit["rejected"][0]["reason"] == "not_selected_by_team_or_competition"


def test_unmapped_competition_can_be_selected_by_exact_name():
    from match_selection import fixture_selection_reason

    config = {
        "team_ids": [],
        "competitions": [{"id": 10703, "mode": "all", "source_name": "FIFA Intercontinental Cup"}],
    }
    catalog = {
        "teams": [],
        "competitions": [{"id": 10703, "source_name": "FIFA Intercontinental Cup"}],
    }
    mapping = {"teams": {}, "competitions": {"10703": {"status": "NOT_FOUND"}}}
    event = {
        "id": 777001,
        "home": "Paris Saint-Germain",
        "away": "Opponent FC",
        "home_team_id": 114,
        "away_team_id": 999,
        "competition": {"name": "FIFA Intercontinental Cup", "id": 55555},
    }
    assert fixture_selection_reason(event, config, catalog, mapping, []) == "competition:10703:all"


def test_goal_fingerprint_ignores_changed_provider_id():
    from live_bot import goal_fingerprint
    one = {"id": 101, "player_id": 77, "minute": 34, "added_time": 0}
    replay = {"id": 909, "player_id": 77, "minute": 34, "added_time": 0}
    assert goal_fingerprint(one, "home", "goal") == goal_fingerprint(replay, "home", "goal")
    assert goal_fingerprint(one, "home", "goal") != goal_fingerprint(one, "away", "goal")


def test_final_stats_retry_policy_backs_off_without_stopping_after_one_hour():
    from live_bot import (
        STATS_DEADLINE_MINUTES,
        STATS_MAX_RETRY_HOURS,
        STATS_POST_DEADLINE_RECHECK_MINUTES,
        STATS_RECHECK_MINUTES,
        STATS_SETTLE_MINUTES,
        STATS_SLOW_RECHECK_MINUTES,
        stats_recheck_interval_minutes,
    )
    assert STATS_SETTLE_MINUTES == 5
    assert STATS_RECHECK_MINUTES == 5
    assert STATS_DEADLINE_MINUTES == 55
    assert STATS_POST_DEADLINE_RECHECK_MINUTES == 15
    assert STATS_SLOW_RECHECK_MINUTES == 60
    assert STATS_MAX_RETRY_HOURS == 48
    assert stats_recheck_interval_minutes(timedelta(minutes=40)) == 5
    assert stats_recheck_interval_minutes(timedelta(minutes=55)) == 5
    assert stats_recheck_interval_minutes(timedelta(minutes=70)) == 15
    assert stats_recheck_interval_minutes(timedelta(hours=3)) == 15
    assert stats_recheck_interval_minutes(timedelta(hours=4)) == 60
    assert stats_recheck_interval_minutes(timedelta(hours=47)) == 60


def test_bsd_player_stats_root_list_is_parsed_and_unused_subs_are_ignored():
    from match_helpers import top_rated_players

    rows = []
    names = {}
    for team_id, prefix, first_id in ((54, "Home", 100), (47, "Away", 200)):
        for index, rating in enumerate((8.1, 9.2, 8.7)):
            player_id = first_id + index
            names[str(player_id)] = f"{prefix} {index + 1}"
            rows.append({
                "player_id": player_id,
                "team_id": team_id,
                "minutes_played": 90,
                "rating": rating,
                "bsd_rating": rating - 0.2,
            })
        substitute_id = first_id + 9
        names[str(substitute_id)] = f"{prefix} unused substitute"
        rows.append({
            "player_id": substitute_id,
            "team_id": team_id,
            "minutes_played": 0,
            "rating": None,
            "bsd_rating": None,
        })

    payload = {"count": len(rows), "event_id": 215670, "player_stats": rows}
    home, away, diagnostics = top_rated_players(
        payload, "Home Team", "Away Team", 54, 47, names
    )
    assert [player["rating"] for player in home] == [9.2, 8.7, 8.1]
    assert [player["rating"] for player in away] == [9.2, 8.7, 8.1]
    assert diagnostics["rows_received"] == 8
    assert diagnostics["active_rows"] == 6
    assert diagnostics["rated_home"] == diagnostics["rated_away"] == 3
    assert diagnostics["rating_source"] == "rating"


def test_player_ratings_fallback_to_bsd_scale_only_as_a_complete_match_set():
    from match_helpers import top_rated_players

    rows = []
    names = {}
    for team_id, prefix, first_id in ((18, "Home", 300), (2, "Away", 400)):
        for index, score in enumerate((8.4, 9.1, 8.8)):
            player_id = first_id + index
            names[str(player_id)] = f"{prefix} {index + 1}"
            rows.append({
                "player_id": player_id,
                "team_id": team_id,
                "minutes_played": 90,
                "rating": None,
                "bsd_rating": score,
            })

    payload = {"count": len(rows), "event_id": 209675, "player_stats": rows}
    home, away, diagnostics = top_rated_players(
        payload, "Home Team", "Away Team", 18, 2, names
    )
    assert [player["rating"] for player in home] == [9.1, 8.8, 8.4]
    assert [player["rating"] for player in away] == [9.1, 8.8, 8.4]
    assert diagnostics["rating_source"] == "bsd_rating"



def test_live_event_id_and_flat_team_fields_regression_contract():
    event = {
        "event_id": 213101,
        "home": "Liverpool FC",
        "away": "Leeds United",
        "home_team_id": 1,
        "away_team_id": 2,
        "status": "live",
    }
    parsed = _live_events_by_id({"results": [event]})
    assert parsed["213101"]["home_team_id"] == 1
    assert parsed["213101"]["away_team_id"] == 2


def test_player_stats_collection_supports_nested_home_away_groups():
    from match_helpers import collection
    payload = {
        "home": {"players": [{"player": {"name": "Home A"}, "rating": 8.1}]},
        "away": {"players": [{"player": {"name": "Away A"}, "rating": 7.9}]},
    }
    rows = collection(payload, ("player_stats", "players", "stats", "results", "data"))
    assert len(rows) == 2
    assert {row["_team_side"] for row in rows} == {"home", "away"}


def test_top_rated_players_accepts_missing_minutes_and_returns_top_three():
    from match_helpers import top_rated_players
    payload = {
        "home": [
            {"team_id": 10, "player": {"name": f"Home {i}"}, "rating": rating}
            for i, rating in enumerate([6.2, 9.1, 7.5, 8.3, 8.8])
        ],
        "away": [
            {"team_id": 20, "player": {"name": f"Away {i}"}, "rating": rating}
            for i, rating in enumerate([7.0, 8.6, 9.0, 7.8])
        ],
    }
    home, away, diagnostics = top_rated_players(payload, "Home FC", "Away FC", 10, 20)
    assert [p["rating"] for p in home] == [9.1, 8.8, 8.3]
    assert [p["rating"] for p in away] == [9.0, 8.6, 7.8]
    assert diagnostics["rated_home"] == 5
    assert diagnostics["rated_away"] == 4


def test_lineup_player_index_maps_provider_ids_to_team_names():
    from match_helpers import lineup_player_index
    payload = {"lineups": {
        "home": {
            "team_id": 101,
            "players": [
                {"id": 11, "name": "Home Player One"},
                {"id": 12, "name": "Home Player Two"},
            ],
            "substitutes": [{"id": 13, "name": "Home Substitute"}],
        },
        "away": {
            "team_id": 202,
            "players": [{"id": 21, "name": "Away Player One"}],
        },
    }}
    home_id, away_id, names = lineup_player_index(payload)
    assert (home_id, away_id) == (101, 202)
    assert names == {
        "11": "Home Player One",
        "12": "Home Player Two",
        "13": "Home Substitute",
        "21": "Away Player One",
    }


def test_top_rated_players_maps_flat_player_ids_using_lineup_index():
    from match_helpers import lineup_player_index, top_rated_players
    lineups = {"lineups": {
        "home": {"team_id": 101, "players": [
            {"id": 11, "name": "H1"}, {"id": 12, "name": "H2"}, {"id": 13, "name": "H3"},
        ]},
        "away": {"team_id": 202, "players": [
            {"id": 21, "name": "A1"}, {"id": 22, "name": "A2"}, {"id": 23, "name": "A3"},
        ]},
    }}
    home_id, away_id, names = lineup_player_index(lineups)
    rows = [
        {"team_id": 101, "player_id": 11, "rating": 8.1, "minutes": 90},
        {"team_id": 101, "player_id": 12, "rating": 9.2, "minutes": 90},
        {"team_id": 101, "player_id": 13, "rating": 8.8, "minutes": 90},
        {"team_id": 202, "player_id": 21, "rating": 8.5, "minutes": 90},
        {"team_id": 202, "player_id": 22, "rating": 9.0, "minutes": 90},
        {"team_id": 202, "player_id": 23, "rating": 8.7, "minutes": 90},
    ]
    home, away, diag = top_rated_players(rows, "Home", "Away", home_id, away_id, names)
    assert [p["name"] for p in home] == ["H2", "H3", "H1"]
    assert [p["name"] for p in away] == ["A2", "A3", "A1"]
    assert diag["rated_home"] == diag["rated_away"] == 3


def test_lineups_with_empty_benches_publish_only_inside_thirty_minutes():
    starters = [{"name": f"Player {i}"} for i in range(1, 12)]
    no_bench = {
        "lineup_status": "confirmed",
        "lineups": {
            "home": {"starting_xi": starters, "bench": []},
            "away": {"starting_xi": starters, "substitutes": []},
        },
    }
    assert not lineup_is_publishable(no_bench, allow_incomplete_bench=False)
    assert lineup_is_publishable(no_bench, allow_incomplete_bench=True)

    with_bench = {
        "lineup_status": "confirmed",
        "lineups": {
            "home": {"starting_xi": starters, "bench": [{"name": "Home Sub"}]},
            "away": {"starting_xi": starters, "substitutes": [{"name": "Away Sub"}]},
        },
    }
    assert lineup_is_publishable(with_bench, allow_incomplete_bench=False)


def test_event_level_coaches_are_forwarded_to_lineup_text():
    from match_helpers import lineup_text
    detail = {
        "home_coach": {"name": "Cristian Chivu"},
        "away_coach": {"name": "Ignazio Abate"},
    }
    home_meta = {"coach": detail["home_coach"]}
    away_meta = {"coach": detail["away_coach"]}
    payload = {
        "lineup_status": "confirmed",
        "lineups": {
            "home": {"starting_xi": [{"name": "Home Player"}]},
            "away": {"starting_xi": [{"name": "Away Player"}]},
        },
    }
    rendered = lineup_text(payload, "Inter", "Torino", home_meta, away_meta)
    assert "COACH: Cristian Chivu" in rendered
    assert "COACH: Ignazio Abate" in rendered






def test_goal_and_own_goal_rows_for_same_player_minute_are_one_incident():
    goal = {"id": 101, "type": "goal", "player_id": 734, "minute": 10, "added_time": 0, "is_home": False}
    own_goal = {"id": 102, "type": "own_goal", "player_id": 734, "minute": 10, "added_time": 0, "is_home": True}
    assert goal_identity(goal) == goal_identity(own_goal)
    assert preferred_goal_duplicate_indices([goal, own_goal]) == {0}


def test_goal_attribution_correction_edits_original_telegram_photo():
    with tempfile.TemporaryDirectory() as folder:
        state = RuntimeState(Path(folder) / "state.json")
        state.upsert_match({"id": 642951, "status": "live"}, "selected_club")
        with patch("live_bot.send_photo", return_value=555) as send, \
             patch("live_bot.edit_photo", return_value=555) as edit:
            assert deliver_goal_notification(
                state, "642951", "commentary:goal-1", "734|10|0",
                "goal|away|734|10|0", "goal", "away", b"first-photo",
                "⚽️ گل برای تاتنهام",
            )
            assert deliver_goal_notification(
                state, "642951", "commentary:own-goal-1", "734|10|0",
                "own_goal|home|734|10|0", "own_goal", "home", b"corrected-photo",
                "⚽️ گل برای هال سیتی",
            )
        send.assert_called_once()
        edit.assert_called_once_with(555, b"corrected-photo", "⚽️ گل برای هال سیتی")
        saved = state.get("642951")["goal_notifications"]["734|10|0"]
        assert saved["message_id"] == 555
        assert saved["kind"] == "own_goal"
        assert saved["side"] == "home"


def test_goal_correction_falls_back_to_new_message_only_after_telegram_rejects_edit():
    from telegram_sender import TelegramError
    with tempfile.TemporaryDirectory() as folder:
        state = RuntimeState(Path(folder) / "state.json")
        state.upsert_match({"id": 642951, "status": "live"}, "selected_club")
        with patch("live_bot.send_photo", side_effect=[555, 777]) as send, \
             patch("live_bot.edit_photo", side_effect=TelegramError("Telegram HTTP 400: message to edit not found")) as edit:
            deliver_goal_notification(
                state, "642951", "commentary:goal-1", "734|10|0",
                "goal|away|734|10|0", "goal", "away", b"first-photo", "first",
            )
            deliver_goal_notification(
                state, "642951", "commentary:own-goal-1", "734|10|0",
                "own_goal|home|734|10|0", "own_goal", "home", b"corrected-photo", "corrected",
            )
        assert send.call_count == 2
        edit.assert_called_once()
        assert state.get("642951")["goal_notifications"]["734|10|0"]["message_id"] == 777


if __name__ == "__main__":
    tests = [value for name, value in globals().items() if name.startswith("test_") and callable(value)]
    for case in tests:
        case()
    print(f"PASS: {len(tests)} live-state, BSD quota and event-status tests")
