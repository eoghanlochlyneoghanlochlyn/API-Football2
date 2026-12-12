#!/usr/bin/env python3
"""Send a fully synthetic Barcelona–Dortmund match timeline to Telegram."""
from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))

from hooshball_telegram_design import goal_card, match_card, result_card
from replay_arsenal_real_madrid import channel_post, send_chunked, telegram_send_photo
from hooshball_name_translations import translate_team

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

HOME = "Barcelona"
AWAY = "Borussia Dortmund"
HOME_FA = translate_team(HOME) or "بارسلونا"
AWAY_FA = translate_team(AWAY) or "دورتموند"
COMPETITION = "SYNTHETIC TEST MATCH"
COMPETITION_FA = "مسابقهٔ آزمایشی"
KICKOFF = datetime.now(timezone.utc).isoformat()

# Clearly synthetic names prevent the test from being mistaken for a real match.
LINEUP = f"""Lineup status: synthetic
{HOME} — 4-3-3
Barcelona Player 01, Barcelona Player 02, Barcelona Player 03, Barcelona Player 04, Barcelona Player 05, Barcelona Player 06, Barcelona Player 07, Barcelona Player 08, Barcelona Player 09, Barcelona Player 10, Barcelona Player 11
SUBSTITUTES: Barcelona Substitute 01, Barcelona Substitute 02
COACH: Test Coach Barcelona

{AWAY} — 4-2-3-1
Dortmund Player 01, Dortmund Player 02, Dortmund Player 03, Dortmund Player 04, Dortmund Player 05, Dortmund Player 06, Dortmund Player 07, Dortmund Player 08, Dortmund Player 09, Dortmund Player 10, Dortmund Player 11
SUBSTITUTES: Dortmund Substitute 01, Dortmund Substitute 02
COACH: Test Coach Dortmund
"""


def send_photo(label: str, image: bytes, caption: str) -> None:
    print(f"Sending: {label}")
    telegram_send_photo(image, channel_post(caption))


def send_text(label: str, message: str) -> None:
    print(f"Sending: {label}")
    send_chunked(channel_post(message))


def main() -> int:
    if not BOT_TOKEN or not CHAT_ID:
        raise RuntimeError("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID Actions secret")

    messages_sent = 0

    send_photo(
        "Synthetic lineups",
        match_card(HOME, AWAY, COMPETITION, KICKOFF, "0 - 0", LINEUP),
        f"🧪 ترکیب آزمایشی مسابقه\n🏟 {HOME_FA} vs {AWAY_FA}\n🏆 {COMPETITION_FA}",
    )
    messages_sent += 1

    send_text("Kickoff", f"🟢 سوت آغاز بازی آزمایشی!\n{HOME_FA} - {AWAY_FA}")
    messages_sent += 1

    events = [
        {
            "minute": "10", "team": HOME, "player": "Barcelona Scorer 01",
            "score": "1 - 0", "caption": f"⚽️ گل برای {HOME_FA}\n👤 Barcelona Scorer 01\n⏱ دقیقه ۱۰\n📊 {HOME_FA} ۱ - ۰ {AWAY_FA}",
        },
        {
            "minute": "15", "team": AWAY, "player": "Dortmund Scorer 01",
            "score": "1 - 1", "caption": f"⚽️ گل برای {AWAY_FA}\n👤 Dortmund Scorer 01\n⏱ دقیقه ۱۵\n📊 {HOME_FA} ۱ - ۱ {AWAY_FA}\n🧪 گل در ادامه با VAR مردود می‌شود.",
        },
        {
            "minute": "77", "team": HOME, "player": "Barcelona Scorer 02",
            "score": "2 - 0", "caption": f"⚽️ گل برای {HOME_FA}\n👤 Barcelona Scorer 02\n⏱ دقیقه ۷۷\n📊 {HOME_FA} ۲ - ۰ {AWAY_FA}",
        },
        {
            "minute": "88", "team": AWAY, "player": "Dortmund Scorer 02",
            "score": "2 - 1", "caption": f"⚽️ گل برای {AWAY_FA}\n👤 Dortmund Scorer 02\n⏱ دقیقه ۸۸\n📊 {HOME_FA} ۲ - ۱ {AWAY_FA}",
        },
        {
            "minute": "90+3", "team": AWAY, "player": "Dortmund Scorer 03",
            "score": "2 - 2", "caption": f"⚽️ گل برای {AWAY_FA}\n👤 Dortmund Scorer 03\n⏱ دقیقه ۹۰+۳\n📊 {HOME_FA} ۲ - ۲ {AWAY_FA}",
        },
    ]

    for event in events:
        send_photo(
            f"Goal at {event['minute']}",
            goal_card(HOME, AWAY, event["team"], event["player"], None,
                      event["minute"] + "'", event["score"]),
            event["caption"],
        )
        messages_sent += 1

        if event["minute"] == "15":
            send_text(
                "VAR disallowed-goal correction",
                f"❌ گل {AWAY_FA} مردود اعلام شد!\n"
                "👤 Dortmund Scorer 01\n"
                "⏱ دقیقه ۱۵\n"
                "📺 تصمیم نهایی VAR: گل پذیرفته نشد.\n"
                "📊 نتیجه پس از بازبینی: ۱ - ۰",
            )
            messages_sent += 1

    send_text(
        "Red card at 65",
        f"🟥 کارت قرمز | دقیقه ۶۵\n"
        f"Barcelona Player 05 — {HOME_FA}\n"
        f"🏟 {HOME_FA} vs {AWAY_FA}",
    )
    messages_sent += 1

    send_photo(
        "Final score 2-2",
        result_card(HOME, AWAY, COMPETITION, "2 - 2"),
        f"🏁 نتیجهٔ نهایی مسابقهٔ آزمایشی\n"
        f"🏟 {HOME_FA} ۲ - ۲ {AWAY_FA}\n"
        f"🏆 {COMPETITION_FA}",
    )
    messages_sent += 1

    print(f"SUCCESS: sent {messages_sent} Telegram posts for the synthetic 2-2 test.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
