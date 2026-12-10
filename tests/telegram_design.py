#!/usr/bin/env python3
"""Modern English LTR image cards for Hooshball Telegram."""
from __future__ import annotations

import io
import re
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageOps

W = 1080
BG = "#101A1C"
PANEL = "#19282A"
GREEN = "#25A879"
WHITE = "#F4F7F5"
MUTED = "#A9B9B3"
GOLD = "#E8BD62"
RED = "#E14D55"


def _font(size: int, bold: bool = False):
    """Load a Latin-capable font; English cards do not need Arabic shaping."""
    names = ("DejaVuSans-Bold.ttf",) if bold else ("DejaVuSans.ttf",)
    roots = (
        Path("/usr/share/fonts/truetype/dejavu"),
        Path("/usr/local/share/fonts"),
    )
    for root in roots:
        for name in names:
            path = root / name
            if path.is_file():
                return ImageFont.truetype(str(path), size)
    for root in roots:
        if root.exists():
            for name in names:
                matches = list(root.rglob(name))
                if matches:
                    return ImageFont.truetype(str(matches[0]), size)
    raise RuntimeError("DejaVu Sans font not found; install fonts-dejavu-core")



def _gradient(size, top="#101A24", bottom="#1C3435"):
    width, height = size
    top_rgb = tuple(int(top[i:i+2], 16) for i in (1, 3, 5))
    bottom_rgb = tuple(int(bottom[i:i+2], 16) for i in (1, 3, 5))
    strip = Image.new("RGB", (1, height))
    strip.putdata([
        tuple(int(top_rgb[k] * (1 - y / max(1, height - 1)) + bottom_rgb[k] * (y / max(1, height - 1))) for k in range(3))
        for y in range(height)
    ])
    image = strip.resize(size, Image.Resampling.BILINEAR)
    return image


def _premium_canvas(height: int):
    image = _gradient((W, height))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, W, 13), fill=GREEN)
    draw.polygon([(760, 0), (W, 0), (W, 430), (970, 330)], fill="#142B2D")
    draw.ellipse((760, 90, 1320, 650), outline="#25413D", width=5)
    draw.ellipse((-300, height - 520, 360, height + 140), outline="#203A38", width=5)
    draw.rounded_rectangle((34, 30, W - 34, height - 30), radius=34, outline="#34514B", width=2)
    return image, ImageDraw.Draw(image)


def _paste_badge(image, raw, center, size=132):
    if not raw:
        return
    try:
        badge = Image.open(io.BytesIO(raw)).convert("RGBA")
        badge.thumbnail((size, size), Image.Resampling.LANCZOS)
        x, y = center
        shadow = Image.new("RGBA", (size + 24, size + 24), (0, 0, 0, 0))
        sd = ImageDraw.Draw(shadow)
        sd.ellipse((3, 3, size + 21, size + 21), fill=(0, 0, 0, 105))
        shadow = shadow.filter(ImageFilter.GaussianBlur(8))
        image.paste(shadow, (x - size // 2 - 12, y - size // 2 - 12), shadow)
        image.paste(badge, (x - badge.width // 2, y - badge.height // 2), badge)
    except Exception:
        return


def _paste_portrait(image, raw, box, radius=28):
    if not raw:
        return
    try:
        portrait = Image.open(io.BytesIO(raw)).convert("RGBA")
        portrait = ImageOps.fit(portrait, (box[2] - box[0], box[3] - box[1]), method=Image.Resampling.LANCZOS)
        mask = Image.new("L", portrait.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, portrait.width, portrait.height), radius=radius, fill=255)
        image.paste(portrait, (box[0], box[1]), mask)
    except Exception:
        return

def _canvas(height: int):
    image = Image.new("RGB", (W, height), BG)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((36, 34, W - 36, height - 34), radius=34, fill=PANEL, outline="#29413B", width=2)
    draw.rounded_rectangle((36, 34, W - 36, 48), radius=7, fill=GREEN)
    return image, draw


def _text(draw, xy, value, size=34, fill=WHITE, bold=False, anchor="ra"):
    # English-only cards use Pillow's normal left-to-right text layout.
    draw.text(xy, str(value), font=_font(size, bold), fill=fill, anchor=anchor)


def _footer(draw, y):
    draw.line((84, y, W - 84, y), fill="#35504A", width=2)
    _text(draw, (W - 84, y + 52), "HOOSHBALL  |  T.ME/HOOSHBALL", 24, MUTED, True)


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


def match_card(home: str, away: str, competition: str, kickoff: str, score: str, lineup: str, home_logo=None, away_logo=None, league_logo=None) -> bytes:
    lines = _wrapped_lines(lineup, 43)
    height = max(1480, 1050 + len(lines) * 46)
    image, draw = _premium_canvas(height)
    _paste_badge(image, home_logo, (250, 375), 145)
    _paste_badge(image, away_logo, (830, 375), 145)
    _paste_badge(image, league_logo, (W // 2, 235), 68)
    draw = ImageDraw.Draw(image)
    _text(draw, (W - 88, 112), "MATCHDAY / OFFICIAL LINEUPS", 34, GREEN, True)
    _text(draw, (W - 88, 190), competition, 29, MUTED)
    _text(draw, (W // 2, 310), home, 43, WHITE, True, "mm")
    _text(draw, (W // 2, 385), "VS", 24, MUTED, False, "mm")
    _text(draw, (W // 2, 465), away, 43, WHITE, True, "mm")
    draw.rounded_rectangle((110, 520, W - 110, 650), radius=24, fill="#10201D", outline=GREEN, width=2)
    _text(draw, (W // 2, 585), score, 58, WHITE, True, "mm")
    _text(draw, (W - 90, 710), kickoff, 25, MUTED)
    draw.line((88, 770, W - 88, 770), fill="#35504A", width=2)
    _text(draw, (W - 90, 825), "LINEUPS & MATCH DETAILS", 32, GREEN, True)
    y = 890
    for line in lines:
        if line.startswith("LINEUP") or line.startswith("SUBSTITUTES") or line.startswith(home) or line.startswith(away):
            _text(draw, (W - 92, y), line, 25, GREEN if line.startswith("LINEUP") or line.startswith("SUBSTITUTES") else WHITE, True)
        else:
            _text(draw, (W - 92, y), line, 23, MUTED)
        y += 46
    _footer(draw, height - 120)
    return _save(image)


def goal_card(home: str, away: str, team: str, player: str, assist: str, minute: str, score: str, home_logo=None, away_logo=None, player_photo=None) -> bytes:
    image, draw = _premium_canvas(960)
    _paste_badge(image, home_logo, (170, 735), 92)
    _paste_badge(image, away_logo, (910, 735), 92)
    _paste_portrait(image, player_photo, (340, 250, 740, 650))
    draw = ImageDraw.Draw(image)
    _text(draw, (W - 88, 125), "THE MOMENT / GOAL", 38, GREEN, True)
    _text(draw, (W - 90, 225), minute, 34, MUTED, True)
    _text(draw, (W // 2, 360), "⚽", 82, GREEN, True, "mm")
    _text(draw, (W // 2, 470), player or "Unknown scorer", 46, WHITE, True, "mm")
    if assist:
        _text(draw, (W // 2, 545), f"Assist: {assist}", 27, MUTED, False, "mm")
    _text(draw, (W // 2, 640), team, 31, GREEN, True, "mm")
    draw.rounded_rectangle((110, 690, W - 110, 790), radius=22, fill="#10201D", outline=GREEN, width=2)
    _text(draw, (W // 2, 740), f"{home}  {score}  {away}", 29, WHITE, True, "mm")
    _footer(draw, 820)
    return _save(image)


def result_card(home: str, away: str, competition: str, score: str, home_logo=None, away_logo=None, league_logo=None) -> bytes:
    image, draw = _premium_canvas(900)
    _paste_badge(image, home_logo, (245, 440), 160)
    _paste_badge(image, away_logo, (835, 440), 160)
    _paste_badge(image, league_logo, (W // 2, 250), 76)
    draw = ImageDraw.Draw(image)
    _text(draw, (W - 88, 130), "90 MINUTES / FULL TIME", 36, GREEN, True)
    _text(draw, (W // 2, 270), competition, 28, MUTED, False, "mm")
    _text(draw, (W // 2, 390), home, 42, WHITE, True, "mm")
    _text(draw, (W // 2, 475), score, 76, GREEN, True, "mm")
    _text(draw, (W // 2, 560), away, 42, WHITE, True, "mm")
    _text(draw, (W // 2, 680), "FINAL SCORE", 27, MUTED, False, "mm")
    _footer(draw, 760)
    return _save(image)


def stats_card(home: str, away: str, stats_message: str, home_logo=None, away_logo=None) -> bytes:
    lines = _wrapped_lines(stats_message, 48)
    height = max(1000, 420 + len(lines) * 55)
    image, draw = _premium_canvas(height)
    _paste_badge(image, home_logo, (170, 205), 86)
    _paste_badge(image, away_logo, (910, 205), 86)
    draw = ImageDraw.Draw(image)
    _text(draw, (W - 88, 125), "THE NUMBERS / MATCH STATISTICS", 38, GREEN, True)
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


def top_players_card(home: str, away: str, home_players: list[dict], away_players: list[dict], home_logo=None, away_logo=None, player_photos=None) -> bytes:
    home_rows = _rating_rows(home_players)
    away_rows = _rating_rows(away_players)
    total_rows = len(home_rows) + len(away_rows)
    height = max(1020, 520 + total_rows * 92 + 190)
    image, draw = _premium_canvas(height)
    _paste_badge(image, home_logo, (150, 178), 72)
    _paste_badge(image, away_logo, (930, 178), 72)
    draw = ImageDraw.Draw(image)
    _text(draw, (W - 88, 120), "PLAYER INDEX / TOP-RATED", 38, GREEN, True)
    _text(draw, (W - 90, 190), "Based on match ratings", 24, MUTED)
    y = 270
    for team_name, rows in ((home, home_rows), (away, away_rows)):
        draw.rounded_rectangle((78, y, W - 78, y + 72), radius=18, fill="#10201D", outline="#35504A", width=1)
        _text(draw, (W - 105, y + 36), team_name, 30, GREEN, True, "rm")
        y += 98
        if not rows:
            _text(draw, (W - 110, y + 20), "Player ratings are unavailable.", 23, MUTED)
            y += 76
            continue
        for player in rows:
            rank = player["rank"]
            draw.rounded_rectangle((92, y, W - 92, y + 76), radius=16, fill="#203336")
            photo = (player_photos or {}).get(player["name"])
            _paste_portrait(image, photo, (W - 190, y + 5, W - 116, y + 71), radius=18)
            _text(draw, (W - 215, y + 38), player["name"], 25, WHITE, True, "rm")
            _text(draw, (120, y + 38), f"RANK {rank}", 20, GREEN, True, "lm")
            _text(draw, (285, y + 38), f'{player["rating"]:.2f}', 30, GOLD, True, "lm")
            y += 88
        y += 20
    _footer(draw, height - 112)
    return _save(image)
