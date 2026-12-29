"""Sharp uncertainty intervals for paired MAE with missing reference readings.

The two nonnegative forecasts are frozen on every declared tick. A missing
label can independently take either forecast value. No distributional,
missing-at-random, or between-unit assumptions are needed for this audit.
"""

from __future__ import annotations

from collections import defaultdict
from fractions import Fraction
import math
from pathlib import Path

from .choice import _display, _loss
from .energy_scale import _list
from .fetch import save_json
from .populations import _fields, _integer, _name
from .trials import digest
from .views import cell, table_page


def _forecasts(plan):
    _fields(plan, "partition period_s methods segments")
    period = _integer(plan["period_s"])
    if plan["partition"] not in ("train", "valid") or not period:
        raise ValueError("Use train or valid with positive tick length")
    methods = [_name(k) for k in _list(plan["methods"])]
    if len(methods) != 2 or len(set(methods)) != 2:
        raise ValueError("Name two distinct methods in forecast order")
    spans = []
    for row in _list(plan["segments"]):
        _fields(row, "unit start first_w second_w")
        unit, start = _name(row["unit"]), _integer(row["start"])
        a, b = (_list(row[k]) for k in ("first_w", "second_w"))
        if len(a) != len(b):
            raise ValueError("Every tick must have two forecasts")
        _integer(start + len(a))
        spans.append((unit, start, [(_loss(x), _loss(y)) for x, y in zip(a, b)]))
    spans.sort(key=lambda r: r[:2])
    for (u, start, rows), (v, end, _) in zip(spans, spans[1:]):
        if u == v and start + len(rows) > end:
            raise ValueError("Overlapping forecast segments")
    commitment = dict(
        policy_pin=digest(plan),
        period_s=period,
        methods=methods,
        partition=plan["partition"],
        units=len({u for u, _, _ in spans}),
        segments=len(spans),
        ticks=sum(len(r) for _, _, r in spans),
    )
    return commitment, spans


def lock(plan):
    """Commit predictions and their support before opening the observations."""
    return _forecasts(plan)[0]


def _outward(x, sign):
    v = _display(x)
    if (Fraction(v) - x) * sign < 0:
        v = math.nextafter(v, sign * math.inf)
    if not math.isfinite(v) or (x and not v):
        raise ValueError("Bound outside report range")
    return v


def _erasures(margin, impacts):
    """Smallest set by count, and shortest physical interval by tick coordinates."""
    if margin <= 0:
        return dict(additional_labels=0, span_ticks=0, span_start=None, span_observed=0)
    covered = 0
    for needed, cost in enumerate(sorted((d for _, d, _ in impacts), reverse=True), 1):
        covered += cost
        if covered >= margin:
            break
    # Losing all known labels always leaves a nonpositive lower bound.
    left = 0
    total = 0
    best = None
    for last, cost, rank in impacts:
        total += cost
        while total >= margin:
            first, d, first_rank = impacts[left]
            span = last - first + 1, first, rank - first_rank + 1
            if best is None or span < best:
                best = span
            total -= d
            left += 1
    length, start, known = best
    return dict(additional_labels=needed, span_ticks=length, span_start=start, span_observed=known)


def _site(unit, parts):
    gain = radius = Fraction()
    known = ticks = 0
    impacts = []
    for start, pairs, targets in parts:
        for offset, ((old, new), value) in enumerate(zip(pairs, targets)):
            ticks += 1
            gap = abs(old - new)
            if value is None:
                radius += gap
            else:
                y = _loss(value)
                known += 1
                benefit = abs(old - y) - abs(new - y)
                gain += benefit
                if benefit + gap > 0:
                    impacts.append((start + offset, benefit + gap, known))
    observed = gain / known if known else None
    lo = (gain - radius) / ticks
    hi = (gain + radius) / ticks
    row = dict(
        unit=unit,
        ticks=ticks,
        known=known,
        missing=ticks - known,
        observed_gain_w=_display(observed),
        lower_w=_outward(lo, -1),
        upper_w=_outward(hi, 1),
        certified=lo > 0,
        **_erasures(gain - radius, impacts),
    )
    return row, observed, lo, hi


def analyze(plan, observations, *, pin):
    """Aggregate within each unit first. The second method benefits from positive gains."""
    committed, spans = _forecasts(plan)
    if type(pin) is not str or pin != committed["policy_pin"]:
        raise ValueError("Unexpected forecast policy pin")
    _fields(observations, "partition segments")
    if observations["partition"] != plan["partition"]:
        raise ValueError("Forecast and reading partitions differ")
    pending = {}
    for row in _list(observations["segments"]):
        _fields(row, "unit start target_w")
        key = _name(row["unit"]), _integer(row["start"])
        if key in pending:
            raise ValueError("Repeated truth segment")
        pending[key] = _list(row["target_w"])
    by_unit = defaultdict(list)
    for unit, start, pairs in spans:
        targets = pending.pop((unit, start), None)
        if targets is None or len(targets) != len(pairs):
            raise ValueError("Supply a reading or null at each registered tick")
        by_unit[unit].append((start, pairs, targets))
    if pending:
        raise ValueError("Unexpected truth segment")
    results = [_site(unit, parts) for unit, parts in by_unit.items()]
    rows, observed, lower, upper = zip(*results)
    n = len(rows)
    low = sum(lower) / n
    high = sum(upper) / n
    return dict(
        policy=committed,
        pin=pin,
        observation_pin=digest(observations),
        units=list(rows),
        summary=dict(
            units=n,
            ticks=committed["ticks"],
            known=sum(r["known"] for r in rows),
            observed_gain_w=None if None in observed else _display(sum(observed) / n),
            lower_w=_outward(low, -1),
            upper_w=_outward(high, 1),
            certified=low > 0,
            certified_units=sum(r["certified"] for r in rows),
        ),
    )


def export(report, folder: Path, lang="en"):
    def tr(zh, en):
        return zh if lang == "zh" else en

    def fmt(x):
        return "—" if x is None else repr(x)

    s = report["summary"]
    p = report["policy"]
    rows = [
        [
            cell(str(v))
            for v in (
                r["unit"],
                r["known"],
                r["missing"],
                fmt(r["observed_gain_w"]),
                fmt(r["lower_w"]),
                fmt(r["upper_w"]),
                r["additional_labels"],
                r["span_ticks"],
                fmt(r["span_start"]),
                r["span_observed"],
            )
        ]
        for r in report["units"]
    ]
    page = table_page(
        tr("缺失的读数能改变胜负吗？", "Can missing readings change the result?"),
        tr(
            "误差一减误差二，正值表示第二种预测更准。下界和上界按全部已登记时刻计算，再按单位等权。",
            "Positive MAE gains favor the second forecast. Bounds use all registered ticks within each unit, then weight units equally.",
        ),
        [
            (tr("方法一", "First"), p["methods"][0]),
            (tr("方法二", "Second"), p["methods"][1]),
            (tr("下界 W", "Lower W"), fmt(s["lower_w"])),
            (tr("上界 W", "Upper W"), fmt(s["upper_w"])),
            (tr("每格秒数", "Seconds per tick"), p["period_s"]),
            (tr("下界为正的单位", "Units with positive floor"), f"{s['certified_units']} / {s['units']}"),
        ],
        tr(
            [
                "单位",
                "已知",
                "缺失",
                "已知收益 W",
                "下界 W",
                "上界 W",
                "再缺几条",
                "跨度 / 格",
                "起点",
                "跨度内已知",
            ],
            [
                "Unit",
                "Known",
                "Missing",
                "Observed W",
                "Lower W",
                "Upper W",
                "Further labels",
                "Span ticks",
                "Start",
                "Known in span",
            ],
        ),
        rows,
        lang=lang,
        brand="PAPER2TRIAL / MISSING READINGS",
        footer=tr(
            "再缺几条是让该单位下界不再为正所需的最少附加缺失。最短连续时段按实际时钟计，含中间缺口。只针对固定预测，无法保证未来或重训效果。",
            "Further labels counts the fewest additional losses needed to erase a positive floor for one unit. Shortest spans include clock gaps. The bounds cover fixed forecasts only.",
        ),
    )
    folder.mkdir(parents=True, exist_ok=False)
    save_json(folder / "bounds.json", report)
    (folder / "bounds.html").write_text(page, encoding="utf8")
