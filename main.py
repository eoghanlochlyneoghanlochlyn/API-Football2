import argparse
import hashlib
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

def signature_for(payload, report_type):
    if report_type == "table":
        rows = []
        for group in payload.get("standings", []):
            rows.append([{
                "rank": row.get("rank"),
                "team": row.get("team", {}).get("id"),
                "points": row.get("points"),
                "goalsDiff": row.get("goalsDiff"),
                "all": row.get("all"),
                "form": row.get("form"),
            } for row in group])
        stable = rows
    else:
        stable = [{
            "id": item.get("fixture", {}).get("id"),
            "round": item.get("league", {}).get("round"),
            "date": item.get("fixture", {}).get("date"),
            "status": item.get("fixture", {}).get("status", {}).get("short"),
            "home": item.get("teams", {}).get("home", {}).get("id"),
            "away": item.get("teams", {}).get("away", {}).get("id"),
            "goals": item.get("goals"),
            "score": item.get("score"),
        } for item in payload.get("fixtures", [])]
    raw = json.dumps(stable, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()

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
                report_type = "table"
                caption = f'جدول {league["name"]} | فصل {league["season"]}'
            else:
                if not payload["fixtures"]:
                    print(f"[SKIP] No fixtures: {league["name"]}")
                    continue
                path = save_bracket(league, payload["fixtures"], index)
                report_type = "bracket"
                caption = f'مسیر مسابقات {league["name"]} | فصل {league["season"]}'

            report_key = f'{report_type}:{league["id"]}:{league["season"]}'
            signature = signature_for(payload, report_type)
            previous = state.get(report_key, {}).get("signature")
            if args.send_telegram and (args.force or signature != previous):
                send_photo(path, caption)
                state[report_key] = {
                    "sent_at": datetime.now(timezone.utc).isoformat(),
                    "signature": signature,
                    "file": os.path.basename(path),
                }
                save_state(state, state_path)
                print(f"[SENT] {caption}")
            else:
                print(f"[UNCHANGED] {league['name']} — report not sent")
        except Exception as exc:
            print(f"[ERROR] {league['name']}: {exc}")

if __name__ == "__main__":
    main()
