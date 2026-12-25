"""Exact moments for uniform, unfiltered TRAIN matchings with a fixed eligibility graph.

Rejection means using a fallback on an inadmissible pair. The sampler
neither retries a draw nor reorders the examples after a rejection.
"""

from __future__ import annotations

from bisect import bisect_left
from collections import Counter
from fractions import Fraction
import math
from pathlib import Path

from .fetch import save_json
from .populations import _fields, _integer, _name
from .trials import digest
from .views import cell, num, table_page


def _breaks(hist):
    count = total = 0
    for degree in sorted(hist, reverse=True):
        count += hist[degree]
        total += hist[degree] * degree
        yield count, total


def _right(hist):
    """Prefix information for sum of min(k, degree) over a descending suffix."""
    keys = sorted(hist)
    counts = [0]
    sums = [0]
    for k in keys:
        counts.append(counts[-1] + hist[k])
        sums.append(sums[-1] + k * hist[k])

    def value(k, skip):
        i = bisect_left(keys, k)
        available = counts[-1] - skip
        if available <= counts[i]:
            # For suffix queries we know how many high terms were removed,
            # but not the partial low sum. The caller uses the prefix total.
            return None
        return sums[i] + (available - counts[i]) * k

    return sums[-1], value


def _within(hist):
    """Reduced Erdős–Gallai test for one simple graph."""
    total, cap = _right(hist)
    if total % 2:
        raise ValueError("Odd within-group degree sum")
    for k, prefix in _breaks(hist):
        tail = cap(k, k)
        if prefix > k * (k - 1) + (total - prefix if tail is None else tail):
            raise ValueError("Impossible within-group degrees")


def _across(a, b):
    """Reduced Gale–Ryser test for the cross-group bipartite graph."""
    total, cap = _right(b)
    if sum(k * v for k, v in a.items()) != total:
        raise ValueError("Unequal cross-group degree sums")
    for k, prefix in _breaks(a):
        bound = cap(k, 0)
        if prefix > (total if bound is None else bound):
            raise ValueError("Impossible cross-group degrees")


def _validate(rows):
    if type(rows) is not list or not rows:
        raise ValueError("Provide nonempty rows of typed degrees")
    within = [Counter(), Counter()]
    across = [Counter(), Counter()]
    seen = set()
    n = positive = 0
    for row in rows:
        if type(row) is not list or len(row) != 4:
            raise ValueError("Use [flag, flagged neighbors, other neighbors, multiplicity]")
        label, on, off, freq = map(_integer, row)
        if label > 1 or freq == 0 or (label, on, off) in seen:
            raise ValueError("Use binary flags and distinct nonempty degree classes")
        seen.add((label, on, off))
        within[label][on if label else off] += freq
        across[label][off if label else on] += freq
        positive += freq * label
        n += freq
    if n % 2 or n < 2 or n >= 2**63:
        raise ValueError("Need an even number of at least two TRAIN items")
    for dist in within:
        _within(dist)
    _across(*across)
    return n, positive


def _fraction(value):
    return dict(fraction=[value.numerator, value.denominator], value=float(value))


def _ever(d, n, rounds):
    if d == n - 1:
        return 1.0
    if not d:
        return 0.0
    p = d / (n - 1)
    return 1.0 if p >= 1 else -math.expm1(rounds * math.log1p(-p))


def _moments(n, rounds, total, squares, incident):
    # Sum of products for ordered pairs of disjoint edges.
    cross = total**2 + squares - incident
    if cross < 0 or (n == 2 and cross):
        raise ValueError("Inconsistent graph moments")
    expectation = Fraction(total, n - 1)
    second = Fraction(squares, n - 1)
    if n > 2:
        second += Fraction(cross, (n - 1) * (n - 3))
    variance = second - expectation**2
    if variance < 0:
        raise ValueError("Negative matching variance")
    return dict(
        total_weight=total,
        squared_weight=squares,
        squared_incidence=incident,
        mean=_fraction(expectation),
        variance=_fraction(variance),
        total_mean=_fraction(rounds * expectation),
        total_variance=_fraction(rounds * variance),
    )


def _design(item, rounds):
    _fields(item, "name types")
    name = _name(item["name"])
    rows = item["types"]
    n, flagged = _validate(rows)
    within = between = other = all_sq = salient_sq = vertices_sq = 0
    isolated = isolated_on = 0
    for label, on, off, count in rows:
        d = on + off
        if label:
            within += on * count
            between += off * count
        else:
            other += off * count
        all_sq += count * d * d
        salient_sq += count * (d if label else on) ** 2
        vertices_sq += count * (2 * on + off if label else on) ** 2
        if not d:
            isolated += count
            isolated_on += count * label
    inside = within // 2
    incident = inside + between
    edges = incident + other // 2
    exposed = 2 * inside + between
    seen = math.fsum(count * _ever(on + off, n, rounds) for label, on, off, count in rows if label)
    return dict(
        name=name,
        n=n,
        flagged=flagged,
        degree_classes=len(rows),
        never_eligible=isolated,
        never_eligible_flagged=isolated_on,
        eligible_pairs=_moments(n, rounds, edges, edges, all_sq),
        flagged_pairs=_moments(n, rounds, incident, incident, salient_sq),
        flagged_items=_moments(n, rounds, exposed, 4 * inside + between, vertices_sq),
        flagged_rate=_fraction(Fraction(exposed, (n - 1) * flagged)) if flagged else None,
        distinct_pairs=edges * _ever(1, n, rounds),
        distinct_flagged_items=seen,
        distinct_fraction=seen / flagged if flagged else None,
    )


def analyze(spec):
    _fields(spec, "schema split population rounds designs")
    if type(spec["schema"]) is not int or spec["schema"] != 1 or spec["split"] != "train":
        raise ValueError("Only schema 1 on the TRAIN split is accepted")
    rounds = _integer(spec["rounds"])
    if not rounds or type(spec["designs"]) is not list or not spec["designs"]:
        raise ValueError("Specify positive rounds and nonempty designs")
    population = _name(spec["population"])
    designs = [_design(item, rounds) for item in spec["designs"]]
    if len({d["name"] for d in designs}) != len(designs):
        raise ValueError("Duplicate design name")
    if len({(d["n"], d["flagged"]) for d in designs}) != 1:
        raise ValueError("Counts of TRAIN items and flags must match")
    data = dict(
        schema=1,
        split="train",
        population=population,
        plan=digest(spec),
        assumptions=[
            "independent uniform perfect matchings",
            "one fixed undirected eligibility graph per design",
            "no replacement of rejected pairs",
        ],
        rounds=rounds,
        n=designs[0]["n"],
        flagged=designs[0]["flagged"],
        designs=designs,
    )
    return dict(data, pin=digest(data))


def export(report, folder: Path, lang="en"):
    zh = lang == "zh"
    title = "随机配对时，哪些训练样本总被排除？" if zh else "Which examples never find an eligible partner?"
    subtitle = (
        "每轮均匀随机配成不相交的样本对。不合格的配对按预案回退，不重新抽取。表中均值、方差按单轮计算。末列是全部轮次的去重期望数。"
        if zh
        else "Each round pairs every item once, uniformly at random. Disallowed pairs use a fallback without redrawing. Means and variances are per round. The last column counts expected distinct flagged items across all rounds."
    )
    stats = ("总体", "轮数", "训练样本", "关注样本") if zh else ("Population", "Rounds", "Items", "Flagged")
    labels = (
        (
            "方案",
            "合格对均值",
            "含关注样本对均值",
            "关注样本获配均值",
            "获配方差",
            "获配比例",
            "永远无法获配的关注样本",
            "预计曾获配的关注样本",
        )
        if zh
        else (
            "Design",
            "Eligible pairs",
            "Pairs with flags",
            "Matched flags",
            "Variance of matched flags",
            "Fraction matched",
            "Flags with no partner",
            "Distinct flags ever matched",
        )
    )
    data = []
    for row in report["designs"]:
        active = row["flagged_items"]
        ratio = row["flagged_rate"]
        data.append(
            [
                cell(row["name"]),
                num(row["eligible_pairs"]["mean"]["value"], 4),
                num(row["flagged_pairs"]["mean"]["value"], 4),
                num(active["mean"]["value"], 4),
                num(active["variance"]["value"], 5),
                num(ratio["value"] if ratio else None, 5),
                num(row["never_eligible_flagged"]),
                num(row["distinct_flagged_items"], 4),
            ]
        )
    foot = (
        "这里只计算配对机会。实际替换是否改变了输入、是否改善预测，需要另外核对。"
        if zh
        else "This audit concerns opportunities to pair. Measure actual input changes and predictive outcomes separately."
    )
    parts = [report["population"], report["rounds"], report["n"], report["flagged"]]
    html = table_page(title, subtitle, list(zip(stats, parts)), labels, data, lang=lang, footer=foot)
    folder.mkdir(exist_ok=True, parents=True)
    save_json(folder / "matching.json", report)
    (folder / "matching.html").write_text(html, encoding="utf8")
