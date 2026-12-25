"""Exact bounded stratified allocation from a partial ordering of residual SDs.

Costs are normalized by (sum N_i S_i / N)^2 / K, not by a fitted
variance. The correctness of the declared partial order is a hypothesis.
See the scope, proof and counterexamples in docs/ordinal.md.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from math import gcd
from pathlib import Path

from .fetch import save_json
from .populations import _fields, _integer, _name
from .trials import digest
from .views import cell, num, table_page


@dataclass(frozen=True)
class _Bounds:
    sizes: tuple[int, ...]
    lo: tuple[int, ...]
    hi: tuple[int, ...]
    k: int
    order: str
    finite: bool


def _parse(spec):
    _fields(spec, "schema order budget finite strata")
    rows = spec["strata"]
    if type(spec["schema"]) is not int or spec["schema"] != 1 or type(rows) is not list or not rows:
        raise ValueError("Expected nonempty version 1 strata")
    if type(spec["finite"]) is not bool or spec["order"] not in ("ranked", "adjacent", "unknown"):
        raise ValueError("Use ranked, adjacent or unknown and a Boolean finite flag")
    names, sizes, lo, hi = [], [], [], []
    for row in rows:
        _fields(row, "name size lower upper")
        names.append(_name(row["name"]))
        n, lower, upper = (_integer(row[x]) for x in ("size", "lower", "upper"))
        if n < 2 or not 1 <= lower <= upper <= n:
            raise ValueError("Require size >=2 and 1 <= lower <= upper <= size")
        sizes.append(n)
        lo.append(lower)
        hi.append(upper)
    k = _integer(spec["budget"])
    if len(names) != len(set(names)) or not sum(lo) <= k <= sum(hi):
        raise ValueError("Duplicate names or impossible budget")
    # Tighten individual ranges before forming the common denominator.
    a, b = sum(lo), sum(hi)
    low = tuple(max(lower, k - b + upper) for lower, upper in zip(lo, hi))
    high = tuple(min(upper, k - a + lower) for lower, upper in zip(lo, hi))
    return names, _Bounds(tuple(sizes), low, high, k, spec["order"], spec["finite"])


def _vertices(h, order):
    for i in range(h):
        if order == "unknown":
            yield (i,)
            continue
        yield tuple(range(i, h))
        if order == "adjacent" and i + 1 < h:
            yield (i, *range(i + 2, h))


def _losses(cfg, counts):
    costs = [Fraction(n * n, c) - (n if cfg.finite else 0) for n, c in zip(cfg.sizes, counts)]
    for indices in _vertices(len(counts), cfg.order):
        size = sum(cfg.sizes[j] for j in indices)
        yield cfg.k * sum(costs[j] for j in indices) / (size * size), indices


def worst(spec, counts):
    """Return an exact normalized maximum and one attaining set of strata."""
    names, cfg = _parse(spec)
    if (
        not isinstance(counts, (list, tuple))
        or len(counts) != len(names)
        or any(
            type(c) is not int or not lower <= c <= upper for c, lower, upper in zip(counts, cfg.lo, cfg.hi)
        )
        or sum(counts) != cfg.k
    ):
        raise ValueError("Counts must obey every bound and exhaust the budget")
    value, indices = max(_losses(cfg, counts))
    return value, [names[j] for j in indices]


def _frontier(pool, order):
    """Future constraints can see only the current suffix cost and the one after it."""
    pool.sort()
    if order != "adjacent":
        return pool[:1]
    front = []
    for item in pool:
        if not front or item[1] < front[-1][1]:
            front.append(item)
    return front


class _Search:
    def __init__(self, cfg):
        self.cfg = cfg
        self.scale = 1
        for lower, upper in zip(cfg.lo, cfg.hi):
            for n in range(lower, upper + 1):
                self.scale = self.scale // gcd(n, self.scale) * n
        self.costs = [
            [
                (n, self.scale // n * size * (size - n if cfg.finite else size))
                for n in range(lower, upper + 1)
            ]
            for size, lower, upper in zip(cfg.sizes, cfg.lo, cfg.hi)
        ]

    def find(self, limit=None):
        """Minimum total cost among allocations strictly below the supplied bound."""
        cfg = self.cfg
        dp = {0: [(0, 0, ())]}
        # Track reachable budgets for all preceding strata.
        left_lo, left_hi = sum(cfg.lo), sum(cfg.hi)
        tail_size = 0
        for i in range(len(cfg.sizes) - 1, -1, -1):
            left_lo -= cfg.lo[i]
            left_hi -= cfg.hi[i]
            tail_size += cfg.sizes[i]
            window = tail_size if cfg.order != "unknown" else cfg.sizes[i]
            skip = tail_size - (cfg.sizes[i + 1] if i + 1 < len(cfg.sizes) else 0)
            if limit is not None:
                # All costs in the recurrence are already multiplied by scale.
                top = limit.numerator * self.scale
                bottom = limit.denominator * cfg.k
                ceiling = (top * window * window - 1) // bottom
                second = (top * skip * skip - 1) // bottom
            candidates = {}
            for used, front in dp.items():
                for n, c in self.costs[i]:
                    new = used + n
                    if not left_lo <= cfg.k - new <= left_hi:
                        continue
                    for tail, following, counts in front:
                        total = c + tail
                        if limit is not None:
                            check = c if cfg.order == "unknown" else total
                            if check > ceiling:
                                break
                            if cfg.order == "adjacent" and c + following > second:
                                continue
                        candidates.setdefault(new, []).append((total, tail, (n, *counts)))
                        # Holding n fixed, a later feasible suffix is dominated.
                        break
            if not candidates:
                return None
            dp = {k: _frontier(v, cfg.order) for k, v in candidates.items()}
        return dp[cfg.k][0][2]


@lru_cache(maxsize=256)
def _optimum(cfg):
    solver = _Search(cfg)
    counts = solver.find()
    limit = max(_losses(cfg, counts))[0]
    low = Fraction(0)
    passes = 0
    while True:
        # A negative answer at the incumbent itself is the certificate.
        passes += 1
        improvement = solver.find(limit)
        if improvement is None:
            return counts, limit, passes
        new = max(_losses(cfg, improvement))[0]
        if new >= limit:
            raise ValueError("Invalid strict improvement")
        if new - low > (limit - low) / 2:
            middle = (limit + low) / 2
            shorter = solver.find(middle)
            if shorter is None:
                low = middle
            else:
                improvement = shorter
                new = max(_losses(cfg, improvement))[0]
        counts, limit = improvement, new


def design(spec):
    """Plan a fixed allocation. No residuals, labels or random trial outcomes are used."""
    names, cfg = _parse(spec)
    counts, limit, checks = _optimum(cfg)
    value, witness = worst(spec, counts)
    if value != limit or sum(counts) != cfg.k:
        raise ValueError("Failed objective check")
    rows = [
        dict(
            name=name,
            size=n,
            sample=c,
            lower=x["lower"],
            upper=x["upper"],
            inclusion=c / n,
            witness=name in witness,
        )
        for name, n, c, x in zip(names, cfg.sizes, counts, spec["strata"])
    ]
    result = dict(
        schema=1,
        plan=digest(spec),
        order=cfg.order,
        finite=cfg.finite,
        budget=cfg.k,
        allocation=rows,
        scope="conditional_on_order",
        units="one fixed cost per draw",
        assumptions=[
            "fixed residuals",
            "independent simple random sampling without replacement within each stratum",
            "common unit cost",
            "declared order of finite residual standard deviations",
        ],
        normalized_bound=float(limit),
        fraction=[limit.numerator, limit.denominator],
        witness=witness,
        strictly_better_feasible=False,
        strict_checks=checks,
    )
    return dict(result, pin=digest(result))


def verify(spec, result):
    """Check the supplied optimum with exact arithmetic and a new feasibility search."""
    names, cfg = _parse(spec)
    if result["plan"] != digest(spec) or result["pin"] != digest(
        {k: v for k, v in result.items() if k != "pin"}
    ):
        raise ValueError("Changed report or plan")
    if [x["name"] for x in result["allocation"]] != names:
        raise ValueError("Stratum order changed")
    counts = [x["sample"] for x in result["allocation"]]
    value, witness = worst(spec, counts)
    if [value.numerator, value.denominator] != result["fraction"] or result["witness"] != witness:
        raise ValueError("Incorrect witness or value")
    if _Search(cfg).find(value) is not None or result != design(spec):
        raise ValueError("Non-optimal allocation or inconsistent report")
    return True


def export(result, folder: Path, lang="en"):
    zh = lang == "zh"
    title = (
        "风险只知道大致排序，标注名额怎么分？" if zh else "How should a fixed label budget be allocated?"
    )
    lead = (
        "每层独立、均匀、无放回。排序针对层内残差标准差，从低到高。排序不成立时界限可能失效。"
        if zh
        else "Use independent simple random draws without replacement inside each stratum. The order concerns residual SD from low to high. Wrong assumptions can invalidate the bound."
    )
    labels = (
        ("层", "总体数", "下限", "上限", "分配数", "入选概率", "最坏情形非零层")
        if zh
        else ("Stratum", "Size", "Lower", "Upper", "Draws", "Inclusion", "In worst-case support")
    )
    body = []
    for row in result["allocation"]:
        body.append(
            [
                cell(row["name"]),
                *[num(row[k]) for k in ("size", "lower", "upper", "sample")],
                num(row["inclusion"], 6),
                cell("✓" if row["witness"] else "—"),
            ]
        )
    stats = (
        ("名额", "假设", "有限总体修正", "归一化上界")
        if zh
        else ("Budget", "Order", "Finite correction", "Normalized bound")
    )
    orders = {"ranked": "非递减", "adjacent": "允许相邻反序", "unknown": "顺序未知"}
    yes, no = ("是", "否") if zh else ("Yes", "No")
    values = (
        str(result["budget"]),
        orders[result["order"]] if zh else result["order"],
        yes if result["finite"] else no,
        format(result["normalized_bound"], ".7g"),
    )
    foot = (
        "数值为除以 (Σ Nᵢ Sᵢ / N)² / K 后的最坏风险。它没有误差单位。勾号展示一种达到上界的标准差模式。推断需要按总体层权重合并。"
        if zh
        else "The bound divides risk by (Σ Nᵢ Sᵢ / N)² / K. It has no error units. Check marks indicate one attaining SD pattern. Aggregate using population stratum weights."
    )
    html = table_page(title, lead, list(zip(stats, values)), labels, body, lang=lang, footer=foot)
    folder.mkdir(exist_ok=True, parents=True)
    save_json(folder / "ordinal.json", result)
    (folder / "ordinal.html").write_text(html, encoding="utf8")
