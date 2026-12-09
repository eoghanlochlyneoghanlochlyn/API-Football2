import os

API_BASE_URL = "https://v3.football.api-sports.io"
TIMEZONE = os.getenv("IRAN_TIMEZONE", "Asia/Tehran")
SEASON_OVERRIDE = os.getenv("SEASON")

# Competition names are resolved against API-Football at runtime.
# Keep country names to avoid collisions between competitions with similar names.
COMPETITIONS = [
    {"name": "Premier League", "country": "England", "kind": "league"},
    {"name": "La Liga", "country": "Spain", "kind": "league"},
    {"name": "Serie A", "country": "Italy", "kind": "league"},
    {"name": "Bundesliga", "country": "Germany", "kind": "league"},
    {"name": "Ligue 1", "country": "France", "kind": "league"},
    {"name": "Championship", "country": "England", "kind": "league"},
    {"name": "Eredivisie", "country": "Netherlands", "kind": "league"},
    {"name": "Primeira Liga", "country": "Portugal", "kind": "league"},
    {"name": "FA Cup", "country": "England", "kind": "cup"},
    {"name": "League Cup", "country": "England", "kind": "cup"},
    {"name": "Copa del Rey", "country": "Spain", "kind": "cup"},
    {"name": "Coppa Italia", "country": "Italy", "kind": "cup"},
    {"name": "DFB Pokal", "country": "Germany", "kind": "cup"},
    {"name": "Coupe de France", "country": "France", "kind": "cup"},
    {"name": "UEFA Champions League", "country": "World", "kind": "cup"},
    {"name": "UEFA Europa League", "country": "World", "kind": "cup"},
    {"name": "UEFA Europa Conference League", "country": "World", "kind": "cup"},
    {"name": "UEFA Nations League", "country": "World", "kind": "cup"},
    {"name": "FIFA World Cup", "country": "World", "kind": "cup"},
    {"name": "Copa Libertadores", "country": "World", "kind": "cup"},
    {"name": "AFC Champions League Elite", "country": "World", "kind": "cup"},
]

FINAL_STATUSES = {"FT", "AET", "PEN", "AWD", "WO"}
STATE_DIR = "state"
OUTPUT_DIR = "output"
