"""Match goal incidents with BSD's confirmed VAR overturn decisions."""
from __future__ import annotations

import re
from typing import Any


def _first(row: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = row.get(key)
        if value is not None:
            return value
    return None


def _player_id(row: dict[str, Any]) -> str | None:
    value = _first(row, "player_id", "scorer_id")
    if value is None and isinstance(row.get("player"), dict):
        value = row["player"].get("id")
    return str(value) if value is not None else None


def _player_name(row: dict[str, Any]) -> str:
    value = _first(row, "player", "scorer", "player_name")
    if isinstance(value, dict):
        value = _first(value, "name", "player_name", "full_name")
    return str(value or "").strip()


def _side(row: dict[str, Any]) -> str | None:
    if isinstance(row.get("is_home"), bool):
        return "home" if row["is_home"] else "away"
    value = str(_first(row, "team", "side") or "").strip().lower()
    return value if value in {"home", "away"} else None


def _minute(row: dict[str, Any]) -> float | None:
    value = _first(row, "minute", "min")
    try:
        return float(value) + float(_first(row, "added_time", "addedTime") or 0)
    except (TypeError, ValueError):
        return None


def disallowed_goal_decisions(incidents: Any) -> list[dict[str, Any]]:
    """Only final overturned goal decisions count; pending/review/awarded calls do not."""
    rows = incidents if isinstance(incidents, list) else (
        incidents.get("incidents", []) if isinstance(incidents, dict) else []
    )
    return [
        row for row in rows
        if isinstance(row, dict)
        and str(row.get("type", "")).replace("_", "").lower() == "vardecision"
        and str(row.get("decision", "")).lower() == "goalnotawarded"
        and row.get("confirmed") is False
    ]


def adjudicate_goals(
    goal_rows: list[dict[str, Any]], incidents: Any
) -> tuple[list[dict[str, Any]], list[tuple[dict[str, Any], dict[str, Any]]]]:
    """Return valid goals and one-to-one matches for confirmed VAR goal cancellations.

    BSD identifies the scorer and side on varDecision rows. Match by stable player id
    and side, then use minute proximity to distinguish repeat goals by the same player.
    Ambiguous or incomplete matches are deliberately left untouched rather than
    risking removal of a legitimate goal.
    """
    decisions = disallowed_goal_decisions(incidents)
    unmatched = set(range(len(goal_rows)))
    corrections: list[tuple[dict[str, Any], dict[str, Any]]] = []

    for decision in sorted(decisions, key=lambda row: _minute(row) if _minute(row) is not None else float("inf")):
        decision_player_id = _player_id(decision)
        decision_side = _side(decision)
        decision_name = re.sub(r"[^a-z0-9]", "", _player_name(decision).lower())
        candidates = []
        for index in unmatched:
            goal = goal_rows[index]
            goal_player_id = _player_id(goal)
            goal_side = _side(goal)
            if decision_side and goal_side and decision_side != goal_side:
                continue
            if decision_player_id:
                if goal_player_id != decision_player_id:
                    continue
            else:
                goal_name = re.sub(r"[^a-z0-9]", "", _player_name(goal).lower())
                if not decision_name or goal_name != decision_name:
                    continue
            decision_minute, goal_minute = _minute(decision), _minute(goal)
            distance = abs(decision_minute - goal_minute) if decision_minute is not None and goal_minute is not None else 0.0
            candidates.append((distance, index))

        if not candidates:
            continue
        candidates.sort()
        if len(candidates) > 1 and candidates[0][0] == candidates[1][0]:
            continue
        _, chosen = candidates[0]
        unmatched.remove(chosen)
        corrections.append((goal_rows[chosen], decision))

    valid_goals = [goal for index, goal in enumerate(goal_rows) if index in unmatched]
    return valid_goals, corrections
