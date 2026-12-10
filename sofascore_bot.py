from __future__ import annotations
import hashlib, html, json, os, time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from sofascore_scraper.client import Client, endpoints

ROOT = Path(__file__).parent
STATE_PATH = ROOT / "state" / "matches.json"
COMPETITIONS_PATH = ROOT / "config" / "competitions.json"
TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
LOOKAHEAD_HOURS = int(os.getenv("LOOKAHEAD_HOURS", "36"))
MAX_MATCHES = int(os.getenv("MAX_MATCHES", "80"))
FINISHED = {"finished", "ended", "after extra time", "after penalties"}
LIVE = {"in progress", "inprogress", "1st half", "2nd half", "half-time", "halftime", "extra time", "penalty shootout", "penalties"}

def log(message: str) -> None:
    print(f"[{datetime.now(timezone.utc).isoformat()}] {message}", flush=True)

def read_json(path: Path, default: Any) -> Any:
    try: return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError): return default

def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)

def fetch(client: Client, path: str) -> dict[str, Any] | None:
    outcome = client.get_sync(path, retries=1, timeout=25)

    if outcome.status == "ok" and isinstance(outcome.data, dict):
        log(f"[FETCH-OK] {path} via={outcome.via} http={outcome.http_status}")
        return outcome.data

    # SofaScore sometimes returns a plain 403 that the scraper's automatic
    # challenge detector does not classify as a Turnstile challenge. Try the
    # repository's real browser bridge explicitly before giving up.
    if outcome.status == "failed" and outcome.http_status == 403:
        log(f"[BROWSER-FALLBACK] 403 from curl; retrying through headless browser: {path}")
        try:
            from sofascore_scraper.client.bridge import fetch_api_via_browser_sync
            browser_data = fetch_api_via_browser_sync(client.url(path), timeout=120)
        except Exception as exc:
            log(f"[BROWSER-FALLBACK-ERROR] {path}: {type(exc).__name__}: {exc}")
            browser_data = None

        if isinstance(browser_data, dict) and not browser_data.get("__404__"):
            log(f"[FETCH-OK] {path} via=bridge")
            return browser_data

        if isinstance(browser_data, dict) and browser_data.get("__404__"):
            log(f"[FETCH-EMPTY] {path} via=bridge http=404")
            return None

        raise RuntimeError(
            f"SofaScore blocked the request (HTTP 403) and browser fallback returned no data: {path}"
        )

    if outcome.status == "empty":
        log(f"[FETCH-EMPTY] {path} reason={outcome.reason} via={outcome.via} http={outcome.http_status}")
        return None

    log(f"[FETCH-FAIL] {path} status={outcome.status} reason={outcome.reason} via={outcome.via} http={outcome.http_status}")
    if outcome.status == "failed":
        raise RuntimeError(
            f"SofaScore request failed: {path} status={outcome.reason} http={outcome.http_status}"
        )
    return None

def telegram(message: str) -> bool:
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        log("[TELEGRAM-SKIP] Telegram secrets are missing")
        return False
    import requests
    response = requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
        json={"chat_id": TELEGRAM_CHAT_ID, "text": message, "parse_mode": "HTML", "disable_web_page_preview": True}, timeout=25)
    if not response.ok or not response.json().get("ok"):
        raise RuntimeError(f"Telegram send failed: HTTP {response.status_code} {response.text[:300]}")
    return True

def safe(value: Any) -> str:
    return html.escape(str(value if value is not None else "—"))

def team_name(event: dict[str, Any], side: str) -> str:
    return str((event.get(f"{side}Team") or {}).get("name") or side)

def match_title(event: dict[str, Any]) -> str:
    return f"<b>{safe(team_name(event, 'home'))} — {safe(team_name(event, 'away'))}</b>"

def score_text(event: dict[str, Any]) -> str:
    home, away = event.get("homeScore") or {}, event.get("awayScore") or {}
    h, a = home.get("current"), away.get("current")
    return f"{h if h is not None else '0'} - {a if a is not None else '0'}"

def event_status(event: dict[str, Any]) -> str:
    return str((event.get("status") or {}).get("description") or (event.get("status") or {}).get("type") or "")

def match_url(event_id: int) -> str:
    return f"https://www.sofascore.com/event/{event_id}"

def digest(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode()).hexdigest()

def competition_events(client: Client, competition: dict[str, Any]) -> list[dict[str, Any]]:
    name = competition["name"]
    search = fetch(client, endpoints.search_unique_tournaments(name))
    candidates = (search or {}).get("uniqueTournaments") or []
    tournament = next((x for x in candidates if (x.get("name") or "").casefold() == name.casefold()), None)
    if not tournament:
        log(f"[COMPETITION-NOT-FOUND] {name}")
        return []
    tournament_id = tournament.get("id")
    season_data = fetch(client, endpoints.seasons(tournament_id))
    seasons = (season_data or {}).get("seasons") or []
    if not seasons:
        log(f"[NO-SEASONS] {name}")
        return []
    year = datetime.now(timezone.utc).year
    season = next((s for s in seasons if str(s.get("year", "")).startswith(str(year))), seasons[0])
    page = fetch(client, endpoints.season_events_page(tournament_id, season.get("id"), "next", 0))
    events = (page or {}).get("events") or []
    log(f"[SCHEDULE] {name}: {len(events)} upcoming events")
    return events

def collect_events(client: Client) -> list[dict[str, Any]]:
    live_data = fetch(client, endpoints.live_events("football"))
    events: dict[int, dict[str, Any]] = {}
    for item in (live_data or {}).get("events", []):
        if item.get("id") is not None: events[int(item["id"])] = item
    for competition in read_json(COMPETITIONS_PATH, []):
        for item in competition_events(client, competition):
            if item.get("id") is None: continue
            start = int(item.get("startTimestamp") or 0)
            if start and time.time() - 3600 <= start <= time.time() + LOOKAHEAD_HOURS * 3600:
                events[int(item["id"])] = item
    return sorted(events.values(), key=lambda e: int(e.get("startTimestamp") or 0))[:MAX_MATCHES]

def incident_key(incident: dict[str, Any]) -> str:
    return str(incident.get("id") or digest({k: incident.get(k) for k in ("incidentType","incidentClass","time","addedTime","isHome","player","text","homeScore","awayScore")}))

def incident_message(event: dict[str, Any], incident: dict[str, Any]) -> str | None:
    kind = str(incident.get("incidentType") or "").lower()
    klass = str(incident.get("incidentClass") or "").lower()
    minute, added = str(incident.get("time") or "?"), incident.get("addedTime")
    clock = f"{minute}+{added}'" if added else f"{minute}'"
    player = (incident.get("player") or {}).get("name") or incident.get("text") or ""
    if kind == "goal" or "goal" in klass:
        label = "⚽ گل"
        score = (f"{incident['homeScore']} - {incident['awayScore']}"
                 if incident.get("homeScore") is not None and incident.get("awayScore") is not None
                 else score_text(event))
    elif "card" in kind or "card" in klass:
        label = "🟥 کارت قرمز" if "red" in klass else "🟨 کارت زرد"
        score = score_text(event)
    elif kind == "substitution":
        label = "🔁 تعویض"
        player = f"{(incident.get('playerOut') or {}).get('name') or '—'} ← {(incident.get('playerIn') or {}).get('name') or player or '—'}"
        score = score_text(event)
    elif kind == "var":
        label, score = "📺 VAR", score_text(event)
    else:
        return None
    return f"{label} <b>{clock}</b>\n{match_title(event)}\n{safe(player)}\nنتیجه: <b>{safe(score)}</b>"

def send_lineups(client: Client, event: dict[str, Any], match_state: dict[str, Any]) -> None:
    if match_state.get("lineups_sent"): return
    event_id = int(event["id"])
    data = fetch(client, endpoints.event_slice("lineups", event_id))
    if not data: return
    home, away = data.get("home") or {}, data.get("away") or {}
    hp, ap = home.get("players") or [], away.get("players") or []
    if not hp or not ap: return
    def names(players: list[dict[str, Any]]) -> str:
        starters = [p.get("player", {}).get("name") for p in players if p.get("substitute") is False]
        return ", ".join(safe(n) for n in starters[:11] if n)
    message = (f"📋 <b>ترکیب رسمی</b>\n{match_title(event)}\n"
      f"🏠 {safe(team_name(event, 'home'))}: {names(hp)}\n"
      f"✈️ {safe(team_name(event, 'away'))}: {names(ap)}\n"
      f"<a href=\"{match_url(event_id)}\">جزئیات مسابقه</a>")
    if telegram(message): match_state["lineups_sent"] = True

def send_final_stats(client: Client, event: dict[str, Any], match_state: dict[str, Any]) -> None:
    if match_state.get("final_sent"): return
    data = fetch(client, endpoints.event_slice("statistics", int(event["id"])))
    if not data: return
    lines = []
    for group in data.get("statistics") or []:
        for item in group.get("statisticsItems", []):
            name, home, away = item.get("name"), item.get("home"), item.get("away")
            if name and (home is not None or away is not None): lines.append(f"{safe(name)}: <b>{safe(home)} - {safe(away)}</b>")
    if lines:
        message = f"📊 <b>آمار نهایی مسابقه</b>\n{match_title(event)}\nنتیجه: <b>{safe(score_text(event))}</b>\n" + "\n".join(lines[:18])
        if telegram(message): match_state["final_sent"] = True

def process_match(client: Client, event: dict[str, Any], state: dict[str, Any]) -> None:
    event_id = int(event["id"])
    current = state.setdefault(str(event_id), {
        "incidents": [], "lineups_sent": False, "final_sent": False,
        "started_sent": False, "initialized": False
    })
    scheduled_status = event_status(event).lower()
    start = int(event.get("startTimestamp") or 0)

    # Upcoming matches are only queried in detail near kick-off.
    if start > time.time() and scheduled_status not in LIVE and scheduled_status not in FINISHED:
        # A fixture seen before kick-off has an empty incident baseline, so a
        # goal scored before the next polling cycle is still reported.
        current.setdefault("initialized", True)
        if start - time.time() <= 2 * 3600:
            send_lineups(client, event, current)
        return

    detail = fetch(client, endpoints.event(event_id)) or event
    status = event_status(detail).lower()

    if status in LIVE:
        if not current.get("started_sent"):
            message = (
                f"🟢 <b>بازی شروع شد</b>\n{match_title(detail)}"
                f"\nنتیجه: <b>{safe(score_text(detail))}</b>"
                f"\n<a href=\"{match_url(event_id)}\">جزئیات مسابقه</a>"
            )
            if telegram(message):
                current["started_sent"] = True

        incident_data = fetch(client, endpoints.event_slice("incidents", event_id))
        incidents = (incident_data or {}).get("incidents") or []
        if not current.get("initialized"):
            # Avoid replaying incidents that happened before monitoring began.
            current["incidents"] = sorted({incident_key(i) for i in incidents})
            current["initialized"] = True
        else:
            sent = set(current.get("incidents", []))
            for incident in incidents:
                key = incident_key(incident)
                if key in sent:
                    continue
                message = incident_message(detail, incident)
                if message and telegram(message):
                    sent.add(key)
            current["incidents"] = sorted(sent)

    elif status in FINISHED and (current.get("started_sent") or current.get("last_status") in LIVE):
        if not current.get("final_sent"):
            message = (
                f"🏁 <b>بازی به پایان رسید</b>\n{match_title(detail)}"
                f"\nنتیجهٔ نهایی: <b>{safe(score_text(detail))}</b>"
                f"\n<a href=\"{match_url(event_id)}\">جزئیات مسابقه</a>"
            )
            if telegram(message):
                current["final_sent"] = True
                send_final_stats(client, detail, current)

    current["last_status"], current["last_score"] = status, score_text(detail)

def main() -> None:
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in GitHub Actions secrets.")
    state = read_json(STATE_PATH, {})
    client = Client()
    try:
        events = collect_events(client)
        seen = {str(e["id"]) for e in events if e.get("id") is not None}
        # A match disappears from the live feed after the final whistle; re-check previously live IDs.
        for event_id, item in state.items():
            if event_id not in seen and item.get("last_status") in LIVE:
                events.append({"id": int(event_id), "startTimestamp": 0})
        log(f"[RUN] Checking {len(events)} scheduled/live/recent matches")
        for event in events:
            try: process_match(client, event, state)
            except Exception as exc: log(f"[MATCH-ERROR] id={event.get('id')} {type(exc).__name__}: {exc}")
        write_json(STATE_PATH, state)
        log(f"[DONE] State saved for {len(state)} matches")
    finally: client.close()

if __name__ == "__main__": main()
