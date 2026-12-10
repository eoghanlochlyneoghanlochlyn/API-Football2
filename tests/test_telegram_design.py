#!/usr/bin/env python3
"""Offline English LTR rendering and ranking tests for Hooshball Telegram cards."""
from io import BytesIO
from PIL import Image

from telegram_design import (
    _font, _rating_rows, _parse_stats, goal_card, match_card, result_card,
    stats_card, top_players_card,
)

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
