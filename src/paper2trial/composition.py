"""Sensitivity to where a state occurs, at fixed group prevalence and unit weights.

All optimization uses fractions of the supplied decimal values. State-specific
errors are held fixed. This is a diagnostic on paired summaries, never a fit.
"""

from __future__ import annotations

from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction as F
import sys

from .populations import _fields, _integer, _name
from .trials import digest


@dataclass(frozen=True)
class _Pair:
    unit: str
    group: str
    weight: F
    rate: F
    off: F
    slope: F


@dataclass(frozen=True)
class _Move:
    donor: int
    receiver: int
    capacity: F
    cost: F


def _positive_or_zero(x):
    if type(x) not in (int, float) or not 0 <= x <= sys.float_info.max:
        raise ValueError("Expected a finite nonnegative number")
    return F(str(x))


def _loss(x):
    if type(x) is not list or len(x) != 2:
        raise ValueError("Provide both conditional mean absolute errors as [off, on]")
    return tuple(map(_positive_or_zero, x))


def _display(x):
    value = float(x)
    if x and not value:
        raise ValueError("Value too small to display. Rescale losses or review the input.")
    return value


def _ratio(x):
    # Preserve the certificate even when the decimal display rounds a tie.
    return f"{Decimal(x.numerator)}/{Decimal(x.denominator)}"


def _pairs(rows):
    if type(rows) is not list or not rows:
        raise ValueError("Need at least one paired row")
    seen = {}
    counts = Counter()
    for row in rows:
        _fields(row, "unit group count active candidate control")
        unit, group = _name(row["unit"]), _name(row["group"])
        if (unit, group) in seen:
            raise ValueError("Duplicate unit and group")
        n, active = _integer(row["count"]), _integer(row["active"])
        if not 0 < active < n:
            raise ValueError("Every row needs both states on the same support")
        c0, c1 = _loss(row["candidate"])
        r0, r1 = _loss(row["control"])
        off = r0 - c0
        seen[unit, group] = (F(active, n), off, r1 - c1 - off)
        counts[unit] += 1
    return [_Pair(u, g, F(1, len(counts) * counts[u]), *seen[u, g]) for u, g in sorted(seen)]


def _moves(pairs, groups, direction):
    """One weighted unit of flow has value slope[receiver] - slope[donor]."""
    moves = []
    for indexes in groups.values():
        lo = min(pairs[i].rate for i in indexes)
        hi = max(pairs[i].rate for i in indexes)
        # To maximize the signed gain, give from low signed slopes to high.
        order = sorted(indexes, key=lambda i: direction * pairs[i].slope)
        supply = {i: pairs[i].weight * (pairs[i].rate - lo) for i in order}
        space = {i: pairs[i].weight * (hi - pairs[i].rate) for i in order}
        left, right = 0, len(order) - 1
        while left < right:
            i, j = order[left], order[right]
            cost = pairs[j].slope - pairs[i].slope
            if direction * cost <= 0:
                break
            amount = min(supply[i], space[j])
            if amount:
                moves.append(_Move(i, j, amount, cost))
                supply[i] -= amount
                space[j] -= amount
            left += not supply[i]
            right -= not space[j]
    return sorted(moves, key=lambda m: -direction * m.cost)


class _Curve:
    def __init__(self, start, moves):
        self.moves = moves
        self.spent = [F(0)]
        self.gains = [start]
        for m in moves:
            self.spent.append(self.spent[-1] + m.capacity)
            self.gains.append(self.gains[-1] + m.capacity * m.cost)

    def at(self, budget):
        i = bisect_right(self.spent, budget) - 1
        if i == len(self.moves):
            return self.gains[-1]
        return self.gains[i] + (budget - self.spent[i]) * self.moves[i].cost

    def first_tie(self, pairs):
        rates = [r.rate for r in pairs]
        remaining = self.gains[0]
        if not remaining:
            return F(0), rates
        for i, move in enumerate(self.moves):
            step = min(abs(remaining / move.cost), move.capacity)
            rates[move.donor] -= step / pairs[move.donor].weight
            rates[move.receiver] += step / pairs[move.receiver].weight
            remaining += step * move.cost
            if not remaining:
                return self.spent[i] + step, rates
        return None, None


def _gain(pairs, rates):
    return sum(r.weight * (r.off + q * r.slope) for r, q in zip(pairs, rates, strict=True))


def _distance(pairs, rates):
    return sum(r.weight * abs(q - r.rate) for r, q in zip(pairs, rates, strict=True)) / 2


def _common(pairs, groups):
    return {
        group: sum(pairs[i].weight * pairs[i].rate for i in ids) / sum(pairs[i].weight for i in ids)
        for group, ids in groups.items()
    }


def analyze(spec):
    """Bound control MAE minus candidate MAE under a weighted mass budget."""
    _fields(spec, "candidate control rows budgets")
    candidate, control = _name(spec["candidate"]), _name(spec["control"])
    if candidate == control:
        raise ValueError("Use distinct method names")
    if type(spec["budgets"]) is not list or not spec["budgets"]:
        raise ValueError("Give increasing budgets in [0, 1]")
    budgets = [_positive_or_zero(x) for x in spec["budgets"]]
    if budgets[-1] > 1 or any(b <= a for a, b in zip(budgets, budgets[1:])):
        raise ValueError("Give strictly increasing budgets in [0, 1]")
    pairs = _pairs(spec["rows"])
    groups = defaultdict(list)
    for i, row in enumerate(pairs):
        groups[row.group].append(i)
    common = _common(pairs, groups)
    standardized = [common[row.group] for row in pairs]
    observed = _gain(pairs, [row.rate for row in pairs])
    lower = _Curve(observed, _moves(pairs, groups, -1))
    upper = _Curve(observed, _moves(pairs, groups, 1))
    tie, witness = (lower if observed >= 0 else upper).first_tie(pairs)
    if witness is not None and (_gain(pairs, witness) or _distance(pairs, witness) != tie):
        raise ArithmeticError("Tie witness failed")

    def interval(budget):
        low, high = lower.at(budget), upper.at(budget)
        return dict(
            budget=_display(budget),
            lower=_display(low),
            upper=_display(high),
            includes_tie=low <= 0 <= high,
            both_rankings=low < 0 < high,
        )

    report = dict(
        schema=1,
        input_sha256=digest(spec),
        candidate=candidate,
        control=control,
        gain="control_mae_minus_candidate_mae",
        units=len({r.unit for r in pairs}),
        groups=len(groups),
        observed=_display(observed),
        standardized=dict(
            gain=_display(_gain(pairs, standardized)), **interval(_distance(pairs, standardized))
        ),
        bounds=[interval(b) for b in budgets],
        unrestricted=interval(F(1)),
        tie_budget=None if tie is None else _display(tie),
        tie_budget_exact=None if tie is None else _ratio(tie),
        rows=[
            dict(
                unit=r.unit,
                group=r.group,
                weight=_display(r.weight),
                observed_rate=_display(r.rate),
                common_rate=_display(standardized[i]),
                tie_rate=None if witness is None else _display(witness[i]),
                tie_rate_exact=None if witness is None else _ratio(witness[i]),
            )
            for i, r in enumerate(pairs)
        ],
    )
    return dict(report, pin=digest(report))
