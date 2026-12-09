import os
from PIL import Image, ImageDraw, ImageFont
import arabic_reshaper
from bidi.algorithm import get_display
from config import OUTPUT_DIR, PERSIAN_NAMES

W, BG, PANEL, WHITE, MUTED = 1200, "#101722", "#1b2735", "#f2f5f8", "#aab7c4"

def fa(value):
    return get_display(arabic_reshaper.reshape(str(value)))

def font(size, bold=False):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()

def display_name(league):
    return PERSIAN_NAMES.get(league["name"], league["name"])

def text(draw, xy, value, size=24, fill=WHITE, bold=False, anchor="mm"):
    draw.text(xy, fa(value), font=font(size, bold), fill=fill, anchor=anchor, direction="rtl")

def save_table(league, standings, index):
    rows = [row for group in standings for row in group]
    height = max(420, 220 + len(rows) * 58)
    image = Image.new("RGB", (W, height), BG)
    draw = ImageDraw.Draw(image)
    text(draw, (W//2, 65), display_name(league), 42, bold=True)
    text(draw, (W//2, 125), f'{league["country"]}  |  فصل {league["season"]}', 20, MUTED)
    draw.rounded_rectangle((45, 175, W-45, height-35), radius=22, fill=PANEL)
    headers = [("رتبه", 1090), ("تیم", 820), ("بازی", 570), ("امتیاز", 365), ("تفاضل", 170)]
    for label, x in headers:
        text(draw, (x, 210), label, 21, MUTED, True)
    y = 260
    for pos, row in enumerate(rows, 1):
        team = row.get("team", {}).get("name", "—")
        all_stats = row.get("all", {})
        text(draw, (1090, y), row.get("rank", pos), 23, WHITE, True)
        text(draw, (820, y), team, 22, WHITE, True)
        text(draw, (570, y), all_stats.get("played", "—"), 21)
        text(draw, (365, y), row.get("points", "—"), 23, "#f5c96a", True)
        text(draw, (170, y), row.get("goalsDiff", "—"), 21)
        if pos < len(rows):
            draw.line((75, y+29, W-75, y+29), fill="#344253", width=1)
        y += 58
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    path = f"{OUTPUT_DIR}/{index:02d}-table-{league['id']}.png"
    image.save(path)
    return path

def save_bracket(league, fixtures, index):
    from reports import group_fixtures_by_round
    groups = group_fixtures_by_round(fixtures)
    rounds = list(groups.items())
    col_w, row_h = 330, 100
    height = max(500, 210 + max((len(v) for _, v in rounds), default=1) * row_h)
    width = max(W, 100 + len(rounds) * col_w)
    image = Image.new("RGB", (width, height), BG)
    draw = ImageDraw.Draw(image)
    text(draw, (width//2, 65), display_name(league), 40, bold=True)
    text(draw, (width//2, 125), f'نمودار مراحل | فصل {league["season"]}', 20, MUTED)
    for col, (round_name, matches) in enumerate(rounds):
        x = width - 80 - col * col_w
        text(draw, (x-col_w//2+100, 195), round_name, 20, "#f5c96a", True)
        for i, match in enumerate(matches):
            y = 245 + i * row_h
            draw.rounded_rectangle((x-col_w+15, y-35, x-15, y+35), radius=12, fill=PANEL)
            home = match.get("teams", {}).get("home", {}).get("name", "—")
            away = match.get("teams", {}).get("away", {}).get("name", "—")
            goals = match.get("goals", {})
            score = f'{goals.get("home") if goals.get("home") is not None else "–"} : {goals.get("away") if goals.get("away") is not None else "–"}'
            text(draw, (x-col_w//2+100, y-12), f"{home}  {score}  {away}", 15, WHITE, True)
            text(draw, (x-col_w//2+100, y+15), match.get("fixture", {}).get("date", "")[:10], 13, MUTED)
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    path = f"{OUTPUT_DIR}/{index:02d}-bracket-{league['id']}.png"
    image.save(path)
    return path
