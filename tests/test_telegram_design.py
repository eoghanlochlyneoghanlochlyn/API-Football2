#!/usr/bin/env python3
"""Offline smoke tests for the Hooshball Telegram image cards."""
from telegram_design import goal_card, match_card, result_card, stats_card
from PIL import Image
from io import BytesIO

samples = [
    match_card("آرسنال", "رئال مادرید", "لیگ قهرمانان اروپا", "2026-12-09 20:00 UTC", "VS",
               "ترکیب رسمی\nآرسنال — 4-3-3\nدروازه‌بان، مدافع، هافبک، مهاجم\nرئال مادرید — 4-3-3"),
    goal_card("آرسنال", "رئال مادرید", "رئال مادرید", "وینیسیوس", "بلینگام", "67\u2032", "1 - 3"),\n    result_card("آرسنال", "رئال مادرید", "لیگ قهرمانان اروپا", "2 - 4"),
    stats_card("آرسنال", "رئال مادرید", "آمار تیمی\nمالکیت توپ: 42% | 58%\nشوت: 11 | 17\nکرنر: 3 | 6"),
]
for index, data in enumerate(samples, 1):
    image = Image.open(BytesIO(data))
    assert image.format == "PNG"
    assert image.width == 1080
    assert image.height >= 850
    assert len(data) > 5000
    print(f"Image card {index}: {image.width}x{image.height}, {len(data)} bytes")
print("All image-card smoke tests passed.")
