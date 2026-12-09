from config import FINAL_STATUSES, TIMEZONE

def get_standings(client, league):
    if not league.get("coverage", {}).get("standings", True):
        return []
    data = client.get("standings", {"league": league["id"], "season": league["season"]})
    if not data:
        return []
    return data[0].get("league", {}).get("standings", [])

def get_rounds(client, league):
    return client.get("fixtures/rounds", {
        "league": league["id"], "season": league["season"],
        "dates": "true", "timezone": TIMEZONE
    })

def get_cup_fixtures(client, league):
    return client.get("fixtures", {
        "league": league["id"], "season": league["season"],
        "timezone": TIMEZONE
    })

def fixture_status(fixture):
    return fixture.get("fixture", {}).get("status", {}).get("short", "")

def group_fixtures_by_round(fixtures):
    groups = {}
    for match in fixtures:
        round_name = match.get("league", {}).get("round") or "مرحله نامشخص"
        groups.setdefault(round_name, []).append(match)
    return groups

def build_payload(client, league):
    payload = {"competition": league, "standings": [], "rounds": [], "fixtures": []}
    if league.get("type") == "League":
        payload["standings"] = get_standings(client, league)
    else:
        payload["rounds"] = get_rounds(client, league)
        payload["fixtures"] = get_cup_fixtures(client, league)
    return payload
