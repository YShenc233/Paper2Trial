"""Generic throughput summaries for validated ticket event metadata."""

from collections import defaultdict
import math


ROLES = ("execute", "test", "review")
KINDS = {"registered", "claimed", "completed", "rejected", "released", "lease_expired"}
FIELDS = {"seq", "ticket_id", "at", "kind", "role", "worker", "lease_until"}


def _number(value, name, *, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a real number")
    try:
        result = float(value)
    except (OverflowError, TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be representable as a real number") from exc
    if not math.isfinite(result) or result < 0 or (positive and result <= 0):
        raise ValueError(f"{name} is outside its valid range")
    return result


def _merge(intervals):
    merged = []
    for start, end in sorted(intervals):
        if end <= start:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def _finite_sum(values, name):
    try:
        result = math.fsum(values)
    except OverflowError as exc:
        raise ValueError(f"{name} is not finite") from exc
    if not math.isfinite(result):
        raise ValueError(f"{name} is not finite")
    return result


def _empty():
    role = {"claims": 0, "completed": 0, "rejected": 0,
            "worker_seconds": 0.0, "handoffs": 0, "wait_seconds": 0.0}
    return {
        "registered": 0, "approved": 0, "claims": 0, "rejections": 0,
        "releases": 0, "expirations": 0, "open": 0, "workers": 0,
        "worker_seconds": 0.0, "covered_seconds": 0.0,
        "parallel_seconds": 0.0, "peak_workers": 0,
        "mean_workers_while_covered": None,
        "roles": {name: dict(role) for name in ROLES},
    }


def measure(events: list[dict], *, now: float) -> dict:
    """Validate a minimal ticket state machine and summarize lease overlap."""
    if not isinstance(events, list):
        raise ValueError("events must be a list")
    current_time = _number(now, "now")
    output = _empty()
    if not events:
        return output

    states = {}
    intervals = defaultdict(list)
    role_intervals = {role: defaultdict(list) for role in ROLES}
    workers = set()
    previous_seq = 0
    previous_at = 0.0

    for index, event in enumerate(events):
        if not isinstance(event, dict) or set(event) != FIELDS:
            raise ValueError(f"event {index} must contain exactly the required fields")
        seq = event["seq"]
        if isinstance(seq, bool) or not isinstance(seq, int) or seq <= 0:
            raise ValueError("seq must be a positive integer")
        if seq <= previous_seq:
            raise ValueError("seq must be strictly increasing")
        previous_seq = seq
        at = _number(event["at"], "at")
        if index and at < previous_at:
            raise ValueError("event time moves backwards")
        previous_at = at
        ticket = event["ticket_id"]
        if not isinstance(ticket, str) or not ticket:
            raise ValueError("ticket_id must be a non-empty string")
        kind, role, worker, lease = (event["kind"], event["role"],
                                     event["worker"], event["lease_until"])
        if not isinstance(kind, str) or kind not in KINDS:
            raise ValueError("unknown event kind")

        if kind == "registered":
            if role is not None or worker is not None or lease is not None:
                raise ValueError("registered metadata is invalid")
            if ticket in states:
                raise ValueError("ticket_id was registered more than once")
            states[ticket] = {"phase": "execute", "active": None,
                              "terminal": False, "pending": None}
            output["registered"] += 1
            continue

        if role not in ROLES or not isinstance(worker, str) or not worker:
            raise ValueError("non-registration role and worker are invalid")
        if ticket not in states:
            raise ValueError("event precedes registration")
        state = states[ticket]
        if state["terminal"]:
            raise ValueError("event follows terminal review completion")

        if kind == "claimed":
            if lease is None:
                raise ValueError("claimed event needs lease_until")
            deadline = _number(lease, "lease_until")
            if deadline < at:
                raise ValueError("lease ends before it starts")
            if state["active"] is not None:
                raise ValueError("ticket has a nested lease")
            if role != state["phase"]:
                raise ValueError("claim role does not match ticket phase")
            state["active"] = (role, worker, at, deadline)
            output["claims"] += 1
            output["roles"][role]["claims"] += 1
            workers.add(worker)
            if state["pending"] is not None:
                wait = at - state["pending"]
                if wait < 0:
                    raise ValueError("handoff claim precedes its source event")
                output["roles"][role]["handoffs"] += 1
                output["roles"][role]["wait_seconds"] += wait
                state["pending"] = None
            continue

        if lease is not None:
            raise ValueError("only claimed events may carry lease_until")
        active = state["active"]
        if active is None:
            raise ValueError("closing event has no active lease")
        active_role, active_worker, start, deadline = active
        if role != active_role or worker != active_worker:
            raise ValueError("closing role or worker does not match the lease")
        if kind == "lease_expired":
            if at < deadline:
                raise ValueError("lease_expired precedes the deadline")
            end = deadline
            output["expirations"] += 1
        else:
            if at > deadline:
                raise ValueError("lease action occurs after its deadline")
            end = at
        intervals[worker].append((start, end))
        role_intervals[role][worker].append((start, end))
        state["active"] = None

        if kind == "released" or kind == "lease_expired":
            output["releases"] += kind == "released"
            continue
        if kind == "completed":
            output["roles"][role]["completed"] += 1
            if role == "review":
                state["terminal"] = True
                output["approved"] += 1
            else:
                state["phase"] = ROLES[ROLES.index(role) + 1]
                state["pending"] = at
            continue
        if kind != "rejected" or role == "execute":
            raise ValueError("rejection is only valid in test or review")
        output["rejections"] += 1
        output["roles"][role]["rejected"] += 1
        state["phase"] = "execute"
        state["pending"] = at

    if current_time < previous_at:
        raise ValueError("now precedes the last event")

    # Close live observations at now or their original deadline.  A deadline
    # already passed counts as an expiration even if cleanup is logged later.
    for state in states.values():
        active = state["active"]
        if active is None:
            continue
        role, worker, start, deadline = active
        end = min(current_time, deadline)
        intervals[worker].append((start, end))
        role_intervals[role][worker].append((start, end))
        if deadline <= current_time:
            output["expirations"] += 1

    merged_by_worker = {worker: _merge(items) for worker, items in intervals.items()}
    worker_durations = [end - start for items in merged_by_worker.values()
                        for start, end in items]
    output["workers"] = len(workers)
    output["worker_seconds"] = _finite_sum(worker_durations, "worker_seconds")

    changes = defaultdict(int)
    for items in merged_by_worker.values():
        for start, end in items:
            changes[start] += 1
            changes[end] -= 1
    active_count = 0
    previous = None
    covered_parts, parallel_parts = [], []
    peak = 0
    for point in sorted(changes):
        if previous is not None:
            duration = point - previous
            if active_count >= 1:
                covered_parts.append(duration)
            if active_count >= 2:
                parallel_parts.append(duration)
        active_count += changes[point]
        peak = max(peak, active_count)
        previous = point
    output["covered_seconds"] = _finite_sum(covered_parts, "covered_seconds")
    output["parallel_seconds"] = _finite_sum(parallel_parts, "parallel_seconds")
    output["peak_workers"] = peak
    if output["covered_seconds"]:
        mean = output["worker_seconds"] / output["covered_seconds"]
        if not math.isfinite(mean):
            raise ValueError("mean_workers_while_covered is not finite")
        output["mean_workers_while_covered"] = mean

    for role in ROLES:
        durations = []
        for items in role_intervals[role].values():
            durations.extend(end - start for start, end in _merge(items))
        output["roles"][role]["worker_seconds"] = _finite_sum(
            durations, f"{role} worker_seconds")
        wait = output["roles"][role]["wait_seconds"]
        if not math.isfinite(wait):
            raise ValueError(f"{role} wait_seconds is not finite")
        output["roles"][role]["wait_seconds"] = float(wait)

    output["open"] = output["registered"] - output["approved"]
    return output
