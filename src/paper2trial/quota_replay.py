"""Freeze stratified priorities before inspecting paired development outcomes.

A unit consumes one slot if selected. Scores are per unit. Expected errors
and comparisons apply to this cohort under a no-interference assumption.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from fractions import Fraction
from itertools import combinations, product
from math import comb
from pathlib import Path
import re

from .allocation import _number
from .fetch import save_json
from .populations import _fields, _integer, _name
from .trials import digest
from .views import cell, num, table_page

MAX_DRAWS = 500000
MAX_EXACT_UNITS = 128


def _marginals(group, slots):
    """Missing priorities get the regional random rate. Fractional ties share the cutoff."""
    chance = Fraction(slots, len(group))
    visible = Counter(_number(r["priority"]) for r in group if r["priority"] is not None)
    left = chance * sum(visible.values())
    by_score = {}
    for score, size in sorted(visible.items(), reverse=True):
        take = min(Fraction(size), left)
        by_score[score] = take / size
        left -= take
    rates = {r["id"]: chance if r["priority"] is None else by_score[_number(r["priority"])] for r in group}
    if sum(rates.values()) != slots:
        raise ArithmeticError("Allocation failed to conserve slots")
    return rates, chance


def _design(spec):
    _fields(spec, "schema question metric direction seed strata units")
    if type(spec["schema"]) is not int or spec["schema"] != 1 or spec["direction"] not in ("min", "max"):
        raise ValueError("Expected schema 1 and a min or max metric")
    _integer(spec["seed"])
    question, metric = _name(spec["question"]), _name(spec["metric"])
    if any(type(spec[k]) is not list or not spec[k] for k in ("strata", "units")):
        raise ValueError("Declare nonempty strata and units")
    slots = {}
    groups = defaultdict(list)
    seen = set()
    for s in spec["strata"]:
        _fields(s, "id slots")
        tag = _name(s["id"])
        if tag in slots:
            raise ValueError("Repeated stratum")
        slots[tag] = _integer(s["slots"])
    for r in spec["units"]:
        _fields(r, "id stratum priority")
        key, tag = _name(r["id"]), _name(r["stratum"])
        if key in seen or tag not in slots:
            raise ValueError("Repeated unit or undeclared stratum")
        seen.add(key)
        if r["priority"] is not None:
            _number(r["priority"])
        groups[tag].append(dict(id=key, stratum=tag, priority=r["priority"]))
    ordered = {}
    rows = []
    for tag, k in sorted(slots.items()):
        g = sorted(groups[tag], key=lambda r: r["id"])
        if not g or k > len(g):
            raise ValueError("Missing stratum or too many slots")
        ordered[tag] = (g, k)
        rows.extend(g)
    return (
        dict(
            schema=1,
            question=question,
            metric=metric,
            direction=spec["direction"],
            seed=spec["seed"],
            strata=[dict(id=tag, slots=ordered[tag][1]) for tag in ordered],
            units=rows,
        ),
        ordered,
    )


def freeze(spec):
    """Build an order-invariant plan from enrollment data alone. Higher priority takes precedence."""
    fixed, groups = _design(spec)
    rates = []
    for g, k in groups.values():
        prob, chance = _marginals(g, k)
        for row in g:
            p = prob[row["id"]]
            rates.append(dict(id=row["id"], probability=str(p), uniform=str(chance)))
    plan = dict(design=fixed, rates=rates)
    return {**plan, "pin": digest(plan)}


def _outcomes(panel, plan):
    _fields(panel, "schema plan_pin split rows")
    if (
        type(panel["schema"]) is not int
        or panel["schema"] != 1
        or panel["plan_pin"] != plan["pin"]
        or panel["split"] != "valid"
        or type(panel["rows"]) is not list
    ):
        raise ValueError("Expected a validation panel bound to this frozen plan")
    result = {}
    for row in panel["rows"]:
        _fields(row, "id base extended base_support extended_support")
        key = _name(row["id"])
        if key in result:
            raise ValueError("Repeated outcome")
        fields = [row[k] for k in ("base", "extended", "base_support", "extended_support")]
        if all(v is None for v in fields):
            result[key] = None
            continue
        a, b, left, right = fields
        if left != right or type(left) is not str or not re.fullmatch("[0-9a-f]{64}", left):
            raise ValueError("Both outcomes need the same lowercase SHA-256 support digest")
        result[key] = (_number(a), _number(b))
    if set(result) != {row["id"] for row in plan["rates"]}:
        raise ValueError("Keep all enrolled units, including explicit missing pairs")
    if all(v is None for v in result.values()):
        raise ValueError("No observed pair")
    return result


def _count(groups, total, target):
    if total > MAX_DRAWS or sum(len(g) for g, k in groups) > MAX_EXACT_UNITS:
        raise ValueError("Exact enumeration exceeds its limit. Omit --count for exact bounds and means.")
    # Null outcomes are absent from the estimand but consume slots in every assignment.
    parts = [[sum(c, Fraction()) for c in combinations(g, k)] for g, k in groups]
    win = tie = 0
    for draw in product(*parts):
        alt = sum(draw, Fraction())
        win += target > alt
        tie += target == alt
    return dict(draws=total, better=win, tied=tie, worse=total - win - tie)


def _mean(values):
    return float(sum(values) / len(values)) if values else None


def evaluate(plan, panel, *, count=False):
    """Compare a predeclared policy with a uniform draw at the exact same stratum quotas."""
    _fields(plan, "design rates pin")
    if freeze(plan["design"]) != plan or type(count) is not bool:
        raise ValueError("Changed assignment or invalid counting option")
    design, groups = _design(plan["design"])
    outcomes = _outcomes(panel, plan)
    sign = 1 if design["direction"] == "max" else -1
    predictions, uniform, advantages, base_values = [], [], [], []
    observed_slots = uniform_slots = Fraction()
    best = worst = target = Fraction()
    regions, details, options = [], [], []
    total = 1
    for tag, (units, k) in groups.items():
        rates, chance = _marginals(units, k)
        local = []
        benefits = []
        used = Fraction()
        for u in units:
            key = u["id"]
            pair = outcomes[key]
            p = rates[key]
            line = dict(
                id=key, stratum=tag, priority=u["priority"], probability=float(p), uniform=float(chance)
            )
            if pair is None:
                benefits.append(Fraction())
                details.append(dict(line, base=None, extended=None, expected=None, gain=None))
                continue
            a, b = pair
            value = sign * (b - a)
            effect = (p - chance) * value
            benefits.append(value)
            base_values.append(a)
            predictions.append(a + p * (b - a))
            uniform.append(a + chance * (b - a))
            target += p * value
            used += p
            local.append(effect)
            advantages.append(effect)
            details.append(
                dict(
                    line,
                    base=float(a),
                    extended=float(b),
                    expected=float(predictions[-1]),
                    gain=float(effect),
                )
            )
        observed_slots += used
        uniform_slots += len(local) * chance
        regions.append(
            dict(
                id=tag,
                slots=k,
                units=len(units),
                observed=len(local),
                observed_slots=float(used),
                gain=_mean(local),
            )
        )
        ordered = sorted(benefits)
        best += sum(ordered[len(ordered) - k :])
        worst += sum(ordered[:k])
        if count:
            total *= comb(len(units), k)
            if total > MAX_DRAWS or len(details) > MAX_EXACT_UNITS:
                raise ValueError("Too many allocations for --count")
            options.append((benefits, k))
    n = len(advantages)
    total_gain = sum(advantages)
    low, high = (
        (None, None)
        if n == 1
        else (
            float((total_gain - max(advantages)) / (n - 1)),
            float((total_gain - min(advantages)) / (n - 1)),
        )
    )
    summary = dict(
        units=len(details),
        observed=n,
        slots=sum(x["slots"] for x in regions),
        observed_slots=float(observed_slots),
        uniform_observed_slots=float(uniform_slots),
        expected=_mean(predictions),
        uniform=_mean(uniform),
        gain=_mean(advantages),
        best_score=float((sum(base_values) + sign * best) / n),
        worst_score=float((sum(base_values) + sign * worst) / n),
        leave_one_low=low,
        leave_one_high=high,
        missing_priority=sum(row["priority"] is None for row in details),
    )
    enumeration = _count(options, total, target) if count else None
    result = dict(
        plan_pin=plan["pin"],
        panel_sha=digest(panel),
        question=design["question"],
        metric=design["metric"],
        direction=design["direction"],
        summary=summary,
        strata=regions,
        rows=details,
        enumeration=enumeration,
    )
    return {**result, "pin": digest(result)}


def _folder(path: Path):
    path.mkdir(parents=True, exist_ok=True)
    if any(path.iterdir()):
        raise ValueError("Use an empty output folder")


def save_plan(plan, folder):
    if freeze(plan["design"]) != plan:
        raise ValueError("Plan changed before export")
    _folder(folder)
    save_json(folder / "plan.json", plan)


def export(result, folder, lang="en"):
    if digest({k: v for k, v in result.items() if k != "pin"}) != result["pin"]:
        raise ValueError("Report changed before export")
    zh = lang == "zh"
    labels = (
        ["可评分", "名额", "排序方案", "同预算抽签", "平均收益"]
        if zh
        else ["Observed", "Slots", "Priority", "Uniform", "Mean gain"]
    )
    s = result["summary"]
    stats = list(
        zip(
            labels,
            [
                f"{s['observed']} / {s['units']}",
                s["slots"],
                *[f"{s[k]:.6g}" for k in ["expected", "uniform", "gain"]],
            ],
        )
    )
    heads = (
        ["组", "单位", "优先分", "获选概率", "抽签概率", "原方案", "延长后", "预期分数", "较抽签收益"]
        if zh
        else ["Stratum", "Unit", "Priority", "Chance", "Uniform", "Base", "Extended", "Expected", "Gain"]
    )
    rows = [
        [
            cell(row["stratum"]),
            cell(row["id"]),
            *[
                num(row[k], 6)
                for k in ("priority", "probability", "uniform", "base", "extended", "expected")
            ],
            num(row["gain"], 6, True),
        ]
        for row in result["rows"]
    ]
    note = (
        "正数有利。缺失结局仍占名额，只对可评分单位取均值。每次删除一个单位时保留原分配。抽签计数只描述本批数据。"
        if zh
        else "Positive gains favor the policy. Missing pairs still consume slots. Means cover observed pairs only. Omission keeps assignments fixed. Counts describe this cohort."
    )
    if c := result["enumeration"]:
        note += (
            f" 方案优于 {c['better']} 组，持平 {c['tied']} 组，劣于 {c['worse']} 组。"
            if zh
            else f" The policy beats {c['better']} draws, ties {c['tied']} and loses to {c['worse']}."
        )
    title = "相同名额下的分配回放" if zh else "Priority under fixed quotas"
    page = table_page(
        title,
        result["question"],
        stats,
        heads,
        rows,
        lang=lang,
        footer=note + " " + result["metric"] + " " + result["direction"] + " " + result["pin"],
    )
    _folder(folder)
    save_json(folder / "replay.json", result)
    (folder / "replay.html").write_text(page, encoding="utf8")
