"""Audit fixed two-method choices on multiple validation periods.

Losses are paired, nonnegative and lower is better. Decisions must be
specified separately. The caller is responsible for their chronology.
"""

from collections import defaultdict
from fractions import Fraction
import math

from .populations import _fields, _name
from .trials import digest


def _ids(items):
    if type(items) is not list or len(items) < 2:
        raise ValueError("Supply at least two distinct names in a list")
    words = [_name(v) for v in items]
    if len(set(words)) != len(words):
        raise ValueError("Repeated identifier")
    return words


def _policy(plan):
    _fields(plan, "metric methods periods units")
    metric = _name(plan["metric"])
    methods, periods = _ids(plan["methods"]), _ids(plan["periods"])
    if len(methods) != 2 or type(plan["units"]) is not list or not plan["units"]:
        raise ValueError("Declare two methods and at least one unit")
    units = {}
    for row in plan["units"]:
        _fields(row, "unit group pick")
        unit, group, pick = (_name(row[k]) for k in ("unit", "group", "pick"))
        if unit in units or pick not in methods:
            raise ValueError("Each unit needs exactly one registered choice")
        units[unit] = (group, methods.index(pick))
    return metric, methods, periods, units


def lock(plan):
    """Return a commitment without loading validation outcomes."""
    metric, methods, periods, units = _policy(plan)
    return dict(policy_pin=digest(plan), metric=metric, methods=methods, periods=periods, units=len(units))


def _loss(x):
    if type(x) not in (float, int) or x < 0:
        raise ValueError("Use nonnegative finite paired losses")
    try:
        if math.isfinite(x):
            return Fraction(x)
    except OverflowError:
        pass
    raise ValueError("Loss outside finite report range")


def _pair(value):
    if value is None:
        return None
    if type(value) is not list or len(value) != 2:
        raise ValueError("Provide a pair in registered method order or null for unavailable support")
    return tuple(_loss(x) for x in value)


def _display(value):
    if value is None:
        return None
    number = float(value)
    if value and not number:
        raise ValueError("A nonzero statistic would underflow. Rescale the loss.")
    return number


def _summary(rows):
    """Each tuple contains group, chosen index and both losses."""
    n = len(rows)
    if not n:
        return {"n": 0}
    groups = defaultdict(list)
    a, b = Fraction(), Fraction()
    correct = wrong = tied = 0
    selected = oracle = Fraction()
    for group, pick, pair in rows:
        groups[group].append((pick, pair))
        a += pair[0]
        b += pair[1]
        selected += pair[pick]
        oracle += min(pair)
        if pair[0] == pair[1]:
            tied += 1
        elif pair[pick] == min(pair):
            correct += 1
        else:
            wrong += 1
    randomized = Fraction()
    for part in groups.values():
        second = sum(i for i, _ in part)
        first = len(part) - second
        randomized += sum(first * x + second * y for _, (x, y) in part) / len(part)
    worst = None
    if n > 1:
        worst = min(
            (min(a - pair[0], b - pair[1]) - (selected - pair[pick])) / (n - 1) for _, pick, pair in rows
        )
    best = min(a, b)
    stats = dict(
        first=a / n,
        second=b / n,
        best_fixed=best / n,
        chosen=selected / n,
        hindsight=oracle / n,
        headroom=(best - oracle) / n,
        regret=(selected - oracle) / n,
        gain=(best - selected) / n,
        within_group_random=randomized / n,
        gain_over_random=(randomized - selected) / n,
        leave_one_out_min=worst,
    )
    return dict(n=n, correct=correct, wrong=wrong, tied=tied, **{k: _display(v) for k, v in stats.items()})


def analyze(plan, outcomes, *, pin):
    """Score already recorded choices. Refuse unpaired or omitted rows."""
    committed = lock(plan)
    if pin != committed["policy_pin"]:
        raise ValueError("Policy commitment mismatch")
    metric, methods, periods, units = _policy(plan)
    _fields(outcomes, "split metric methods periods rows")
    if outcomes["split"] != "valid" or type(outcomes["rows"]) is not list:
        raise ValueError("Supply an explicit validation matrix")
    if (_name(outcomes["metric"]), _ids(outcomes["methods"]), _ids(outcomes["periods"])) != (
        metric,
        methods,
        periods,
    ):
        raise ValueError("The endpoint and ordered methods and periods must match the policy")
    losses = {}
    for row in outcomes["rows"]:
        _fields(row, "unit losses")
        key = _name(row["unit"])
        values = row["losses"]
        if key not in units or key in losses or type(values) is not list or len(values) != len(periods):
            raise ValueError("Expected each registered unit exactly once with all periods")
        losses[key] = [_pair(x) for x in values]
    if losses.keys() != units.keys():
        raise ValueError("Missing units must be explicitly accounted for")
    common = sorted(k for k, r in losses.items() if None not in r)
    panels = []
    for j, period in enumerate(periods):
        missing = sorted(k for k, r in losses.items() if r[j] is None)
        available = [(*units[k], values[j]) for k, values in losses.items() if values[j] is not None]
        paired = [(*units[k], losses[k][j]) for k in common]
        panels.append(
            dict(period=period, missing=missing, available=_summary(available), common=_summary(paired))
        )
    out = dict(schema=1, **committed, outcomes_sha256=digest(outcomes), common_units=common, panels=panels)
    return dict(**out, pin=digest(out))
