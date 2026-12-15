#!/usr/bin/env python3
"""Offline English LTR rendering and ranking tests for Hooshball Telegram cards."""
from io import BytesIO
from pathlib import Path
import sys
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from PIL import Image

from hooshball_telegram_design import (
    _font, _rating_rows, _parse_stats, _portrait, _iran_kickoff, _team_sheet_data, BRAND_LOGO_PATH, goal_card, match_card, result_card,
    stats_card, top_players_card,
)
from telegram_sender import channel_post
from match_helpers import lineup_text, fmt_minute_caption
from hooshball_name_translations import translate_team, translate_competition, translate_country

assert BRAND_LOGO_PATH.is_file(), f"Missing Hooshball logo asset: {BRAND_LOGO_PATH}"
assert _iran_kickoff("2026-12-09T20:00:00Z").strftime("%H:%M") == "23:30"
assert _iran_kickoff("2026-12-09 20:00:00 UTC").strftime("%H:%M") == "23:30"
assert translate_team("Arsenal") == "آرسنال"
assert translate_team("Liverpool") == "لیورپول"
assert translate_competition("UEFA Champions League") == "لیگ قهرمانان اروپا"
assert translate_competition("EFL Cup", 40) == "جام اتحادیه انگلیس"
assert translate_competition("Copa del Rey", 41) == "جام حذفی اسپانیا"
assert translate_competition("", 40) == "جام اتحادیه انگلیس"
assert translate_competition("", 41) == "جام حذفی اسپانیا"
assert translate_competition("", 999999) == "رقابت نامشخص"
from hooshball_name_translations import competition_name
assert competition_name({}, 40) == "Carabao Cup"
assert competition_name({}, 41) == "Copa del Rey"
assert translate_country("England") == "انگلیس"
assert translate_country("Europe") == "اروپا"
assert translate_country({"name_en": "Spain"}) == "اسپانیا"
assert fmt_minute_caption({"minute": 45}) == "45"
assert fmt_minute_caption({"minute": 90, "added_time": 3}) == "90+3"

sample_lineup = "\n".join([
    "Lineup status: confirmed",
    "Arsenal — 4-3-3",
    "Raya, White, Saliba, Gabriel, Timber, Rice, Odegaard, Zubimendi, Saka, Gyokeres, Martinelli",
    "SUBSTITUTES: Kepa, Mosquera, Hincapie",
    "COACH: Mikel Arteta",
    "Real Madrid — 4-3-3",
    "Courtois, Valverde, Militao, Huijsen, Carreras, Tchouameni, Bellingham, Guler, Rodrygo, Mbappe, Vinicius",
])
parsed_sheets = _team_sheet_data(sample_lineup, "Arsenal", "Real Madrid")
assert len(parsed_sheets["Arsenal"]["starters"]) == 11
assert parsed_sheets["Arsenal"]["subs"] == ["Kepa", "Mosquera", "Hincapie"]
assert parsed_sheets["Arsenal"]["coach"] == "Mikel Arteta"
assert len(parsed_sheets["Real Madrid"]["starters"]) == 11

font = _font(32)
assert "DejaVuSans" in font.path, f"Expected DejaVu Sans font, got {font.path}"

players = [
    {"name": "Player One", "rating": 9.1},
    {"name": "Player Two", "rating": 8.7},
    {"name": "Player Three", "rating": 8.2},
    {"name": "Player Four", "rating": 8.2},
    {"name": "Player Five", "rating": 7.9},
]
selected = _rating_rows(players)
assert len(selected) == 4, f"Expected 4 players because two share third-place rating; got {len(selected)}"
assert [p["rank"] for p in selected] == [1, 2, 3, 3]

# A wide photo must remain fully visible in a portrait-shaped card slot.
portrait_source = Image.new("RGB", (240, 120), "navy")
for x in range(30):
    for y in range(120):
        portrait_source.putpixel((x, y), (255, 0, 0))
        portrait_source.putpixel((239 - x, y), (0, 255, 0))
portrait_bytes = BytesIO()
portrait_source.save(portrait_bytes, format="PNG")
portrait_canvas = Image.new("RGB", (160, 220), "white")
_portrait(portrait_canvas, portrait_bytes.getvalue(), (20, 20, 140, 200))
assert portrait_canvas.getpixel((25, 110)) == (255, 0, 0), "Left side of the source photo was cropped"
assert portrait_canvas.getpixel((135, 110)) == (0, 255, 0), "Right side of the source photo was cropped"
parsed_stats = _parse_stats("Possession: 42% | 58%\nShots: 11 | 17\nCorners: 3 | 6")
assert len(parsed_stats) == 3, f"Expected 3 parsed stat rows, got {len(parsed_stats)}"

samples = [
    match_card("Arsenal", "Real Madrid", "UEFA Champions League", "2026-12-09 20:00 UTC", "VS",
               "Lineup status: confirmed\nArsenal — 4-3-3\nGoalkeeper, Defender, Midfielder, Forward\nReal Madrid — 4-3-3"),
    goal_card("Arsenal", "Real Madrid", "Real Madrid", "Vinicius Jr", "Jude Bellingham", "67′", "1 - 3"),
    result_card("Arsenal", "Real Madrid", "UEFA Champions League", "2 - 4"),
    stats_card("Arsenal", "Real Madrid", "TEAM STATISTICS\nPossession: 42% | 58%\nShots: 11 | 17\nCorners: 3 | 6"),
    top_players_card("Arsenal", "Real Madrid", players[:4], players[1:]),
]
for index, data in enumerate(samples, 1):
    image = Image.open(BytesIO(data))
    assert image.format == "PNG"
    assert image.width == 1080
    assert image.height >= 850
    assert len(data) > 5000
    print(f"Image card {index}: {image.width}x{image.height}, {len(data)} bytes")
print("English LTR rendering, DejaVu font, tied-third ranking, and all image-card tests passed.")


# Captions must retain both teams, Iran-local kickoff time, coach names, and channel footer.
coach_payload = {
    "lineup_status": "confirmed",
    "lineups": {
        "home": {"starting_xi": [{"name": "Player A"}], "bench": [{"name": "Sub A"}]},
        "away": {"starting_xi": [{"name": "Player B"}], "bench": [{"name": "Sub B"}]},
    },
}
coach_text = lineup_text(coach_payload, "Arsenal", "Real Madrid",
                         {"manager": {"name": "Mikel Arteta"}},
                         {"head_coach": {"name": "Xabi Alonso"}})
assert "COACH: Mikel Arteta" in coach_text
assert "COACH: Xabi Alonso" in coach_text

# BSD may return coaching staff in a side-keyed collection rather than inside
# each lineup sheet; nested manager metadata must also be recognized.
coach_collection_text = lineup_text(
    {"lineup_status": "confirmed",
     "lineups": {
         "home": {"starting_xi": [{"name": "Player A"}],
                  "bench": [{"name": "Sub A"}]},
         "away": {"starting_xi": [{"name": "Player B"}],
                  "bench": [{"name": "Sub B"}]},
         "coaches": {
             "home": {"manager_info": {"full_name": "Mikel Arteta"}},
             "away": {"head_coach": {"name": "Xabi Alonso"}},
         },
     }},
    "Arsenal", "Real Madrid")
assert "COACH: Mikel Arteta" in coach_collection_text
assert "COACH: Xabi Alonso" in coach_collection_text
assert channel_post("🏟 Arsenal vs Real Madrid").endswith("🧠⚽️ @Hooshball")
assert channel_post("post\n\n🧠⚽️ @Hooshball").count("@Hooshball") == 1
assert "T.me/Hooshball" in open(ROOT / "src" / "hooshball_telegram_design.py", encoding="utf-8").read()


from goal_adjudication import adjudicate_goals, disallowed_goal_decisions

_goal_rows = [
    {"type": "goal", "player_id": 77, "player": {"id": 77, "name": "A. Striker"},
     "is_home": False, "minute": 64, "period_second": 3840},
    {"type": "goal", "player_id": 77, "player": {"id": 77, "name": "A. Striker"},
     "is_home": False, "minute": 81, "period_second": 4860},
    {"type": "goal", "player_id": 88, "player": {"id": 88, "name": "B. Forward"},
     "is_home": True, "minute": 70, "period_second": 4200},
]
_var_rows = [
    {"type": "varDecision", "decision": "goalNotAwarded", "confirmed": False,
     "player": "A. Striker", "player_id": 77, "is_home": False, "minute": 65},
    {"type": "varDecision", "decision": "goalNotAwarded", "confirmed": True,
     "player": "B. Forward", "player_id": 88, "is_home": True, "minute": 70},
    {"type": "varDecision", "decision": "review", "confirmed": False,
     "player": "B. Forward", "player_id": 88, "is_home": True, "minute": 70},
]
_valid_goals, _cancelled = adjudicate_goals(_goal_rows, _var_rows)
assert len(disallowed_goal_decisions(_var_rows)) == 1
assert [g["minute"] for g in _valid_goals] == [81, 70]
assert len(_cancelled) == 1 and _cancelled[0][0]["minute"] == 64
print("BSD VAR goal-adjudication tests passed.")


_ambiguous_goals = [
    {"type": "goal", "player_id": 99, "player": {"id": 99, "name": "Same Player"},
     "is_home": True, "minute": 50},
    {"type": "goal", "player_id": 99, "player": {"id": 99, "name": "Same Player"},
     "is_home": True, "minute": 50},
]
_ambiguous_var = [
    {"type": "varDecision", "decision": "goalNotAwarded", "confirmed": False,
     "player_id": 99, "is_home": True, "minute": 50},
]
_still_valid, _unmatched_decisions = adjudicate_goals(_ambiguous_goals, _ambiguous_var)
assert len(_still_valid) == 2 and not _unmatched_decisions


# Starting XI rows use each player's actual shirt number; substitutes remain names only.
_numbered_lineup = lineup_text(
    {"lineups": {
        "home": {
            "starting_xi": [
                {"name": "Goalkeeper", "shirt_number": 1},
                {"name": "Defender", "player": {"name": "Defender"}, "number": 22},
            ],
            "bench": [{"name": "Substitute", "shirt_number": 99}],
        },
        "away": {
            "starting_xi": [{"player": {"name": "Forward", "shirt_number": 9}}],
            "bench": [{"name": "Away Sub", "number": 18}],
        },
    }},
    "Arsenal", "Real Madrid")
_numbered_sheets = _team_sheet_data(_numbered_lineup, "Arsenal", "Real Madrid")
assert _numbered_sheets["Arsenal"]["starters"] == ["1  Goalkeeper", "22  Defender"]
assert _numbered_sheets["Arsenal"]["subs"] == ["Substitute"]
assert _numbered_sheets["Real Madrid"]["starters"] == ["9  Forward"]
assert _numbered_sheets["Real Madrid"]["subs"] == ["Away Sub"]
