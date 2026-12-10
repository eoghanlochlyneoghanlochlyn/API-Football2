#!/usr/bin/env python3
"""Modern Persian RTL image cards for Hooshball Telegram."""
from __future__ import annotations

import io
import re
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, features

W = 1080
BG = "#101A1C"
PANEL = "#19282A"
GREEN = "#25A879"
WHITE = "#F4F7F5"
MUTED = "#A9B9B3"
GOLD = "#E8BD62"
RED = "#E14D55"


def _font(size: int, bold: bool = False):
    """Load a Persian-capable font with Pillow's native OpenType shaping engine."""
    if not features.check_feature("raqm"):
        raise RuntimeError(
            "Pillow was built without libraqm; Persian text cannot be shaped safely. "
            "Install a Pillow build with RAQM support."
        )

    names = (
        ("NotoNaskhArabic-Bold.ttf", "NotoSansArabic-Bold.ttf")
        if bold else
        ("NotoNaskhArabic-Regular.ttf", "NotoSansArabic-Regular.ttf")
    )
    roots = (
        Path("/usr/share/fonts/truetype/noto"),
        Path("/usr/local/share/fonts"),
    )
    for root in roots:
        for name in names:
            path = root / name
            if path.is_file():
                return ImageFont.truetype(
                    str(path), size, layout_engine=ImageFont.Layout.RAQM
                )
    for root in roots:
        if root.exists():
            for name in names:
                matches = list(root.rglob(name))
                if matches:
                    return ImageFont.truetype(
                        str(matches[0]), size, layout_engine=ImageFont.Layout.RAQM
                    )
    raise RuntimeError(
        "No Noto Arabic font found. Install fonts-noto-core before rendering."
    )


def _canvas(height: int):
    image = Image.new("RGB", (W, height), BG)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((36, 34, W - 36, height - 34), radius=34, fill=PANEL, outline="#29413B", width=2)
    draw.rounded_rectangle((36, 34, W - 36, 48), radius=7, fill=GREEN)
    return image, draw


def _text(draw, xy, value, size=34, fill=WHITE, bold=False, anchor="ra"):
    # Pass logical Unicode text to libraqm. It performs shaping, ligatures and
    # bidirectional ordering using the font's OpenType tables; pre-shaping with
    # Arabic Presentation Forms can produce missing-glyph squares in Noto fonts.
    draw.text(
        xy,
        str(value),
        font=_font(size, bold),
        fill=fill,
        anchor=anchor,
        direction="rtl",
        language="fa",
    )


def _footer(draw, y):
    draw.line((84, y, W - 84, y), fill="#35504A", width=2)
    _text(draw, (W - 84, y + 52), "هوش‌بال  |  T.me/Hooshball", 24, MUTED, True)


def _clean(value: str) -> str:
    return re.sub(r"<[^>]+>", "", str(value)).replace("&amp;", "&").strip()


def _wrapped_lines(value: str, width: int = 43):
    result = []
    for line in _clean(value).splitlines():
        if not line:
            result.append("")
        else:
            result.extend(textwrap.wrap(line, width=width, break_long_words=True) or [""])
    return result


def _save(image):
    out = io.BytesIO()
    image.save(out, format="PNG", optimize=True)
    return out.getvalue()


def match_card(home: str, away: str, competition: str, kickoff: str, score: str, lineup: str) -> bytes:
    lines = _wrapped_lines(lineup, 43)
    height = max(1480, 1050 + len(lines) * 46)
    image, draw = _canvas(height)
    _text(draw, (W - 88, 112), "گزارش مسابقه", 34, GREEN, True)
    _text(draw, (W - 88, 190), competition, 29, MUTED)
    _text(draw, (W // 2, 310), home, 43, WHITE, True, "mm")
    _text(draw, (W // 2, 385), "در برابر", 24, MUTED, False, "mm")
    _text(draw, (W // 2, 465), away, 43, WHITE, True, "mm")
    draw.rounded_rectangle((110, 520, W - 110, 650), radius=24, fill="#10201D", outline=GREEN, width=2)
    _text(draw, (W // 2, 585), score, 58, WHITE, True, "mm")
    _text(draw, (W - 90, 710), kickoff, 25, MUTED)
    draw.line((88, 770, W - 88, 770), fill="#35504A", width=2)
    _text(draw, (W - 90, 825), "ترکیب و اطلاعات مسابقه", 32, GREEN, True)
    y = 890
    for line in lines:
        if line.startswith("ترکیب") or line.startswith("ذخیره") or line.startswith(home) or line.startswith(away):
            _text(draw, (W - 92, y), line, 25, GREEN if "ترکیب" in line or "ذخیره" in line else WHITE, True)
        else:
            _text(draw, (W - 92, y), line, 23, MUTED)
        y += 46
    _footer(draw, height - 120)
    return _save(image)


def goal_card(home: str, away: str, team: str, player: str, assist: str, minute: str, score: str) -> bytes:
    image, draw = _canvas(900)
    _text(draw, (W - 88, 125), "گل مسابقه", 38, GREEN, True)
    _text(draw, (W - 90, 225), minute, 34, MUTED, True)
    _text(draw, (W // 2, 360), "⚽", 82, GREEN, True, "mm")
    _text(draw, (W // 2, 470), player or "گلزن نامشخص", 46, WHITE, True, "mm")
    if assist:
        _text(draw, (W // 2, 545), f"پاس گل: {assist}", 27, MUTED, False, "mm")
    _text(draw, (W // 2, 640), team, 31, GREEN, True, "mm")
    draw.rounded_rectangle((110, 690, W - 110, 790), radius=22, fill="#10201D", outline=GREEN, width=2)
    _text(draw, (W // 2, 740), f"{home}  {score}  {away}", 29, WHITE, True, "mm")
    _footer(draw, 820)
    return _save(image)


def result_card(home: str, away: str, competition: str, score: str) -> bytes:
    image, draw = _canvas(900)
    _text(draw, (W - 88, 130), "پایان مسابقه", 36, GREEN, True)
    _text(draw, (W // 2, 270), competition, 28, MUTED, False, "mm")
    _text(draw, (W // 2, 390), home, 42, WHITE, True, "mm")
    _text(draw, (W // 2, 475), score, 76, GREEN, True, "mm")
    _text(draw, (W // 2, 560), away, 42, WHITE, True, "mm")
    _text(draw, (W // 2, 680), "نتیجه نهایی", 27, MUTED, False, "mm")
    _footer(draw, 760)
    return _save(image)


def stats_card(home: str, away: str, stats_message: str) -> bytes:
    lines = _wrapped_lines(stats_message, 48)
    height = max(1000, 420 + len(lines) * 55)
    image, draw = _canvas(height)
    _text(draw, (W - 88, 125), "آمار مسابقه", 38, GREEN, True)
    _text(draw, (W - 90, 205), f"{home}  |  {away}", 25, MUTED)
    y = 300
    for line in lines:
        _text(draw, (W - 92, y), line, 27, WHITE if ":" in line else MUTED, ":" in line)
        y += 52
    _footer(draw, height - 120)
    return _save(image)


def _rating_rows(players: list[dict], cutoff: float | None = None):
    ordered = sorted(players, key=lambda p: (-p["rating"], p["name"]))
    if cutoff is None and len(ordered) > 3:
        cutoff = ordered[2]["rating"]
    if cutoff is not None:
        ordered = [p for p in ordered if p["rating"] >= cutoff - 1e-6]
    result = []
    for player in ordered:
        rank = 1 + sum(1 for other in ordered if other["rating"] > player["rating"] + 1e-6)
        result.append({**player, "rank": rank})
    return result


def top_players_card(home: str, away: str, home_players: list[dict], away_players: list[dict]) -> bytes:
    home_rows = _rating_rows(home_players)
    away_rows = _rating_rows(away_players)
    total_rows = len(home_rows) + len(away_rows)
    height = max(1020, 520 + total_rows * 92 + 190)
    image, draw = _canvas(height)
    _text(draw, (W - 88, 120), "برترین بازیکنان مسابقه", 38, GREEN, True)
    _text(draw, (W - 90, 190), "بر اساس امتیاز ثبت‌شده در آمار مسابقه", 24, MUTED)
    y = 270
    for team_name, rows in ((home, home_rows), (away, away_rows)):
        draw.rounded_rectangle((78, y, W - 78, y + 72), radius=18, fill="#10201D", outline="#35504A", width=1)
        _text(draw, (W - 105, y + 36), team_name, 30, GREEN, True, "rm")
        y += 98
        if not rows:
            _text(draw, (W - 110, y + 20), "امتیاز بازیکنان در داده‌های دریافتی موجود نبود.", 23, MUTED)
            y += 76
            continue
        for player in rows:
            rank = player["rank"]
            draw.rounded_rectangle((92, y, W - 92, y + 76), radius=16, fill="#203336")
            _text(draw, (W - 135, y + 38), player["name"], 26, WHITE, True, "rm")
            _text(draw, (120, y + 38), f"رتبه {rank}", 21, GREEN, True, "lm")
            _text(draw, (285, y + 38), f'{player["rating"]:.2f}', 30, GOLD, True, "lm")
            y += 88
        y += 20
    _footer(draw, height - 112)
    return _save(image)
