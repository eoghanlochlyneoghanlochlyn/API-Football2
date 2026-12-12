from __future__ import annotations

import json
import re
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from bsd_client import BSDClient


def norm(value: Any) -> str:
    raw = unicodedata.normalize("NFKD", str(value or "").strip().casefold())
    raw = "".join(ch for ch in raw if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]", "", raw)


def team_norm(value: Any) -> str:
    key = norm(value)
    for marker in ("footballclub", "fussballclub", "fc", "afc"):
        if key.startswith(marker) and len(key) > len(marker) + 2:
            key = key[len(marker):]
            break
    for marker in ("footballclub", "fussballclub", "fc", "afc"):
        if key.endswith(marker) and len(key) > len(marker) + 2:
            key = key[:-len(marker)]
            break
    return key


def load_rows(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, list) else []


def main() -> None:
    # Triggered audit reads the complete paginated BSD reference catalogs.
    client = BSDClient()
    teams = client.all_pages("/teams/", {"gender": "all"}, 200, ("results", "teams", "data"))
    leagues = client.all_pages("/leagues/", {"include_inactive": "true"}, 200, ("results", "leagues", "data"))
    team_catalog = load_rows(ROOT / "src/assets/team_translations.json")
    comp_catalog = load_rows(ROOT / "src/assets/competition_translations.json")
    mapping = json.loads((ROOT / "config/bsd_mapping.json").read_text(encoding="utf-8"))

    team_index: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in team_catalog:
        team_index[team_norm(row.get("name"))].append(row)

    comp_index: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in comp_catalog:
        comp_index[norm(row.get("name"))].append(row)

    bsd_team_source = {
        str(row.get("bsd_id")): str(source_id)
        for source_id, row in (mapping.get("teams") or {}).items()
        if row.get("status") == "MATCHED" and row.get("bsd_id") is not None
    }
    bsd_comp_source = {
        str(row.get("bsd_id")): str(source_id)
        for source_id, row in (mapping.get("competitions") or {}).items()
        if row.get("status") == "MATCHED" and row.get("bsd_id") is not None
    }
    team_by_source = {str(row.get("id")): row for row in team_catalog}
    comp_by_source = {str(row.get("id")): row for row in comp_catalog}

    team_rows = []
    for api in teams:
        api_id = str(api.get("id", ""))
        api_name = str(api.get("name") or "")
        source_id = bsd_team_source.get(api_id)
        chosen = team_by_source.get(source_id) if source_id else None
        candidates = team_index.get(team_norm(api_name), [])
        if chosen is None and candidates:
            api_country = norm(api.get("country") or api.get("country_name") or api.get("country_code"))
            country_matches = [
                row for row in candidates
                if api_country and api_country in {
                    norm(row.get("country")), norm(row.get("country_code"))
                }
            ]
            pool = country_matches or candidates
            persian_values = {str(row.get("persian") or "") for row in pool}
            if len(persian_values) == 1:
                chosen = pool[0]
        team_rows.append({
            "bsd_id": api_id, "api_name": api_name,
            "country": api.get("country") or api.get("country_name") or api.get("country_code"),
            "gender": api.get("gender"),
            "persian": chosen.get("persian") if chosen else None,
            "source_id": chosen.get("id") if chosen else None,
            "status": "MATCHED" if chosen and chosen.get("persian") else ("AMBIGUOUS" if candidates else "MISSING"),
            "candidate_source_ids": [str(row.get("id")) for row in candidates] if not chosen else [],
        })

    comp_rows = []
    for api in leagues:
        api_id = str(api.get("id", ""))
        api_name = str(api.get("name") or "")
        source_id = bsd_comp_source.get(api_id)
        chosen = comp_by_source.get(source_id) if source_id else None
        candidates = comp_index.get(norm(api_name), [])
        if chosen is None and len({str(x.get("persian") or "") for x in candidates}) == 1 and candidates:
            chosen = candidates[0]
        comp_rows.append({
            "bsd_id": api_id, "api_name": api_name,
            "country": api.get("country") or api.get("country_name"),
            "type": api.get("type"),
            "persian": chosen.get("persian") if chosen else None,
            "source_id": chosen.get("id") if chosen else None,
            "status": "MATCHED" if chosen and chosen.get("persian") else ("AMBIGUOUS" if candidates else "MISSING"),
            "candidate_source_ids": [str(row.get("id")) for row in candidates] if not chosen else [],
        })

    report = {
        "api": "BSD Football API v2",
        "teams": {
            "total": len(team_rows),
            "matched": sum(x["status"] == "MATCHED" for x in team_rows),
            "ambiguous": sum(x["status"] == "AMBIGUOUS" for x in team_rows),
            "missing": sum(x["status"] == "MISSING" for x in team_rows),
            "items": team_rows,
        },
        "competitions": {
            "total": len(comp_rows),
            "matched": sum(x["status"] == "MATCHED" for x in comp_rows),
            "ambiguous": sum(x["status"] == "AMBIGUOUS" for x in comp_rows),
            "missing": sum(x["status"] == "MISSING" for x in comp_rows),
            "items": comp_rows,
        },
        "api_requests": client.request_count,
        "quota": client.quota_report(),
    }
    out = ROOT / "reports"
    out.mkdir(exist_ok=True)
    (out / "translation-catalog-audit.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps({
        "teams": {k: v for k, v in report["teams"].items() if k != "items"},
        "competitions": {k: v for k, v in report["competitions"].items() if k != "items"},
        "api_requests": client.request_count,
        "quota": client.quota_report(),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
