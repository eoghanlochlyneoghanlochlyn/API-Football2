import re
import unicodedata
from config import COMPETITIONS, SEASON_OVERRIDE

def norm(value):
    value = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "", value.lower())

def season_for_year(year):
    # API-Football Free currently exposes seasons from Year-4 through Year-2.
    # Default to the newest Free-plan season; set repository variable SEASON
    # to another year when the account plan allows it.
    return int(SEASON_OVERRIDE) if SEASON_OVERRIDE else year - 2

def resolve_competitions(client, season):
    available = client.get_all_pages("leagues", {"season": season})
    resolved, missing = [], []
    seen = set()
    for wanted in COMPETITIONS:
        names = {norm(name) for name in wanted.get("names", [])}
        prefixes = [norm(prefix) for prefix in wanted.get("prefixes", [])]
        countries = {norm(country) for country in wanted.get("countries", [])}
        matches = []
        for item in available:
            league_name = norm(item.get("league", {}).get("name"))
            country_name = norm(item.get("country", {}).get("name"))
            name_match = league_name in names or any(league_name.startswith(prefix) for prefix in prefixes)
            if name_match and country_name in countries:
                matches.append(item)
        if not matches:
            label = wanted.get("names", wanted.get("prefixes", ["unknown"]))[0]
            missing.append(f'{label} ({", ".join(wanted.get("countries", []))})')
            continue
        for item in matches:
            league = item["league"]
            league_id = league["id"]
            if league_id in seen:
                continue
            seasons = item.get("seasons", [])
            selected = next((s for s in seasons if s.get("year") == season), None)
            if selected is None and seasons:
                selected = max(seasons, key=lambda s: s.get("year", 0))
            resolved.append({
                "id": league_id,
                "name": league["name"],
                "country": item.get("country", {}).get("name", ""),
                "type": league.get("type", ""),
                "season": (selected or {}).get("year", season),
                "coverage": (selected or {}).get("coverage", {}),
            })
            seen.add(league_id)
    return resolved, missing
