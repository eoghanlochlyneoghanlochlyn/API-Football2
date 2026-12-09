import argparse
import json
import os
from datetime import datetime, timezone
from config import STATE_DIR, OUTPUT_DIR
from api_client import ApiFootballClient
from catalog import resolve_competitions, season_for_year
from reports import build_payload
from renderer import save_table, save_bracket
from telegram import send_photo

def load_state():
    os.makedirs(STATE_DIR, exist_ok=True)
    path = f"{STATE_DIR}/sent.json"
    if not os.path.exists(path):
        return {}, path
    with open(path, encoding="utf-8") as file:
        return json.load(file), path

def save_state(state, path):
    with open(path, "w", encoding="utf-8") as file:
        json.dump(state, file, ensure_ascii=False, indent=2)

def main():
    parser = argparse.ArgumentParser(description="API-Football standings and cup reports")
    parser.add_argument("report", choices=["all", "tables", "brackets"], nargs="?", default="all")
    parser.add_argument("--send-telegram", action="store_true")
    parser.add_argument("--force", action="store_true", help="Send even if the same report was already sent")
    args = parser.parse_args()

    now = datetime.now(timezone.utc)
    season = season_for_year(now.year)
    client = ApiFootballClient()
    leagues, missing = resolve_competitions(client, season)
    print(f"[CATALOG] Resolved {len(leagues)} competitions; missing: {len(missing)}")
    for item in missing:
        print(f"[CATALOG] Not found: {item}")

    state, state_path = load_state()
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    for index, league in enumerate(leagues, 1):
        kind = league.get("type", "").lower()
        want_table = args.report in ("all", "tables") and kind == "league"
        want_bracket = args.report in ("all", "brackets") and kind == "cup"
        if not (want_table or want_bracket):
            continue
        try:
            payload = build_payload(client, league)
            if want_table:
                if not payload["standings"]:
                    print(f"[SKIP] No standings: {league['name']}")
                    continue
                path = save_table(league, payload["standings"], index)
                report_key = f"table:{league['id']}:{league['season']}"
                caption = f'جدول {league["name"]} | فصل {league["season"]}'
            else:
                if not payload["fixtures"]:
                    print(f"[SKIP] No fixtures: {league['name']}")
                    continue
                path = save_bracket(league, payload["fixtures"], index)
                report_key = f'bracket:{league["id"]}:{league["season"]}'
                caption = f'مسیر مسابقات {league["name"]} | فصل {league["season"]}'

            if args.send_telegram and (args.force or report_key not in state):
                send_photo(path, caption)
                state[report_key] = {
                    "sent_at": datetime.now(timezone.utc).isoformat(),
                    "file": os.path.basename(path),
                }
                save_state(state, state_path)
                print(f"[SENT] {caption}")
            else:
                print(f"[SAVED] {path}")
        except Exception as exc:
            print(f"[ERROR] {league['name']}: {exc}")

if __name__ == "__main__":
    main()
