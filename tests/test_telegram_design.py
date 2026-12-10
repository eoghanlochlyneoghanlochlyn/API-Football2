#!/usr/bin/env python3
"""Offline rendering and ranking tests for Hooshball Telegram cards."""
from io import BytesIO
from PIL import Image

from telegram_design import (
    _font, _rating_rows, goal_card, match_card, result_card,
    shape_rtl, stats_card, top_players_card,
)

assert shape_rtl("سلام فارسی") != "سلام فارسی", "Persian text was not shaped for RTL rendering"
assert "Noto" in _font(32).path, f"Expected Noto Arabic font, got {_font(32).path}"

players = [
    {"name": "بازیکن اول", "rating": 9.1},
    {"name": "بازیکن دوم", "rating": 8.7},
    {"name": "بازیکن سوم", "rating": 8.2},
    {"name": "بازیکن چهارم", "rating": 8.2},
    {"name": "بازیکن پنجم", "rating": 7.9},
]
selected = _rating_rows(players)
assert len(selected) == 4, f"Expected 4 players because two share third-place rating; got {len(selected)}"
assert [p["rank"] for p in selected] == [1, 2, 3, 3]

samples = [
    match_card("آرسنال", "رئال مادرید", "لیگ قهرمانان اروپا", "2026-12-09 20:00 UTC", "VS",
               "ترکیب رسمی\nآرسنال — 4-3-3\nدروازه‌بان، مدافع، هافبک، مهاجم\nرئال مادرید — 4-3-3"),
    goal_card("آرسنال", "رئال مادرید", "رئال مادرید", "وینیسیوس", "بلینگام", "67\u2032", "1 - 3"),
    result_card("آرسنال", "رئال مادرید", "لیگ قهرمانان اروپا", "2 - 4"),
    stats_card("آرسنال", "رئال مادرید", "آمار تیمی\nمالکیت توپ: 42% | 58%\nشوت: 11 | 17\nکرنر: 3 | 6"),
    top_players_card("آرسنال", "رئال مادرید", players[:4], players[1:]),
]
for index, data in enumerate(samples, 1):
    image = Image.open(BytesIO(data))
    assert image.format == "PNG"
    assert image.width == 1080
    assert image.height >= 850
    assert len(data) > 5000
    print(f"Image card {index}: {image.width}x{image.height}, {len(data)} bytes")
print("RTL shaping, Noto font, tied-third ranking, and all image-card tests passed.")
