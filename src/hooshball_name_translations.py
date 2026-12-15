from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Any

ASSETS = Path(__file__).with_name("assets")


def _load_json(name: str) -> list[dict[str, Any]]:
    try:
        value = json.loads((ASSETS / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _norm(value: Any) -> str:
    raw = str(value or "").strip().casefold()
    raw = unicodedata.normalize("NFKD", raw)
    raw = "".join(ch for ch in raw if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]", "", raw)


def _team_norm(value: Any) -> str:
    """Normalize common club-name prefixes/suffixes without changing identity."""
    key = _norm(value)
    for marker in ("footballclub", "fussballclub", "fc", "afc"):
        if key.startswith(marker) and len(key) > len(marker) + 2:
            key = key[len(marker):]
            break
    for marker in ("footballclub", "fussballclub", "fc", "afc"):
        if key.endswith(marker) and len(key) > len(marker) + 2:
            key = key[:-len(marker)]
            break
    return key


_TEAMS = _load_json("team_translations.json")
_COMPETITIONS = _load_json("competition_translations.json")
_TEAM_BY_ID = {str(row.get("id")): row for row in _TEAMS if row.get("id") is not None}


def _load_bsd_direct_translations() -> dict[str, str]:
    try:
        data = json.loads((ASSETS / "bsd_team_translations.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(key): str(value) for key, value in data.items() if value}


_BSD_TEAM_TRANSLATIONS = _load_bsd_direct_translations()
_BSD_COMPETITION_TRANSLATIONS = {
    "1": "لیگ برتر انگلیس",
    "3": "لالیگا",
    "4": "سری آ ایتالیا",
    "5": "بوندسلیگا",
    "6": "لیگ ۱ فرانسه",
    "7": "لیگ قهرمانان اروپا",
    "8": "لیگ اروپا",
    "83": "لیگ کنفرانس اروپا",
}

def _load_bsd_competitions() -> dict[str, dict[str, str]]:
    """Index verified BSD competition IDs back to source-catalog IDs/names."""
    try:
        path = ASSETS.parent.parent / "config" / "bsd_mapping.json"
        mapping = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    result: dict[str, dict[str, str]] = {}
    for source_id, row in (mapping.get("competitions") or {}).items():
        if not isinstance(row, dict) or row.get("status") != "MATCHED":
            continue
        bsd_id = row.get("bsd_id")
        if bsd_id is None:
            continue
        result[str(bsd_id)] = {
            "source_id": str(source_id),
            "name": str(row.get("bsd_name") or ""),
        }
    return result


_BSD_COMPETITION_BY_ID = _load_bsd_competitions()

# BSD IDs and source-catalog IDs are separate namespaces.
def _load_bsd_team_ids() -> dict[str, str]:
    try:
        path = ASSETS.parent.parent / "config" / "bsd_mapping.json"
        mapping = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    result: dict[str, str] = {}
    for source_id, row in (mapping.get("teams") or {}).items():
        if not isinstance(row, dict) or row.get("status") != "MATCHED":
            continue
        bsd_id = row.get("bsd_id")
        if bsd_id is not None:
            result[str(bsd_id)] = str(source_id)
    return result


_BSD_TEAM_TO_SOURCE_ID = _load_bsd_team_ids()


def _unique_team_names() -> dict[str, dict[str, Any]]:
    candidates: dict[str, list[dict[str, Any]]] = {}
    for row in _TEAMS:
        if row.get("name"):
            candidates.setdefault(_team_norm(row.get("name")), []).append(row)
    result: dict[str, dict[str, Any]] = {}
    for key, rows in candidates.items():
        translations = {str(row.get("persian") or "") for row in rows}
        if key and len(translations) == 1:
            result[key] = rows[0]
    return result


# Prefer exact provider names before normalized aliases. This keeps "Liverpool"
# (England) distinct from "Liverpool FC" (Uruguay).
def _unique_exact_team_names() -> dict[str, dict[str, Any]]:
    candidates: dict[str, list[dict[str, Any]]] = {}
    for row in _TEAMS:
        if row.get("name"):
            candidates.setdefault(_norm(row.get("name")), []).append(row)
    result: dict[str, dict[str, Any]] = {}
    for key, rows in candidates.items():
        translations = {str(row.get("persian") or "") for row in rows}
        if key and len(translations) == 1:
            result[key] = rows[0]
    return result


_TEAM_BY_EXACT_NAME = _unique_exact_team_names()
_TEAM_BY_NAME = _unique_team_names()


def _country_map() -> dict[str, str]:
    result: dict[str, str] = {}
    for team in _TEAMS:
        country = str(team.get("country") or "").strip()
        name = str(team.get("name") or "").strip()
        persian = str(team.get("persian") or "").strip()
        if country and persian and _norm(country) == _norm(name):
            result[_norm(country)] = persian
    result.update({
        "turkey": "ترکیه", "turkiye": "ترکیه", "usa": "آمریکا",
        "unitedstates": "آمریکا", "unitedarabemirates": "امارات",
        "uae": "امارات", "southkorea": "کره جنوبی", "northkorea": "کره شمالی",
        "ivorycoast": "ساحل عاج", "cotedivoire": "ساحل عاج",
        "drcongo": "جمهوری دموکراتیک کنگو", "congo": "کنگو",
        "czechrepublic": "جمهوری چک", "czechia": "جمهوری چک",
        "bosniaandherzegovina": "بوسنی و هرزگوین",
        "capeverde": "کیپ ورد", "curacao": "کوراسائو",
        "england": "انگلیس", "scotland": "اسکاتلند", "wales": "ولز",
        "northernireland": "ایرلند شمالی", "europe": "اروپا",
        "asia": "آسیا", "africa": "آفریقا", "southamerica": "آمریکای جنوبی",
        "northamerica": "آمریکای شمالی", "oceania": "اقیانوسیه", "world": "جهانی",
    })
    return result


_COUNTRIES = _country_map()
_COMP_BY_ID = {str(row.get("id")): row for row in _COMPETITIONS if row.get("id") is not None}
_COMP_BY_NAME = {_norm(row.get("name")): row for row in _COMPETITIONS if row.get("name")}


def translate_team(value: Any, team_id: Any = None) -> str:
    if isinstance(value, dict):
        team_id = team_id or value.get("id") or value.get("team_id") or value.get("teamId")
        name = value.get("name") or value.get("team_name") or value.get("short_name") or ""
    else:
        name = value or ""
    if team_id is not None:
        direct = _BSD_TEAM_TRANSLATIONS.get(str(team_id))
        if direct:
            return direct
        source_id = _BSD_TEAM_TO_SOURCE_ID.get(str(team_id))
        row = _TEAM_BY_ID.get(source_id) if source_id is not None else None
    else:
        row = None
    if row is None:
        row = _TEAM_BY_EXACT_NAME.get(_norm(name))
    if row is None:
        row = _TEAM_BY_NAME.get(_team_norm(name))
    return str((row or {}).get("persian") or name or "نامشخص")


def translate_country(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get("persian") or value.get("name_fa") or value.get("name") or value.get("name_en") or value.get("country_name") or value.get("country") or ""
    name = str(value or "").strip()
    if not name:
        return ""
    return _COUNTRIES.get(_norm(name), name)


def competition_name(value: Any, competition_id: Any = None) -> str:
    """Return the canonical English competition name for a BSD event."""
    if isinstance(value, dict):
        competition_id = competition_id or value.get("id") or value.get("competition_id") or value.get("league_id")
        name = value.get("name") or value.get("title") or value.get("competition_name") or ""
    else:
        name = value or ""
    if competition_id is not None:
        mapped = _BSD_COMPETITION_BY_ID.get(str(competition_id))
        if mapped and mapped.get("name"):
            return mapped["name"]
    return str(name or "Football")


def translate_competition(value: Any, competition_id: Any = None) -> str:
    if isinstance(value, dict):
        competition_id = competition_id or value.get("id") or value.get("competition_id") or value.get("league_id")
        name = value.get("name") or value.get("title") or value.get("competition_name") or ""
    else:
        name = value or ""

    if competition_id is not None:
        bsd_id = str(competition_id)
        direct = _BSD_COMPETITION_TRANSLATIONS.get(bsd_id)
        if direct:
            return direct

        # BSD IDs are not source-catalog IDs. Resolve through the verified
        # reverse mapping before looking up the Persian translation.
        mapped = _BSD_COMPETITION_BY_ID.get(bsd_id)
        if mapped:
            row = _COMP_BY_ID.get(mapped.get("source_id", ""))
            if row and row.get("persian"):
                return str(row["persian"])
            name = mapped.get("name") or name

        # Keep legacy/source-ID support for callers that still pass source IDs.
        row = _COMP_BY_ID.get(bsd_id)
        if row and row.get("persian"):
            return str(row["persian"])

    normalized = _norm(name)
    row = _COMP_BY_NAME.get(normalized)
    if row is None and normalized:
        row = next((item for key, item in _COMP_BY_NAME.items()
                    if key and (normalized.endswith(key) or key.endswith(normalized))), None)
    return str((row or {}).get("persian") or name or "رقابت نامشخص")


def team_country(value: Any, team_id: Any = None) -> str:
    if isinstance(value, dict):
        team_id = team_id or value.get("id") or value.get("team_id") or value.get("teamId")
        name = value.get("name") or value.get("team_name") or ""
    else:
        name = value or ""
    source_id = _BSD_TEAM_TO_SOURCE_ID.get(str(team_id)) if team_id is not None else None
    row = _TEAM_BY_ID.get(source_id) if source_id is not None else None
    if row is None:
        row = _TEAM_BY_NAME.get(_team_norm(name))
    return translate_country((row or {}).get("country"))
