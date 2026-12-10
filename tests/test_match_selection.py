from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from match_selection import fixture_selection_reason, load_selection, unmapped_competitions


def selected(home, away, league, **extra):
    config, catalog = load_selection()
    event = {
        "home_team": {"name": home, "country": extra.get("home_country", "")},
        "away_team": {"name": away, "country": extra.get("away_country", "")},
        "league": {"name": league, "country": extra.get("league_country", "")},
        **{k: v for k, v in extra.items() if k not in {"home_country", "away_country", "league_country"}},
    }
    return fixture_selection_reason(event, config, catalog)


def test_selected_club_overrides_competition_and_stage():
    reason = selected("Barcelona", "Borussia Dortmund", "Unconfigured Friendly")
    assert reason == "selected_club"


def test_all_mode_selects_every_fixture_in_competition():
    reason = selected("Other FC", "Another FC", "World Cup")
    assert reason == "competition:77:all"


def test_from_mode_includes_threshold_and_later_stages():
    assert selected("Other FC", "Another FC", "Champions League", stage="round_of_16") == "competition:42:stage:round_of_16"
    assert selected("Other FC", "Another FC", "Champions League", stage="quarter_final") == "competition:42:stage:quarter_final"
    assert selected("Other FC", "Another FC", "Champions League", stage="final") == "competition:42:stage:final"


def test_from_mode_excludes_earlier_stages():
    assert selected("Other FC", "Another FC", "Champions League", stage="league_phase") is None
    assert selected("Other FC", "Another FC", "Champions League", stage="group_stage") is None


def test_extra_teams_exception_selects_before_stage_threshold():
    assert selected("Brazil", "Other National Team", "Copa América", stage="group_stage") == "competition:44:exception"


def test_extra_country_exception_selects_iranian_club():
    reason = selected(
        "Persepolis", "Other FC", "AFC Champions League Elite",
        home_country="Iran", stage="group_stage",
    )
    assert reason == "competition:525:exception"


def test_team_only_competition_requires_extra_team():
    assert selected("Brazil", "Other National Team", "World Cup Qualifiers South America") is None
    assert selected("Brazil", "Argentina", "World Cup Qualifiers South America") is None


def test_unmapped_source_competitions_are_explicit():
    config, catalog = load_selection()
    missing = unmapped_competitions(config, catalog)
    assert "10607" in missing and "10199" in missing


if __name__ == "__main__":
    tests = [value for name, value in globals().items() if name.startswith("test_") and callable(value)]
    for test_case in tests:
        test_case()
    print(f"PASS: {len(tests)} match-selection tests")
