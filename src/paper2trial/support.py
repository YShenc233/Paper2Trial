"""Finite-population TRAIN support under fixed quotas.

Input rows aggregate the numbers of positives in complete, equally sized
blocks. Each stratum is sampled uniformly without replacement and different
strata use independent draws. No independent-timestamp assumption is made.
"""

from __future__ import annotations

from collections import Counter
from math import comb, fsum, log10
from pathlib import Path

from .fetch import save_json
from .trials import digest

MAX_DRAW = 4096
MAX_THRESHOLD = 128
MAX_POPULATION = 10_000_000


def _object(value, keys):
    if not isinstance(value, dict) or set(value) != set(keys.split()):
        raise ValueError(f"Expected fields {keys}")
    return value


def _number(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"Integer required in [{low}, {high}]")
    return value


def _label(value):
    if (
        not isinstance(value, str)
        or value != value.strip()
        or not 1 <= len(value) <= 160
        or not value.isprintable()
    ):
        raise ValueError("Use a short printable identifier")
    return value


def _list(value, limit):
    if not isinstance(value, list) or not 1 <= len(value) <= limit:
        raise ValueError(f"Expected a nonempty list with at most {limit} items")
    return value


def _stratum(row, capacity):
    _object(row, "counts draw")
    histogram = Counter()
    for entry in _list(row["counts"], 100000):
        if not isinstance(entry, list) or len(entry) != 2:
            raise ValueError("Each bin must be [positive count, number of blocks]")
        x = _number(entry[0], 0, capacity)
        if x in histogram:
            raise ValueError("Merge repeated count bins")
        histogram[x] = _number(entry[1], 1, MAX_POPULATION)
    n = _number(sum(histogram.values()), 1, MAX_POPULATION)
    k = _number(row["draw"], 0, min(n, MAX_DRAW))
    return histogram, n, k


def _ways(hist, k, limit):
    """Count selections with score below limit by their total score.

    Extract the coefficient of z**k in the product of (1+z*t**j)**freq[j].
    Skip positive j >= limit. Add zero-score units only at the end so the
    number of intermediate states is bounded even for a large draw.
    """
    states = {(0, 0): 1}
    for x, n in sorted(hist.items()):
        if not 0 < x < limit:
            continue
        multiplicity = [comb(n, v) for v in range(min(n, k, (limit - 1) // x) + 1)]
        new = Counter()
        for (used, score), weight in states.items():
            cap = min(k - used, (limit - 1 - score) // x, len(multiplicity) - 1)
            for take in range(cap + 1):
                new[used + take, score + x * take] += weight * multiplicity[take]
        states = new
    zeros = hist.get(0, 0)
    complete = {i: comb(zeros, k - i) for i in {state[0] for state in states} if 0 <= k - i <= zeros}
    result = Counter()
    for (used, score), weight in states.items():
        if used in complete:
            result[score] += weight * complete[used]
    return result


def _below(strata, limit, capacity, complement=False):
    if not limit:
        return 0
    current = {0: 1}
    for hist, _, k in strata:
        if not k:
            continue
        counts = {capacity - x if complement else x: n for x, n in hist.items()}
        choices = _ways(counts, k, limit)
        merged = Counter()
        for a, weight in current.items():
            for b, mass in choices.items():
                if a + b < limit:
                    merged[a + b] += weight * mass
        if not merged:
            return 0
        current = merged
    return sum(current.values())


def _chance(n, d):
    if not 0 <= n <= d:
        raise ArithmeticError("Incorrect probability")
    return dict(
        value=n / d, log10=None if not n else log10(n) - log10(d), impossible=n == 0, certain=n == d
    )


def _design(name, strata, total, capacity, positive, negative):
    draw = _number(sum(k for h, n, k in strata), 1, MAX_DRAW)
    ways = empty = 1
    for hist, n, k in strata:
        ways *= comb(n, k)
        empty *= comb(hist.get(0, 0), k)
    low = _below(strata, positive, capacity)
    high = _below(strata, negative, capacity, True)
    # A shortage on both sides cannot overlap for a feasible total.
    insufficient = ways if positive + negative > capacity * draw else low + high
    return dict(
        name=name,
        blocks=draw,
        groups=len(strata),
        population=total,
        zero_inclusion=sum(n for h, n, k in strata if not k),
        expected_active=fsum(k * (n - h[0]) / n for h, n, k in strata),
        expected_positives=fsum(k * sum(x * f for x, f in h.items()) / n for h, n, k in strata),
        no_activity=_chance(empty, ways),
        positive_short=_chance(low, ways),
        negative_short=_chance(high, ways),
        unsupported=_chance(insufficient, ways),
        supported=_chance(ways - insufficient, ways),
    )


def audit(spec):
    """Compare designs on a single declared TRAIN population at equal cost."""
    _object(spec, "split population_id capacity positive negative designs")
    if spec["split"] != "train":
        raise ValueError("This retrospective diagnostic accepts TRAIN counts only")
    population = _label(spec["population_id"])
    capacity = _number(spec["capacity"], 1, 10_000_000)
    positive = _number(spec["positive"], 0, MAX_THRESHOLD)
    negative = _number(spec["negative"], 0, MAX_THRESHOLD)
    if not (positive or negative):
        raise ValueError("Declare a support requirement")
    rows = []
    reference = None
    seen = set()
    for item in _list(spec["designs"], 200):
        _object(item, "name strata")
        name = _label(item["name"])
        if name in seen:
            raise ValueError("Design names must be unique")
        seen.add(name)
        strata = [_stratum(row, capacity) for row in _list(item["strata"], MAX_DRAW)]
        all_counts = Counter()
        for hist, n, k in strata:
            all_counts.update(hist)
        if reference is not None and reference != all_counts:
            raise ValueError("The population histogram must match across designs")
        reference = all_counts
        total = _number(sum(reference.values()), 1, MAX_POPULATION)
        if rows and sum(k for h, n, k in strata) != rows[0]["blocks"]:
            raise ValueError("Compare equal block budgets")
        rows.append(_design(name, strata, total, capacity, positive, negative))
    result = dict(
        schema=1,
        split="train",
        population_id=population,
        input_sha256=digest(spec),
        capacity=capacity,
        positive=positive,
        negative=negative,
        population=rows[0]["population"],
        budget=rows[0]["blocks"],
        active=rows[0]["population"] - reference[0],
        designs=rows,
    )
    return {**result, "pin": digest(result)}


def verify(report, spec, *, pin):
    expected = audit(spec)
    if expected["pin"] != pin or digest(expected) != digest(report):
        raise ValueError("Input, result or pin changed")
    return expected


def export(report, target: Path, lang="en"):
    from .views import cell, num, table_page

    if target.exists() and any(target.iterdir()):
        raise ValueError("Use a fresh support directory")
    zh = lang == "zh"

    def probability(q):
        if q["impossible"]:
            return num(0)
        if q["certain"]:
            return num(100)
        p = q["value"] * 100
        if p < 0.0001:
            return cell("<0.0001", "num", p)
        if p > 99.9999:
            return cell(">99.9999", "num", p)
        return num(p, 4)

    rows = []
    for rec in report["designs"]:
        rows.append(
            [
                cell(rec["name"]),
                num(rec["groups"]),
                num(rec["zero_inclusion"]),
                num(rec["expected_active"], 2),
                num(rec["expected_positives"], 2),
                *(
                    probability(rec[k])
                    for k in ("no_activity", "positive_short", "negative_short", "unsupported")
                ),
            ]
        )
    title = "抽取这些块，够训练吗？" if zh else "Will a draw support training?"
    subtitle = (
        f"回顾训练池 {report['population_id']}。至少需要 {report['positive']} 个正例、{report['negative']} 个负例。"
        if zh
        else f"TRAIN pool {report['population_id']}. Require at least {report['positive']} positives and {report['negative']} negatives."
    )
    head = (
        [
            "抽样策略",
            "分层数",
            "无抽中机会的块",
            "预计含正例块",
            "预计正例数",
            "无正例 %",
            "正例不足 %",
            "负例不足 %",
            "任一不足 %",
        ]
        if zh
        else [
            "Design",
            "Strata",
            "Excluded blocks",
            "Expected active blocks",
            "Expected positives",
            "No positives %",
            "Too few positives %",
            "Too few negatives %",
            "Either short %",
        ]
    )
    stats = [
        ("总体块数" if zh else "Blocks", report["population"]),
        ("含正例块" if zh else "Active blocks", report["active"]),
        ("每块样本" if zh else "Per block", report["capacity"]),
        ("抽取块数" if zh else "Budget", report["budget"]),
    ]
    footer = (
        "在每层内部等概率无放回抽样，各层独立。需要完整训练池的回顾性统计，无法据此推断实际部署成功率或预测精度。"
        if zh
        else "Uniform draws without replacement inside independent strata. Requires retrospective TRAIN counts. No accuracy or deployment guarantee."
    )
    html = table_page(title, subtitle, stats, head, rows, lang=lang, footer=footer)
    save_json(target / "support.json", report)
    (target / "support.html").write_text(html, encoding="utf-8")
