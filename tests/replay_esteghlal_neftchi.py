#!/usr/bin/env python3
"""Replay the official AFC match timeline for Esteghlal vs Neftchi to Hooshball."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from telegram_design import goal_card, result_card
from replay_arsenal_real_madrid import channel_post, send_chunked, telegram_send_photo

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

HOME = "Esteghlal FC"
AWAY = "PFC Neftchi"
HOME_FA = "استقلال"
AWAY_FA = "نفتچی فرغانه"
COMPETITION = "AFC Champions League Elite"
COMPETITION_FA = "لیگ قهرمانان آسیا"
MATCH_DATE = "2026-12-07"
SOURCE_URL = "https://www.the-afc.com/en/matches/afc-champions-league-elite/20262027/2683655"
REPORT = "reports/esteghlal-neftchi-telegram-test.json"


def send_text(label: str, message: str) -> None:
    print(f"Sending: {label}")
    send_chunked(channel_post(message))


def send_photo(label: str, image: bytes, caption: str) -> None:
    print(f"Sending: {label}")
    telegram_send_photo(image, channel_post(caption))


def main() -> int:
    missing = [name for name, value in (
        ("TELEGRAM_BOT_TOKEN", BOT_TOKEN),
        ("TELEGRAM_CHAT_ID", CHAT_ID),
    ) if not value]
    if missing:
        raise RuntimeError("Missing GitHub Actions secret(s): " + ", ".join(missing))

    # These are the two goals listed in the official AFC match report.
    # No incidents are inferred or fabricated beyond the source record.
    send_text(
        "Historical replay / kickoff",
        f"🎞 بازپخش روند مسابقهٔ ثبت‌شده\n"
        f"🏟 {HOME_FA} vs {AWAY_FA}\n"
        f"🏆 {COMPETITION_FA}\n"
        f"📅 ۷ دسامبر ۲۰۲۶\n\n"
        f"🟢 سوت آغاز بازی!",
    )

    send_photo(
        "Esteghlal goal at 77",
        goal_card(HOME, AWAY, HOME, "Jasir Asani", None, "77'", "1 - 0"),
        f"⚽️ گل برای {HOME_FA}\n"
        f"👤 Jasir Asani\n"
        f"⏱ دقیقه ۷۷\n"
        f"📊 {HOME_FA} ۱ - ۰ {AWAY_FA}",
    )

    send_photo(
        "Neftchi goal at 90+1",
        goal_card(HOME, AWAY, AWAY, "Khurshid Giyosov", "Koffi Kouao", "90+1'", "1 - 1"),
        f"⚽️ گل برای {AWAY_FA}\n"
        f"👤 Khurshid Giyosov\n"
        f"🎯 پاس گل: Koffi Kouao\n"
        f"⏱ دقیقه ۹۰+۱\n"
        f"📊 {HOME_FA} ۱ - ۱ {AWAY_FA}",
    )

    send_photo(
        "Final score 1-1",
        result_card(HOME, AWAY, COMPETITION, "1 - 1"),
        f"🏁 پایان بازی\n"
        f"🏟 {HOME_FA} ۱ - ۱ {AWAY_FA}\n"
        f"🏆 {COMPETITION_FA}",
    )

    report = {
        "match": "Esteghlal FC vs PFC Neftchi",
        "date": MATCH_DATE,
        "competition": COMPETITION,
        "final_score": "1-1",
        "events": [
            {"type": "kickoff"},
            {"type": "goal", "minute": "77", "team": HOME, "player": "Jasir Asani", "score": "1-0"},
            {"type": "goal", "minute": "90+1", "team": AWAY, "player": "Khurshid Giyosov", "assist": "Koffi Kouao", "score": "1-1"},
            {"type": "full_time", "score": "1-1"},
        ],
        "messages_sent": 4,
        "source": SOURCE_URL,
        "source_note": "Historical replay based on the official AFC match report; BSD API did not return this fixture.",
        "sent_at": datetime.now(timezone.utc).isoformat(),
    }
    Path(REPORT).parent.mkdir(exist_ok=True)
    Path(REPORT).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("SUCCESS: sent 4 historical match-replay posts to Telegram.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
