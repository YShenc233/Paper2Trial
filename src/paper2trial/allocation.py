"""Sharp finite-cohort bounds when a service is enabled for h of n groups.

Each group switches as a whole. Equal case weights within a group and
equal group weights across the cohort are part of the estimand. No model
selection, missing-value imputation or assumptions about other groups.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from fractions import Fraction
from itertools import accumulate
from math import comb, isfinite
from pathlib import Path
import re

from .fetch import save_json
from .populations import _fields, _integer, _name
from .trials import digest
from .views import cell, num, table_page


def _number(x):
    if type(x) not in (int, float) or abs(x) > 1e100 or not isfinite(x):
        raise ValueError("Scores must be finite numbers with absolute value at most 1e100")
    return Fraction(str(x))


def _check(spec):
    _fields(spec, "schema question candidate reference metric direction budget seed cases observations")
    if type(spec["schema"]) is not int or spec["schema"] != 1:
        raise ValueError("Unsupported allocation schema")
    for field in ("question", "candidate", "reference", "metric", "budget"):
        _name(spec[field])
    candidate, reference = map(_name, (spec["candidate"], spec["reference"]))
    if candidate == reference or spec["direction"] not in ("min", "max"):
        raise ValueError("Need distinct methods and a min or max metric")
    _integer(spec["seed"])
    if any(type(spec[k]) is not list or not spec[k] for k in ("cases", "observations")):
        raise ValueError("Expected a declared cohort and validation outcomes")
    manifest = {}
    for row in spec["cases"]:
        _fields(row, "id group support")
        key = _name(row["id"])
        stamp = row["support"]
        if key in manifest or type(stamp) is not str or not re.fullmatch("[0-9a-f]{64}", stamp):
            raise ValueError("Repeated case or invalid evaluation support digest")
        manifest[key] = (_name(row["group"]), stamp)
    scores = {}
    for row in spec["observations"]:
        _fields(row, "case support enabled method score seed budget split test_read")
        key, method = _name(row["case"]), _name(row["method"])
        if row["test_read"] is not False or row["split"] != "valid":
            raise ValueError("Expected validation only, with no test access")
        if key not in manifest or row["support"] != manifest[key][1]:
            raise ValueError("Unknown case or changed evaluation support")
        if _integer(row["seed"]) != spec["seed"] or row["budget"] != spec["budget"]:
            raise ValueError("Unequal budget or seed")
        on = row["enabled"]
        if type(on) is not bool or method not in (candidate, reference):
            raise ValueError("Unknown method or service condition")
        tag = key, on, method
        if tag in scores:
            raise ValueError("Duplicate observation")
        scores[tag] = _number(row["score"])
    if len(scores) != 4 * len(manifest):
        raise ValueError("Incomplete paired design. Keep failures in the trial ledger")
    grouped = defaultdict(list)
    sign = 1 if spec["direction"] == "min" else -1
    for key, (group, _) in manifest.items():
        grouped[group].append(
            [sign * (scores[key, on, reference] - scores[key, on, candidate]) for on in (False, True)]
        )
    pairs = []
    for rows in grouped.values():
        off, on = zip(*rows)
        pairs.append((sum(off) / len(rows), sum(on) / len(rows)))
    return pairs


def _edge(pairs, high):
    """All full and delete-one extremes after one sort by the paired change."""
    order = sorted(pairs, key=lambda x: x[1] - x[0], reverse=high)
    n = len(order)
    base = sum(b for b, _ in order)
    prefix = list(accumulate((a - b for b, a in order), initial=Fraction(0)))
    full = [(base + s) / n for s in prefix]
    if n == 1:
        return full, []
    extreme = min if high else max
    best = max if high else min
    # Dropping an enabled unit opens a place for the next unit. Dropping
    # a disabled one leaves the selected prefix unchanged. h is held fixed.
    off = list(accumulate((b for b, _ in reversed(order)), extreme))[::-1]
    on = list(accumulate((a for _, a in order), extreme))
    deleted = []
    for h in range(n):
        value = base + prefix[h] - off[h]
        if h:
            value = best(value, base + prefix[h + 1] - on[h - 1])
        deleted.append(value / (n - 1))
    return full, deleted


def _subsets(values):
    groups = [[Fraction(0)]]
    for value in values:
        groups.append([])
        for i in range(len(groups) - 1, 0, -1):
            groups[i].extend(x + value for x in groups[i - 1])
    return groups


def _counts(pairs):
    """Exact strict wins and ties via two halves, without visiting all allocations."""
    n = len(pairs)
    if n > 30:
        raise ValueError("Exact counting supports at most 30 groups. Omit --count for bounds only")
    initial = sum(b for b, _ in pairs)
    gains = [a - b for b, a in pairs]
    left = _subsets(gains[: n // 2])
    right = _subsets(gains[n // 2 :])
    for group in right:
        group.sort()
    wins, ties = [0] * (n + 1), [0] * (n + 1)
    for i, group in enumerate(left):
        for value in group:
            threshold = -initial - value
            for j, other in enumerate(right):
                top = bisect_right(other, threshold)
                wins[i + j] += len(other) - top
                ties[i + j] += top - bisect_left(other, threshold)
    return [(comb(n, h), wins[h], ties[h]) for h in range(n + 1)]


def _decimal(x):
    # Retain sign flags separately. An unusually small exact contrast may
    # round to zero for display, it must never become a tie in the count.
    return None if x is None else float(x)


def analyze(spec, *, count=False):
    pairs = _check(spec)
    n = len(pairs)
    low, drop_low = _edge(pairs, False)
    high, drop_high = _edge(pairs, True)
    counts = _counts(pairs) if count else None
    rows = []
    for h in range(n + 1):
        expected = (low[0] * (n - h) + low[-1] * h) / n
        row = dict(
            enabled=h,
            low=_decimal(low[h]),
            mean=_decimal(expected),
            high=_decimal(high[h]),
            always_wins=low[h] > 0,
            can_win=high[h] > 0,
            positive_mean=expected > 0,
            drop_low=_decimal(drop_low[h]) if h < len(drop_low) else None,
            drop_high=_decimal(drop_high[h]) if h < len(drop_high) else None,
            drop_always_wins=drop_low[h] > 0 if h < len(drop_low) else None,
        )
        if counts is not None:
            total, wins, ties = counts[h]
            row.update(allocations=total, wins=wins, ties=ties, win_fraction=wins / total)
        rows.append(row)
    summary = dict(
        groups=n,
        cases=len(spec["cases"]),
        all_coverage_wins=all(r["always_wins"] for r in rows),
        all_deletions_win=all(x > 0 for x in drop_low) if drop_low else None,
        counted=bool(count),
    )
    result = dict(
        schema=1,
        input_digest=digest(spec),
        summary=summary,
        study={
            key: spec[key]
            for key in ("question", "candidate", "reference", "metric", "direction", "budget", "seed")
        },
        rows=rows,
    )
    return dict(**result, pin=digest(result))


def export(result, folder: Path, lang="en"):
    if result.get("pin") != digest({k: v for k, v in result.items() if k != "pin"}):
        raise ValueError("Changed allocation result")
    zh = lang == "zh"
    study = result["study"]
    info = result["summary"]
    title = "覆盖哪些组会改变结论？" if zh else "Does it matter which groups have access?"
    heads = (
        ["覆盖组数", "下界", "随机均值", "上界", "任意分配均胜", "去一组下界", "去一组上界"]
        if zh
        else [
            "Enabled",
            "Lower",
            "Uniform mean",
            "Upper",
            "Always wins",
            "Omit one, lower",
            "Omit one, upper",
        ]
    )
    if info["counted"]:
        heads += (
            ["分配数", "胜", "平", "胜出占比"] if zh else ["Allocations", "Wins", "Ties", "Win fraction"]
        )
    rows = []
    for r in result["rows"]:
        label = ("是" if zh else "Yes") if r["always_wins"] else ("否" if zh else "No")
        row = [
            num(r["enabled"]),
            *[num(r[k], 6, True) for k in ("low", "mean", "high")],
            cell(label),
            *[num(r[k], 6, True) for k in ("drop_low", "drop_high")],
        ]
        if info["counted"]:
            row.extend([num(r["allocations"]), num(r["wins"]), num(r["ties"]), num(r["win_fraction"], 6)])
        rows.append(row)
    note = (
        "正数对候选有利。组内案例等权，组间等权。去一组后维持原覆盖数量。分配比例只描述本组验证记录，无法估计新组的成功概率。"
        if zh
        else "Positive favors the candidate. Average cases within groups, then weight groups equally. Omission keeps the enabled count fixed. Allocation fractions describe this cohort only, with no inference for new groups."
    )
    labels = (
        ["候选", "对照", "指标", "组数", "案例数"]
        if zh
        else ["Candidate", "Reference", "Metric", "Groups", "Cases"]
    )
    stats = list(
        zip(
            labels, [study["candidate"], study["reference"], study["metric"], info["groups"], info["cases"]]
        )
    )
    page = table_page(
        title, study["question"], stats, heads, rows, lang=lang, footer=note + " " + result["pin"]
    )
    folder.mkdir(parents=True, exist_ok=True)
    if any(folder.iterdir()):
        raise ValueError("Use an empty output folder")
    save_json(folder / "allocation.json", result)
    (folder / "allocation.html").write_text(page, encoding="utf-8")
