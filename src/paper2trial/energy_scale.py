"""Check when integrating paired power residuals changes the model ranking.

All samples are nonnegative watts. Endpoints use exact rational arithmetic on
the input numbers. Each listed segment is an independent restart boundary.
"""

from __future__ import annotations

from collections import defaultdict
from fractions import Fraction
from pathlib import Path

from .choice import _display, _loss
from .fetch import save_json
from .populations import _fields, _integer, _name
from .trials import digest
from .views import cell, table_page


def _list(x):
    if type(x) is not list or not x:
        raise ValueError("Provide a nonempty array")
    return x


def _support(plan):
    _fields(plan, "period_s methods block_ticks segments")
    seconds = _integer(plan["period_s"])
    methods = [_name(t) for t in _list(plan["methods"])]
    scales = [_integer(n) for n in _list(plan["block_ticks"])]
    if not seconds or len(methods) != 2 or methods[0] == methods[1]:
        raise ValueError("Supply a positive period in seconds and two distinct methods")
    if len(scales) < 2 or scales[0] != 1 or any(b <= a or b % a for a, b in zip(scales, scales[1:])):
        raise ValueError("Start at one tick, then use increasing, nested multiples")
    parts = []
    for spec in _list(plan["segments"]):
        _fields(spec, "unit start count")
        unit = _name(spec["unit"])
        start, count = _integer(spec["start"]), _integer(spec["count"])
        if not count:
            raise ValueError("Empty segment")
        _integer(start + count)
        parts.append((unit, start, count))
    parts.sort()
    for (u, a, size), (v, b, _) in zip(parts, parts[1:]):
        if u == v and b < a + size:
            raise ValueError("Overlapping segments within a unit")
    return seconds, methods, scales, parts


def lock(plan):
    """Commit paired names, sampling interval, support and block lengths."""
    seconds, methods, scales, parts = _support(plan)
    return dict(
        policy_pin=digest(plan),
        methods=methods,
        period_s=seconds,
        block_ticks=scales,
        units=len({u for u, _, _ in parts}),
        segments=len(parts),
        samples=sum(n for _, _, n in parts),
    )


def _power(values, n):
    if len(_list(values)) != n:
        raise ValueError("Every declared tick needs a power value")
    return [_loss(x) for x in values]


def _read(record, methods, n):
    target = _power(record["target_w"], n)
    estimates = {}
    for item in _list(record["predictions"]):
        _fields(item, "method watts")
        name = _name(item["method"])
        if name not in methods or name in estimates:
            raise ValueError("Unexpected or duplicate method")
        estimates[name] = _power(item["watts"], n)
    if set(estimates) != set(methods):
        raise ValueError("Missing paired prediction")
    return [[p - y for p, y in zip(estimates[m], target)] for m in methods]


def _curve(errors, scales):
    # Adjacent signed residuals combine before taking absolute values.
    # Nesting preserves alignment even for the last partial block.
    last = 1
    for length in scales:
        if length > last:
            k = length // last
            errors = [sum(errors[i : i + k]) for i in range(0, len(errors), k)]
        yield sum(abs(x) for x in errors)
        last = length


def _show(x):
    try:
        return _display(x)
    except OverflowError as error:
        raise ValueError("Statistic outside report range") from error


def _row(width, both, reference_gap):
    gap = both[0] - both[1]
    return dict(
        ticks=width,
        first_w=_show(both[0]),
        second_w=_show(both[1]),
        gain_w=_show(gap),
        reversal=gap * reference_gap < 0,
    )


def analyze(plan, observations, *, pin):
    """Calculate equivalent mean watts and cumulative absolute block errors in Wh."""
    committed = lock(plan)
    if type(pin) is not str or pin != committed["policy_pin"]:
        raise ValueError("Unexpected energy policy pin")
    seconds, methods, scales, parts = _support(plan)
    _fields(observations, "partition segments")
    if observations["partition"] not in ("train", "valid"):
        raise ValueError("Use train or valid observations")
    pending = {(u, a): n for u, a, n in parts}
    totals = defaultdict(lambda: [[Fraction(), Fraction()] for _ in scales])
    counts = defaultdict(int)
    blocks = defaultdict(lambda: [0 for _ in scales])
    for record in _list(observations["segments"]):
        _fields(record, "unit start target_w predictions")
        u, a = _name(record["unit"]), _integer(record["start"])
        n = pending.pop((u, a), None)
        if n is None:
            raise ValueError("Unexpected or duplicate segment")
        counts[u] += n
        for i, width in enumerate(scales):
            blocks[u][i] += (n + width - 1) // width
        for side, errors in enumerate(_read(record, methods, n)):
            for i, total in enumerate(_curve(errors, scales)):
                totals[u][i][side] += total
    if pending:
        raise ValueError("Missing declared segment")
    units = []
    macro = [[Fraction(), Fraction()] for _ in scales]
    for unit in sorted(totals):
        size = counts[unit]
        fine = totals[unit][0]
        fine_gap = (fine[0] - fine[1]) / size
        series = []
        for i, (width, pair) in enumerate(zip(scales, totals[unit])):
            rates = [v / size for v in pair]
            row = _row(width, rates, fine_gap)
            row["blocks"] = blocks[unit][i]
            for k, label in enumerate(("first", "second")):
                macro[i][k] += rates[k] / len(totals)
                row[label + "_abs_wh"] = _show(pair[k] * seconds / 3600)
                row[label + "_cancelled_wh"] = _show((fine[k] - pair[k]) * seconds / 3600)
            series.append(row)
        units.append(dict(unit=unit, samples=size, series=series))
    first_gap = macro[0][0] - macro[0][1]
    overall = []
    for i, (width, pair) in enumerate(zip(scales, macro)):
        line = _row(width, pair, first_gap)
        line["reversed_units"] = sum(r["series"][i]["reversal"] for r in units)
        overall.append(line)
    return dict(
        policy=committed,
        pin=pin,
        observation_pin=digest(observations),
        partition=observations["partition"],
        units=units,
        overall=overall,
        summary=dict(
            units=len(units),
            samples=committed["samples"],
            point_gain_w=overall[0]["gain_w"],
            final_gain_w=overall[-1]["gain_w"],
            reversed_scales=sum(r["reversal"] for r in overall),
        ),
    )


def verify(plan, observations, report, *, pin):
    """Recompute all values and the exact support rather than trusting a report hash."""
    if digest(analyze(plan, observations, pin=pin)) != digest(report):
        raise ValueError("Energy report does not match its observations")
    return True


def export(report, folder: Path, lang="en"):
    """Write only summaries and fingerprints to a new directory."""

    def tr(zh, en):
        return zh if lang == "zh" else en

    def line(unit, v):
        values = [
            unit,
            v["ticks"],
            format(v["first_w"], ".7g"),
            format(v["second_w"], ".7g"),
            format(v["gain_w"], "+.7g"),
            tr("是", "Yes") if v["reversal"] else tr("否", "No"),
        ]
        values.extend([format(v[k], ".7g") if k in v else "—" for k in ("first_abs_wh", "second_abs_wh")])
        return [cell(x) for x in values]

    plan = report["policy"]
    stats = [
        (tr("方法一", "First"), plan["methods"][0]),
        (tr("方法二", "Second"), plan["methods"][1]),
        (tr("每格秒数", "Seconds per tick"), plan["period_s"]),
        (tr("单位", "Units"), plan["units"]),
        (tr("区间", "Segments"), plan["segments"]),
        (tr("反转尺度", "Reversed scales"), report["summary"]["reversed_scales"]),
    ]
    rows = [line(tr("等权均值", "Mean"), v) for v in report["overall"]]
    for unit in report["units"]:
        rows.extend(line(tr("单位 ", "Unit ") + unit["unit"], v) for v in unit["series"])
    page = table_page(
        tr("逐点更准，整段电量也更准吗？", "Does lower point error also mean lower energy error?"),
        tr(
            "先对每块内有正负号的误差求和，再取绝对值。各块相加除以总格数得到等效瓦数，每个单位一票。差值为方法一减方法二，正值表示方法二误差小。",
            "Add signed power errors within each block before taking absolute values. Divide their total by the number of ticks, then average units equally. Positive gains favor the second method.",
        ),
        stats,
        tr(
            ["单位", "块长 / 格", "一 / W", "二 / W", "差值 / W", "相对单格反转", "一 / Wh", "二 / Wh"],
            [
                "Unit",
                "Ticks per block",
                "First W",
                "Second W",
                "Gain W",
                "Reversal vs one tick",
                "First Wh",
                "Second Wh",
            ],
        ),
        rows,
        lang=lang,
        brand="PAPER2TRIAL / ENERGY SCALE",
        footer=tr(
            "每段从首格重新分块，保留尾块。Wh 列是该单位各块绝对电量误差之和。等效瓦数的下降可能来自正负抵消。结果不能直接换算成年账单或节电量。",
            "Blocks restart at segment boundaries and retain short tails. Wh columns sum absolute block energy errors within each unit. Opposite errors can cancel. These figures do not measure annual bills or energy savings.",
        ),
    )
    folder.mkdir(parents=True, exist_ok=False)
    save_json(folder / "energy.json", report)
    (folder / "energy.html").write_text(page, encoding="utf8")
