from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from match_selection import (
    fixture_selection_reason, load_selection, resolve_event_stage_index,
    resolve_stage_index, mapping_diagnostics,
)


def fixture(home, away, league_id, stage=None, home_id=9001, away_id=9002, **extra):
    event = {
        "home_team": {"id": home_id, "name": home, "country_name": extra.get("home_country", "")},
        "away_team": {"id": away_id, "name": away, "country_name": extra.get("away_country", "")},
        "league": {"id": league_id, "name": "BSD competition"},
    }
    if stage:
        event["stage"] = stage
    return event


def sample_data():
    config, catalog = load_selection()
    mapping = {
        "teams": {
            "8634": {"bsd_id": 9901, "status": "MATCHED"},
        },
        "competitions": {
            "42": {"bsd_id": 700, "status": "MATCHED"},
            "525": {"bsd_id": 701, "status": "MATCHED"},
            "77": {"bsd_id": 702, "status": "MATCHED"},
            "10607": {"bsd_id": 703, "status": "MATCHED"},
            "10199": {"bsd_id": 704, "status": "MATCHED"},
            "9806": {"bsd_id": 705, "status": "MATCHED"},
            "44": {"bsd_id": 708, "status": "MATCHED"},
        },
    }
    stages = [
        {"stage": "league-phase", "stage_name": "League phase"},
        {"stage": "round-of-16", "stage_name": "Round of 16"},
        {"stage": "quarterfinals", "stage_name": "Quarter-finals"},
        {"stage": "semifinals", "stage_name": "Semi-finals"},
        {"stage": "final", "stage_name": "Final"},
    ]
    mapping["competition_team_filters"] = {
        "9806": {"status": "MATCHED", "team_ids": [31, 32], "groups": [{"group": "League A Group 1"}]}
    }
    return config, catalog, mapping, stages


def test_dynamic_stage_order_resolves_real_bsd_slugs():
    _, _, _, stages = sample_data()
    assert resolve_stage_index("round_of_16", stages) == 1
    assert resolve_stage_index("quarter_final", stages) == 2
    assert resolve_stage_index("semi_final", stages) == 3
    assert resolve_event_stage_index({"stage": "quarterfinals"}, stages) == 2




def test_dynamic_stage_order_matches_actual_bsd_unhyphenated_labels():
    stages = [
        {"stage": "group-stage", "stage_name": "Group stage"},
        {"stage": "quarterfinals", "stage_name": "Quarterfinals"},
        {"stage": "semifinals", "stage_name": "Semifinals"},
        {"stage": "final", "stage_name": "Final"},
    ]
    assert resolve_stage_index("quarter_final", stages) == 1
    assert resolve_stage_index("semi_final", stages) == 2

def test_selected_club_uses_mapped_bsd_team_id_and_overrides_stage():
    config, catalog, mapping, stages = sample_data()
    event = fixture("Barcelona", "Other FC", 999, stage="league-phase", home_id=9901)
    assert fixture_selection_reason(event, config, catalog, mapping, stages) == "selected_club"


def test_competition_from_mode_includes_threshold_and_later_stages():
    config, catalog, mapping, stages = sample_data()
    for stage, expected_index in [("round-of-16", 1), ("quarterfinals", 2),
                                  ("semifinals", 3), ("final", 4)]:
        event = fixture("Other FC", "Another FC", 700, stage=stage)
        actual = fixture_selection_reason(event, config, catalog, mapping, stages)
        assert actual == f"competition:42:stage:{expected_index}", (stage, actual)


def test_competition_from_mode_excludes_earlier_stages():
    config, catalog, mapping, stages = sample_data()
    assert fixture_selection_reason(fixture("Other FC", "Another FC", 700, "league-phase"), config, catalog, mapping, stages) is None


def test_unknown_stage_fails_closed_instead_of_guessing():
    config, catalog, mapping, stages = sample_data()
    assert fixture_selection_reason(fixture("Other FC", "Another FC", 700, "unknown-round"), config, catalog, mapping, stages) is None


def test_iran_country_exception_uses_team_country_not_competition_country():
    config, catalog, mapping, stages = sample_data()
    event = fixture("Persepolis", "Other FC", 701, "league-phase", home_country="IR")
    assert fixture_selection_reason(event, config, catalog, mapping, stages) == "competition:525:exception"




def test_country_exception_uses_verified_country_team_ids():
    config, catalog, mapping, stages = sample_data()
    mapping["extra_country_teams"] = {
        "525": {"status": "MATCHED", "team_ids": [9001, 9003]}
    }
    event = fixture("Iranian Club", "Other FC", 701, "league-phase")
    assert fixture_selection_reason(event, config, catalog, mapping, stages) == "competition:525:exception"



def test_country_exception_does_not_accept_national_team_ids():
    config, catalog, mapping, stages = sample_data()
    mapping["extra_country_teams"] = {
        "525": {"status": "NOT_FOUND", "team_ids": []}
    }
    event = fixture("Iran", "Other FC", 701, "league-phase", home_country="IR")
    assert fixture_selection_reason(event, config, catalog, mapping, stages) is None
    event = fixture("Iranian Club", "Other FC", 701, "league-phase", home_country="IR")
    assert fixture_selection_reason(event, config, catalog, mapping, stages) == "competition:525:exception"

def test_team_only_competition_checks_only_configured_national_teams():
    config, catalog, mapping, stages = sample_data()
    event = fixture("England", "Other National Team", 703, "qualification-round")
    assert fixture_selection_reason(event, config, catalog, mapping, stages) == "competition:10607:extra_team"
    event = fixture("Brazil", "Other National Team", 703, "qualification-round")
    assert fixture_selection_reason(event, config, catalog, mapping, stages) is None
    event = fixture("Brazil", "Other National Team", 704, "qualification-round")
    assert fixture_selection_reason(event, config, catalog, mapping, stages) == "competition:10199:extra_team"
    event = fixture("Other FC", "Another FC", 703, "qualification-round")
    assert fixture_selection_reason(event, config, catalog, mapping, stages) is None


def test_all_mode_selects_every_fixture_in_verified_competition():
    config, catalog, mapping, stages = sample_data()
    event = fixture("Other FC", "Another FC", 702, "group-stage")
    assert fixture_selection_reason(event, config, catalog, mapping, stages) == "competition:77:all"




def test_nations_league_a_filter_excludes_other_divisions():
    config, catalog, mapping, stages = sample_data()
    allowed = fixture("France", "Germany", 705, "group-stage", home_id=31, away_id=32)
    assert fixture_selection_reason(allowed, config, catalog, mapping, stages) == "competition:9806:all"
    other_division = fixture("France", "Romania", 705, "group-stage", home_id=31, away_id=33)
    assert fixture_selection_reason(other_division, config, catalog, mapping, stages) is None



def test_copa_america_uses_bsd_quarterfinal_as_knockout_start():
    config, catalog, mapping, stages = sample_data()
    mapping["competition_stage_thresholds"] = {
        "44": {"status": "RESOLVED", "source_intent": "round_of_16", "bsd_stage": "quarter_final"}
    }
    event = fixture("Other FC", "Another FC", 708, "quarterfinals")
    assert fixture_selection_reason(event, config, catalog, mapping, stages) == "competition:44:stage:2"

def test_unmapped_competitions_are_reported_until_verified():
    config, catalog, mapping, _ = sample_data()
    partial_mapping = {
        **mapping,
        "competitions": {k: v for k, v in mapping["competitions"].items() if k != "10199"},
    }
    diagnostics = mapping_diagnostics(config, catalog, partial_mapping)
    assert "10199" in diagnostics["unmapped_competitions"]
    assert "8650" in diagnostics["unmapped_teams"]






def test_flat_bsd_live_event_team_ids_select_liverpool_even_with_fc_suffix():
    config, catalog, mapping, stages = sample_data()
    mapping["teams"]["8650"] = {"bsd_id": 1, "status": "MATCHED"}
    # BSD's compact event shape stores names and stable IDs at the event root.
    event = {
        "event_id": 213101,
        "home": "Liverpool FC",
        "away": "Leeds United",
        "home_team_id": 1,
        "away_team_id": 2,
        "status": "live",
        "league_id": 1,
    }
    assert fixture_selection_reason(event, config, catalog, mapping, stages) == "selected_club"


def test_nested_and_flat_team_shapes_are_both_supported():
    config, catalog, mapping, stages = sample_data()
    mapping["teams"]["8650"] = {"bsd_id": 1, "status": "MATCHED"}
    nested = {
        "id": 10,
        "home_team": {"id": 1, "name": "Liverpool FC"},
        "away_team": {"id": 2, "name": "Leeds United"},
    }
    flat = {
        "id": 11,
        "home": "Liverpool",
        "away": "Leeds United",
        "home_team_id": 1,
        "away_team_id": 2,
    }
    assert fixture_selection_reason(nested, config, catalog, mapping, stages) == "selected_club"
    assert fixture_selection_reason(flat, config, catalog, mapping, stages) == "selected_club"


if __name__ == "__main__":
    tests = [value for name, value in globals().items() if name.startswith("test_") and callable(value)]
    for test_case in tests:
        test_case()
    print(f"PASS: {len(tests)} BSD-native selection tests")


def test_selected_club_name_cannot_override_a_conflicting_stable_bsd_team_id():
    config, catalog, mapping, stages = sample_data()
    # Barcelona's configured source ID maps to BSD team 9901. A different
    # BSD entity carrying the same display name must not be selected by name.
    event = fixture("Barcelona", "Other FC", 999, home_id=9557, away_id=9002)
    assert fixture_selection_reason(event, config, catalog, mapping, stages) is None


def test_selected_club_name_fallback_is_allowed_only_when_team_id_is_missing():
    config, catalog, mapping, stages = sample_data()
    event = {
        "home_team": {"name": "Barcelona"},
        "away_team": {"id": 9002, "name": "Other FC"},
        "league": {"id": 999, "name": "Unknown"},
    }
    assert fixture_selection_reason(event, config, catalog, mapping, stages) == "selected_club"
