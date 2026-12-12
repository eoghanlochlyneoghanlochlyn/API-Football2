#!/usr/bin/env python3
"""Render visual-review PNGs without sending anything to Telegram."""
from pathlib import Path
import sys
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from hooshball_telegram_design import match_card, goal_card, result_card, stats_card, top_players_card

out = Path("reports/design-previews")
out.mkdir(parents=True, exist_ok=True)

samples = {
    "01-match-lineups.png": match_card(
        "Arsenal", "Real Madrid", "UEFA Champions League",
        "09 DEC 2026  /  20:00 UTC", "2  —  4",
        "Lineup status: confirmed\nArsenal — 4-3-3\nRaya, White, Saliba, Gabriel, Timber, Rice, Odegaard, Zubimendi, Saka, Gyokeres, Martinelli\nSUBSTITUTES: Kepa, Mosquera, Hincapie\nCOACH: Mikel Arteta\nReal Madrid — 4-3-3\nCourtois, Valverde, Militao, Huijsen, Carreras, Tchouameni, Bellingham, Guler, Rodrygo, Mbappe, Vinicius\nSUBSTITUTES: Lunin, Asencio, Garcia\nCOACH: Xabi Alonso",
    ),
    "02-goal.png": goal_card(
        "Arsenal", "Real Madrid", "Real Madrid", "Kylian Mbappe",
        "Vinicius Junior", "67'", "2 — 3",
    ),
    "03-full-time.png": result_card(
        "Arsenal", "Real Madrid", "UEFA Champions League", "2 — 4",
    ),
    "04-team-stats.png": stats_card(
        "Arsenal", "Real Madrid",
        "Possession: 54% | 46%\nShots: 13 | 17\nShots on target: 5 | 8\nCorners: 6 | 4\nPass accuracy: 89% | 91%",
    ),
    "05-player-ratings.png": top_players_card(
        "Arsenal", "Real Madrid",
        [
            {"name":"Bukayo Saka","rating":8.4},
            {"name":"Declan Rice","rating":7.8},
            {"name":"William Saliba","rating":7.6},
            {"name":"David Raya","rating":7.6},
        ],
        [
            {"name":"Kylian Mbappe","rating":9.1},
            {"name":"Jude Bellingham","rating":8.5},
            {"name":"Vinicius Junior","rating":8.0},
            {"name":"Federico Valverde","rating":7.8},
        ],
    ),
}
for name, data in samples.items():
    path = out / name
    path.write_bytes(data)
    print(f"Rendered {path} ({path.stat().st_size} bytes)")
