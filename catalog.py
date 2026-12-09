import re
import unicodedata
from config import COMPETITIONS, SEASON_OVERRIDE

def norm(value):
    value = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "", value.lower())

def season_for_year(year):
    return int(SEASON_OVERRIDE) if SEASON_OVERRIDE else year

def resolve_competitions(client, season):
    available = client.get_all_pages("leagues", {"season": season})
    resolved, missing = [], []
    for wanted in COMPETITIONS:
        name_key, country_key = norm(wanted["name"]), norm(wanted["country"])
        matches = [
            item for item in available
            if norm(item.get("league", {}).get("name")) == name_key
            and norm(item.get("country", {}).get("name")) == country_key
        ]
        if not matches:
            # Search fallback handles provider naming variations without guessing IDs.
            candidates = client.get("leagues", {"search": wanted["name"], "season": season})
            matches = [
                item for item in candidates
                if norm(item.get("country", {}).get("name")) == country_key
            ]
        if not matches:
            missing.append(f'{wanted["name"]} ({wanted["country"]})')
            continue
        item = next((x for x in matches if x.get("seasons") and any(s.get("current") for s in x["seasons"])), matches[0])
        league = item["league"]
        seasons = item.get("seasons", [])
        selected = next((s for s in seasons if s.get("year") == season), None)
        if selected is None and seasons:
            selected = max(seasons, key=lambda s: s.get("year", 0))
        resolved.append({
            "id": league["id"],
            "name": league["name"],
            "country": item.get("country", {}).get("name", wanted["country"]),
            "type": league.get("type", wanted["kind"]),
            "season": (selected or {}).get("year", season),
            "coverage": (selected or {}).get("coverage", {}),
        })
    return resolved, missing
