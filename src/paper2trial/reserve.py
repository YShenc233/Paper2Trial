"""Pure reserve assessment for a single sequential training chain."""

from __future__ import annotations

from datetime import datetime, timezone
import math
import re
from typing import Any


_SPEC_KEYS = {
    "observed", "fresh_seconds", "goal_seconds", "workers", "anchor", "stages"
}
_STAGE_KEYS = {
    "id", "protocol", "previous", "state", "lease", "workers_busy",
    "groups", "fits", "seconds",
}
_STATES = {"complete", "running", "waiting", "failed"}
_IDENTIFIER = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
_FINGERPRINT = re.compile(r"^[0-9a-f]{64}$")
_OBSERVED = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")


def _integer(value: Any, name: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    if value < low or value > high:
        raise ValueError(f"{name} is out of range")
    return value


def _fingerprint(value: Any, name: str, nullable: bool = False) -> str | None:
    if value is None and nullable:
        return None
    if not isinstance(value, str) or _FINGERPRINT.fullmatch(value) is None:
        raise ValueError(f"{name} must be a complete lowercase SHA-256 fingerprint")
    return value


def _identifier(value: Any, name: str) -> str:
    if (
        not isinstance(value, str)
        or _IDENTIFIER.fullmatch(value) is None
        or not any(character.isalnum() and character.isascii() for character in value)
    ):
        raise ValueError(f"{name} is not a valid identifier")
    return value


def _observed(value: Any) -> datetime:
    if not isinstance(value, str) or _OBSERVED.fullmatch(value) is None:
        raise ValueError("observed must be an exact UTC timestamp")
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError as error:
        raise ValueError("observed must be an exact UTC timestamp") from error
    return parsed.replace(tzinfo=timezone.utc)


def _now(value: Any) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("now must be an aware datetime")
    return value.astimezone(timezone.utc)


def _validate_stage(stage: Any, index: int, workers: int) -> dict[str, Any]:
    if not isinstance(stage, dict) or set(stage) != _STAGE_KEYS:
        raise ValueError(f"stage {index} must contain exactly the required fields")
    stage_id = _identifier(stage["id"], f"stage {index} id")
    protocol = _fingerprint(stage["protocol"], f"stage {index} protocol")
    previous = _fingerprint(stage["previous"], f"stage {index} previous", nullable=True)
    state = stage["state"]
    if not isinstance(state, str) or state not in _STATES:
        raise ValueError(f"stage {index} has an invalid state")
    if not isinstance(stage["lease"], bool):
        raise ValueError(f"stage {index} lease must be bool")
    busy = _integer(stage["workers_busy"], f"stage {index} workers_busy", 0, workers)

    complete = state == "complete"
    may_be_empty = state in {"complete", "failed"}
    groups = _integer(
        stage["groups"], f"stage {index} groups", 0 if may_be_empty else 1, 1_000_000_000
    )
    fits = _integer(
        stage["fits"], f"stage {index} fits", 0 if may_be_empty else 1, 1_000_000_000
    )
    seconds = stage["seconds"]
    if not isinstance(seconds, list) or len(seconds) != 3:
        raise ValueError(f"stage {index} seconds must be a three-item list")
    checked_seconds = [
        _integer(item, f"stage {index} seconds", 0 if complete or state == "failed" else 1, 31_536_000)
        for item in seconds
    ]
    if checked_seconds != sorted(checked_seconds):
        raise ValueError(f"stage {index} seconds must be nondecreasing")
    if complete:
        if busy != 0 or groups != 0 or fits != 0 or checked_seconds != [0, 0, 0]:
            raise ValueError(f"complete stage {index} must have zero remaining work")
    elif state == "failed" and groups == 0 and fits == 0 and busy == 0:
        if checked_seconds != [0, 0, 0]:
            raise ValueError(f"empty failed stage {index} must have zero seconds")
    else:
        if state == "failed" and (groups == 0 or fits == 0):
            raise ValueError(f"failed stage {index} must be wholly empty or have remaining work")
        if fits < groups or groups < busy:
            raise ValueError(f"stage {index} has inconsistent work counts")
        if state == "waiting" and busy != 0:
            raise ValueError(f"waiting stage {index} cannot have busy workers")
        if state == "failed" and checked_seconds != [0, 0, 0] and checked_seconds[0] == 0:
            raise ValueError(f"failed stage {index} seconds must be all zero or all positive")
    return {
        "id": stage_id,
        "protocol": protocol,
        "previous": previous,
        "state": state,
        "lease": stage["lease"],
        "workers_busy": busy,
        "groups": groups,
        "fits": fits,
        "seconds": checked_seconds,
    }


def _storage(raw: Any, *, future: bool, expired: bool, accepted: list[int],
             reserve: list[int], goal: int) -> dict[str, Any]:
    """Conservative credit at the observation, independent of chain inventory."""
    keys = {"free_bytes", "continue_bytes", "start_bytes"}
    if not isinstance(raw, dict) or set(raw) != keys:
        raise ValueError("storage must contain free_bytes, continue_bytes and start_bytes")
    cap = 2**63 - 1
    within = _integer(raw["continue_bytes"], "continue_bytes", 0, cap)
    admit = _integer(raw["start_bytes"], "start_bytes", within, cap)
    free = raw["free_bytes"]
    if free is not None:
        free = _integer(free, "free_bytes", 0, cap)
    can_continue = can_start = None
    credit = [0, 0, 0]
    if future:
        status = "future"
    elif expired:
        status = "stale"
    elif free is None:
        status = "unknown"
    else:
        can_continue, can_start = free >= within, free >= admit
        status = "clear" if can_start else "limited" if can_continue else "paused"
        if can_continue:
            credit = list(reserve if can_start else accepted)
    return dict(
        free_bytes=free, continue_bytes=within, start_bytes=admit,
        status=status, can_continue=can_continue, can_start=can_start,
        credited_seconds=credit, shortfall_seconds=max(0, goal - credit[0]),
    )


def _validate(spec: Any) -> tuple[dict[str, Any], datetime]:
    if not isinstance(spec, dict) or set(spec) not in (_SPEC_KEYS, _SPEC_KEYS | {"storage"}):
        raise ValueError("spec must contain exactly the required fields")
    observed_time = _observed(spec["observed"])
    fresh = _integer(spec["fresh_seconds"], "fresh_seconds", 1, 86_400)
    goal = _integer(spec["goal_seconds"], "goal_seconds", 1, 31_536_000)
    workers = _integer(spec["workers"], "workers", 1, 1024)
    anchor = _fingerprint(spec["anchor"], "anchor", nullable=True)
    if not isinstance(spec["stages"], list) or not 1 <= len(spec["stages"]) <= 1024:
        raise ValueError("stages must be a nonempty list of at most 1024 items")
    stages = [_validate_stage(stage, index, workers) for index, stage in enumerate(spec["stages"])]

    ids = [stage["id"] for stage in stages]
    protocols = [stage["protocol"] for stage in stages]
    if len(ids) != len(set(ids)) or len(protocols) != len(set(protocols)):
        raise ValueError("stage ids and protocols must each be unique")
    if anchor is not None and (anchor in ids or anchor in protocols):
        raise ValueError("anchor must not repeat a stage id or protocol")
    return {
        "observed": spec["observed"],
        "fresh_seconds": fresh,
        "goal_seconds": goal,
        "workers": workers,
        "anchor": anchor,
        "stages": stages,
    }, observed_time


def assess_reserve(spec: dict[str, Any], *, now: datetime | None = None, replay: bool = False) -> dict[str, Any]:
    """Assess evidenced active and conditional reserve without authorizing work."""
    if not isinstance(replay, bool):
        raise ValueError("replay must be bool")
    current = _now(now)
    checked, observed_time = _validate(spec)
    delta = (current - observed_time).total_seconds()
    age = 0 if replay or delta <= 0 else int(math.ceil(delta))
    future = not replay and delta < 0
    expired = not replay and age > checked["fresh_seconds"]

    accepted_fits = accepted_groups = 0
    conditional_fits = conditional_groups = 0
    accepted_raw = [0, 0, 0]
    reserve_raw = [0, 0, 0]
    blocked: list[str] = []
    reasons: dict[str, str] = {}
    blocked_fits = blocked_groups = 0
    blocked_from: str | None = None
    expected_previous = checked["anchor"]
    phase = "complete"

    global_reason = "observation is in the future" if future else "observation is stale" if expired else None
    for stage in checked["stages"]:
        reason = global_reason
        if reason is None and blocked_from is not None:
            reason = f"blocked by earlier stage {blocked_from}"
        if reason is None and stage["previous"] != expected_previous:
            reason = "protocol predecessor does not match the verified chain"
        if reason is None and stage["state"] == "failed":
            reason = "stage failed and is retained for review"
        if reason is None and stage["state"] in {"running", "waiting"} and not stage["lease"]:
            reason = "stage has no verified lease"
        if reason is None:
            state = stage["state"]
            if phase == "complete" and state == "complete":
                pass
            elif phase == "complete" and state == "running":
                phase = "running"
                accepted_fits += stage["fits"]
                accepted_groups += stage["groups"]
                accepted_raw = [left + right for left, right in zip(accepted_raw, stage["seconds"])]
                reserve_raw = [left + right for left, right in zip(reserve_raw, stage["seconds"])]
            elif phase == "running" and state == "waiting":
                phase = "waiting"
                conditional_fits += stage["fits"]
                conditional_groups += stage["groups"]
                reserve_raw = [left + right for left, right in zip(reserve_raw, stage["seconds"])]
            elif phase == "waiting" and state == "waiting":
                conditional_fits += stage["fits"]
                conditional_groups += stage["groups"]
                reserve_raw = [left + right for left, right in zip(reserve_raw, stage["seconds"])]
            elif phase == "complete" and state == "waiting":
                reason = "waiting stage has no verified running predecessor"
            else:
                reason = "stage state crosses a gap in the verified chain"
        if reason is not None:
            if blocked_from is None:
                blocked_from = stage["id"]
            blocked.append(stage["id"])
            reasons[stage["id"]] = reason
            blocked_fits += stage["fits"]
            blocked_groups += stage["groups"]
        expected_previous = stage["protocol"]

    accepted_seconds = [max(0, value - age) for value in accepted_raw]
    reserve_seconds = [max(0, value - age) for value in reserve_raw]
    result = {
        "replay": replay,
        "age_seconds": age,
        "accepted_fits": accepted_fits,
        "accepted_groups": accepted_groups,
        "conditional_fits": conditional_fits,
        "conditional_groups": conditional_groups,
        "blocked_fits": blocked_fits,
        "blocked_groups": blocked_groups,
        "blocked": blocked,
        "reasons": reasons,
        "accepted_seconds": accepted_seconds,
        "reserve_seconds": reserve_seconds,
        "shortfall_seconds": max(0, checked["goal_seconds"] - reserve_seconds[0]),
        "observed": checked["observed"],
        "goal_seconds": checked["goal_seconds"],
    }
    if "storage" in spec:
        result["storage"] = _storage(
            spec["storage"], future=future, expired=expired, accepted=accepted_seconds,
            reserve=reserve_seconds, goal=checked["goal_seconds"],
        )
    return result
