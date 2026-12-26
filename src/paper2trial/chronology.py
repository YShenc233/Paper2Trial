"""Audit declared label-package availability for shared panel models."""

import re
from typing import Any


_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}")
_MAX_TIME = 2**63 - 1
_ROOT_FIELDS = {"version", "series"}
_SERIES_FIELDS = {"id", "group", "available_at", "predict_at"}


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _NAME.fullmatch(value) is None:
        raise ValueError(f"{field} must match [A-Za-z0-9][A-Za-z0-9_.-]{{0,119}}")
    return value


def _time(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field} must be an integer, not a boolean or float")
    if value < 0 or value > _MAX_TIME:
        raise ValueError(f"{field} must be between 0 and 2**63-1")
    return value


def audit_chronology(payload: Any) -> dict[str, Any]:
    """Return same-group sources visible at each declared prediction time.

    The input must be a plain JSON-shaped object with version 1 and 1..1000
    series records. A source is allowed when its complete label package was
    available no later than the target prediction time. The function neither
    mutates the input nor infers whether a caller actually used any source.
    """
    if not isinstance(payload, dict) or set(payload) != _ROOT_FIELDS:
        raise ValueError("payload must contain exactly version and series")
    version = payload["version"]
    if isinstance(version, bool) or not isinstance(version, int) or version != 1:
        raise ValueError("version must be the integer 1")
    raw_series = payload["series"]
    if not isinstance(raw_series, list) or not 1 <= len(raw_series) <= 1000:
        raise ValueError("series must be a list containing 1..1000 records")

    records: list[tuple[str, str, int, int]] = []
    identifiers: set[str] = set()
    for index, item in enumerate(raw_series):
        if not isinstance(item, dict) or set(item) != _SERIES_FIELDS:
            raise ValueError(f"series[{index}] must contain exactly id, group, available_at, predict_at")
        identifier = _identifier(item["id"], f"series[{index}].id")
        group = _identifier(item["group"], f"series[{index}].group")
        available_at = _time(item["available_at"], f"series[{index}].available_at")
        predict_at = _time(item["predict_at"], f"series[{index}].predict_at")
        if identifier in identifiers:
            raise ValueError("series ids must be unique")
        if available_at > predict_at:
            raise ValueError(f"series {identifier!r} is not available for its own prediction")
        identifiers.add(identifier)
        records.append((identifier, group, available_at, predict_at))

    by_group: dict[str, list[tuple[str, int]]] = {}
    for identifier, group, available_at, _ in records:
        by_group.setdefault(group, []).append((identifier, available_at))

    targets: list[dict[str, Any]] = []
    excluded_edges = 0
    for identifier, group, _, predict_at in sorted(records, key=lambda row: row[0]):
        sources = by_group[group]
        allowed = sorted(source_id for source_id, time in sources if time <= predict_at)
        excluded = sorted(source_id for source_id, time in sources if time > predict_at)
        excluded_edges += len(excluded)
        latest_available = max(time for _, time in sources if time <= predict_at)
        targets.append(
            {
                "id": identifier,
                "group": group,
                "predict_at": predict_at,
                "allowed": allowed,
                "excluded": excluded,
                "latest_available": latest_available,
            }
        )

    possible_edges = sum(len(sources) ** 2 for sources in by_group.values())
    return {
        "version": 1,
        "n_series": len(records),
        "n_groups": len(by_group),
        "possible_edges": possible_edges,
        "excluded_edges": excluded_edges,
        "targets": targets,
    }
