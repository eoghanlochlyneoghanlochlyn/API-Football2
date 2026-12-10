#!/usr/bin/env python3
"""Offline rendering and ranking tests for Hooshball Telegram cards."""
from io import BytesIO
from PIL import Image, ImageDraw, ImageFont, features
from fontTools.ttLib import TTFont

from telegram_design import (
    _font, _rating_rows, goal_card, match_card, result_card,
    stats_card, top_players_card,
)

assert features.check_feature("raqm"), "Pillow must include libraqm for native Persian shaping"
font = _font(32)
assert "Noto" in font.path, f"Expected Noto Arabic font, got {font.path}"

# A font-family name is not proof of Persian coverage. Inspect the actual
# character map so missing glyphs cannot silently become tofu squares.
coverage_text = "سلام فارسی گزارش مسابقه آرسنال رئال مادرید ترکیب بازیکنان گل پایان نتیجه آمار برترین بازیکنان"
cmap = TTFont(font.path, lazy=True).getBestCmap()
missing = sorted({char for char in coverage_text if not char.isspace() and ord(char) not in cmap})
assert not missing, f"Selected font lacks Persian glyphs: {missing!r}"

probe = Image.new("RGB", (900, 120), "#19282A")
probe_draw = ImageDraw.Draw(probe)
probe_draw.text(
    (880, 60), coverage_text, font=font, fill="#F4F7F5",
    anchor="rm", direction="rtl", language="fa",
)
assert probe.getbbox() is not None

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
