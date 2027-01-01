"""Audit disjoint resource pools running in parallel, without launching jobs."""

from __future__ import annotations

from .reserve import _identifier, _integer, _now, _observed, assess_reserve
from .trials import digest

_FIELDS = {"id", "resources", "chain", "tickets", "oldest_heartbeat_seconds"}
_ZERO = [0, 0, 0]


def _claim(items, occupied, label, count=None):
    if not isinstance(items, list) or (count is not None and len(items) != count):
        raise ValueError(f"Invalid {label} list or count")
    for item in items:
        key = _identifier(item, label)
        if key in occupied:
            raise ValueError(f"Duplicate {label} across or within pools")
        occupied.add(key)


def _pool(pool, reference, resources, tickets):
    """Consume a fresh serial reserve. Report no raw device or ticket identifiers."""
    chain = pool["chain"]
    result = assess_reserve(chain, now=reference)
    if not pool["resources"]:
        raise ValueError("A pool needs at least one resource")
    _claim(pool["resources"], resources, "resource")
    ownership = pool["tickets"]
    if not isinstance(ownership, dict) or set(ownership) != {s["id"] for s in chain["stages"]}:
        raise ValueError("Provide tickets for every stage, including empty stages")
    busy = 0
    for stage in chain["stages"]:
        _claim(ownership[stage["id"]], tickets, "ticket", stage["groups"])
        if stage["state"] == "running" and stage["id"] not in result["blocked"]:
            busy = stage["workers_busy"]
    heartbeat = pool["oldest_heartbeat_seconds"]
    if heartbeat is not None:
        _integer(heartbeat, "oldest_heartbeat_seconds", 0, 2**63 - 1)
    age = result["age_seconds"]
    capacity = result.get("storage", {}).get("status", "unverified")
    if reference < _observed(chain["observed"]):
        status = "future"
    elif age > chain["fresh_seconds"]:
        status = "stale"
    elif not result["accepted_groups"]:
        status = "blocked" if result["blocked"] else "complete"
    elif not busy:
        status = "idle"
    elif heartbeat is None or heartbeat + age > chain["fresh_seconds"]:
        status = "heartbeat"
    else:
        status = capacity
    # A broken suffix does not invalidate an evidenced prefix. An absent storage
    # check or missing activity must not accidentally grant coverage.
    credited = result["storage"]["credited_seconds"] if status in ("clear", "limited") else _ZERO
    current = result["accepted_seconds"] if status in ("clear", "limited") else _ZERO
    if status == "clear" and result["blocked"]:
        status = "partial"
    return dict(
        id=pool["id"],
        observed=chain["observed"],
        status=status,
        capacity=capacity,
        age_seconds=age,
        oldest_heartbeat_seconds=heartbeat,
        resources=len(pool["resources"]),
        workers=chain["workers"],
        workers_busy=busy,
        goal_seconds=result["goal_seconds"],
        reasons=result["reasons"],
        accepted_groups=result["accepted_groups"],
        conditional_groups=result["conditional_groups"],
        blocked_groups=result["blocked_groups"],
        credited_current_seconds=list(current),
        credited_seconds=list(credited),
        shortfall_seconds=max(0, result["goal_seconds"] - credited[0]),
    )


def assess_fleet(spec, *, now=None, replay=False):
    """Return the earliest exhausted pool and the end of the last credited chain.

    Replay uses the *latest* observation as a common historical instant. Older
    samples still age in replay. All durations are wall time, not GPU-hours.
    """
    if not isinstance(spec, dict) or set(spec) != {"pools"} or not isinstance(replay, bool):
        raise ValueError("Expected a pools object and a boolean replay flag")
    pools = spec["pools"]
    if not isinstance(pools, list) or not 1 <= len(pools) <= 256:
        raise ValueError("Supply 1 to 256 resource pools")
    names = set()
    clocks = []
    for pool in pools:
        if not isinstance(pool, dict) or set(pool) != _FIELDS or not isinstance(pool["chain"], dict):
            raise ValueError("Invalid pool fields")
        _claim([pool["id"]], names, "pool")
        clocks.append(_observed(pool["chain"].get("observed")))
    reference = max(clocks) if replay else _now(now)
    resources, tickets = set(), set()
    rows = [_pool(p, reference, resources, tickets) for p in pools]
    goals = {r["goal_seconds"] for r in rows}
    if len(goals) != 1:
        raise ValueError("All pools must use the same goal_seconds")
    goal = goals.pop()

    def bound(key, fn):
        return [fn(r[key][i] for r in rows) for i in range(3)]

    earliest = bound("credited_seconds", min)
    last = bound("credited_seconds", max)
    result = dict(
        schema=1,
        replay=replay,
        as_of=reference.isoformat(),
        input_sha256=digest(spec),
        goal_seconds=goal,
        resource_count=len(resources),
        ticket_count=len(tickets),
        first_current_seconds=bound("credited_current_seconds", min),
        first_exhausted_seconds=earliest,
        last_credited_seconds=last,
        all_listed_seconds=last if all(row["status"] in ("clear", "complete") for row in rows) else None,
        shortfall_seconds=max(0, goal - earliest[0]),
        first_pools=[[r["id"] for r in rows if r["credited_seconds"][i] == earliest[i]] for i in range(3)],
        pools=rows,
    )
    return dict(result, pin=digest(result))
