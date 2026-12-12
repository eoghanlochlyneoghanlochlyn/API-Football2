#!/usr/bin/env python3
"""Offline synthetic Barcelona–Dortmund match replay and graphic preview."""
from __future__ import annotations

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hooshball_telegram_design import goal_card, result_card
from goal_adjudication import adjudicate_goals
from match_helpers import fmt_minute, fmt_minute_caption, goals_text, red_cards_text, _timeline_second

HOME = "Barcelona"
AWAY = "Borussia Dortmund"
HOME_FA = "بارسلونا"
AWAY_FA = "دورتموند"
OUT = Path("reports/synthetic-barcelona-dortmund")
OUT.mkdir(parents=True, exist_ok=True)

# The 15th-minute Dortmund goal is initially announced, then overturned by VAR.
incidents = [
    {"type": "goal", "player_id": 1001, "player": {"id": 1001, "name": "Barcelona Scorer"},
     "is_home": True, "minute": 10, "period_second": 600, "score": {"home": 1, "away": 0}},
    {"type": "goal", "player_id": 2001, "player": {"id": 2001, "name": "Dortmund Scorer"},
     "is_home": False, "minute": 15, "period_second": 900, "score": {"home": 1, "away": 1}},
    {"type": "varDecision", "decision": "goalNotAwarded", "confirmed": False,
     "player": "Dortmund Scorer", "player_id": 2001, "is_home": False,
     "minute": 15, "period_second": 900},
    {"type": "redCard", "card": "red", "player_id": 1002,
     "player": {"id": 1002, "name": "Barcelona Defender"},
     "is_home": True, "minute": 65, "period_second": 3900},
    {"type": "goal", "player_id": 1003, "player": {"id": 1003, "name": "Barcelona Forward"},
     "is_home": True, "minute": 77, "period_second": 4620, "score": {"home": 2, "away": 0}},
    {"type": "goal", "player_id": 2002, "player": {"id": 2002, "name": "Dortmund Forward"},
     "is_home": False, "minute": 88, "period_second": 5280, "score": {"home": 2, "away": 1}},
    {"type": "goal", "player_id": 2003, "player": {"id": 2003, "name": "Dortmund Striker"},
     "is_home": False, "minute": 90, "added_time": 3, "period_second": 5580,
     "score": {"home": 2, "away": 2}},
]

goal_lines, all_goals = goals_text(incidents, HOME, AWAY)
valid_goals, disallowed = adjudicate_goals(all_goals, incidents)
red_messages, red_cards = red_cards_text(incidents, HOME_FA, AWAY_FA)

assert len(all_goals) == 5, f"Expected 5 goal announcements, got {len(all_goals)}"
assert len(valid_goals) == 4, f"Expected 4 valid goals, got {len(valid_goals)}"
assert len(disallowed) == 1, f"Expected one VAR cancellation, got {len(disallowed)}"
assert len(red_cards) == 1, f"Expected one red card, got {len(red_cards)}"
assert [g["minute"] for g in valid_goals] == [10, 77, 88, 90]
assert valid_goals[-1]["added_time"] == 3
assert red_cards[0]["minute"] == 65
assert red_messages[0].startswith("🟥 کارت قرمز")
assert fmt_minute_caption(valid_goals[-1]) == "90+3"

# Chronological publication: original goal first, then VAR correction.
timeline = []
for row in all_goals:
    timeline.append((_timeline_second(row), "goal", row))
for row in red_cards:
    timeline.append((_timeline_second(row), "red-card", row))
for goal, decision in disallowed:
    timeline.append((_timeline_second(decision), "var-correction", (goal, decision)))
timeline.sort(key=lambda item: (item[0], 0 if item[1] == "goal" else 1))
expected = [
    (10, "goal"), (15, "goal"), (15, "var-correction"),
    (65, "red-card"), (77, "goal"), (88, "goal"), (93, "goal"),
]
actual = [(round(seconds / 60), kind) for seconds, kind, _ in timeline]
assert actual == expected, f"Unexpected event order: {actual}"

# Render each announced goal (including the provisional 15th-minute goal),
# followed by the VAR correction and the final 2–2 result card.
goal_index = 0
for _, kind, payload in timeline:
    if kind != "goal":
        continue
    goal_index += 1
    row = payload
    team = HOME if row["is_home"] else AWAY
    player = row["player"]["name"]
    score_data = row["score"]
    card = goal_card(HOME, AWAY, team, player, "", fmt_minute(row),
                     f"{score_data['home']} - {score_data['away']}")
    (OUT / f"event_{goal_index:02d}_goal_{fmt_minute_caption(row).replace('+', '_')}.png").write_bytes(card)

correction_text = (
    f"❌ گل {AWAY_FA} مردود اعلام شد!\n"
    "👤 Dortmund Scorer\n⏱ دقیقه 15\n"
    "📺 تصمیم نهایی VAR: گل پذیرفته نشد."
)
(OUT / "event_03_var_correction.txt").write_text(correction_text, encoding="utf-8")
(OUT / "event_04_red_card.txt").write_text(red_messages[0], encoding="utf-8")
(OUT / "final_result_2-2.png").write_bytes(
    result_card(HOME, AWAY, "UEFA Champions League", "2 - 2")
)

report = {
    "match": f"{HOME} vs {AWAY}",
    "timeline": [
        {"minute": f"{row['minute']}+{row.get('added_time')}" if row.get("added_time") else row["minute"],
         "type": kind}
        for _, kind, row in timeline
        if kind != "var-correction"
    ],
    "var_cancellations": 1,
    "valid_goals": 4,
    "red_cards": 1,
    "final_score": "2 - 2",
    "telegram_messages_sent": False,
}
(OUT / "scenario_report.json").write_text(
    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
)
print(json.dumps(report, ensure_ascii=False, indent=2))
print(f"Synthetic match scenario passed; previews saved to {OUT}. No Telegram messages sent.")
