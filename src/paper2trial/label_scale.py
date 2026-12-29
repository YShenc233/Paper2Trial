"""Compare two labels on complete blocks of interval-average watts.

Each segment starts on its own tick and spans [start, start + count).
For instantaneous readings the reported Wh are rectangle estimates.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

from .choice import _loss
from .energy_scale import _list, _show
from .fetch import save_json
from .populations import _fields, _integer, _name
from .trials import digest
from .views import cell, table_page


def _contract(plan):
    _fields(plan, "period_s block_ticks band_w segments")
    seconds, width = (_integer(plan[k]) for k in ("period_s", "block_ticks"))
    if not seconds or not width:
        raise ValueError("Tick and block lengths must be positive")
    _integer(seconds * width)
    band = _list(plan["band_w"])
    if len(band) != 2:
        raise ValueError("Supply both endpoints of one closed band")
    lo, hi = map(_loss, band)
    if lo > hi:
        raise ValueError("The lower endpoint exceeds the upper endpoint")
    spans = []
    for spec in _list(plan["segments"]):
        _fields(spec, "unit start count")
        unit = _name(spec["unit"])
        a, n = (_integer(spec[k]) for k in ("start", "count"))
        if not n:
            raise ValueError("Empty segment")
        _integer(a + n)
        spans.append((unit, a, n))
    spans.sort()
    for (u, a, n), (v, b, _) in zip(spans, spans[1:]):
        if u == v and b < a + n:
            raise ValueError("Overlapping time spans")
    return seconds, width, lo, hi, spans


def lock(plan):
    """Bind the band, tick duration and the start and length of every segment."""
    seconds, width, lo, hi, spans = _contract(plan)
    return dict(
        policy_pin=digest(plan),
        period_s=seconds,
        block_ticks=width,
        band_w=list(plan["band_w"]),
        units=len({s[0] for s in spans}),
        segments=len(spans),
        samples=sum(n for _, _, n in spans),
    )


def _update(count, values, width, lo, hi):
    count["ticks"] += len(values)
    count["segments"] += 1
    for start in range(0, len(values), width):
        chunk = [None if x is None else _loss(x) for x in values[start : start + width]]
        missing = chunk.count(None)
        count["missing_ticks"] += missing
        if len(chunk) < width:
            count["tail_ticks"] += len(chunk)
            continue
        if missing:
            count["missing_blocks"] += 1
            continue
        # The ratio is compared before rounding; all ticks have the same duration.
        total = sum(chunk, Fraction())
        seen = any(lo <= x <= hi for x in chunk)
        inside = width * lo <= total <= width * hi
        count["full"] += 1
        count["sum"] += total
        if inside:
            count["both" if seen else "mean_only"] += 1
            count["mean_in"] += total
        else:
            count["any_only" if seen else "neither"] += 1
            side = "below" if total < width * lo else "above"
            count[side] += 1
            count[side + "_power"] += total


def _row(unit, count, seconds):
    record = {
        k: count[k]
        for k in (
            "segments",
            "ticks",
            "full",
            "missing_ticks",
            "missing_blocks",
            "tail_ticks",
            "both",
            "neither",
            "mean_only",
            "any_only",
            "below",
            "above",
        )
    }
    flips = count["mean_only"] + count["any_only"]
    possible = count["full"] + count["missing_blocks"]
    wh = Fraction(seconds, 3600)
    return dict(
        unit=unit,
        **record,
        planned_blocks=possible,
        block_coverage=count["full"] / possible if possible else None,
        disagreements=flips,
        disagreement=flips / count["full"] if count["full"] else None,
        full_wh=_show(count["sum"] * wh),
        mean_in_wh=_show(count["mean_in"] * wh),
        below_wh=_show(count["below_power"] * wh),
        above_wh=_show(count["above_power"] * wh),
        energy_fraction=_show(count["mean_in"] / count["sum"]) if count["sum"] else None,
    )


def analyze(plan, observations, *, pin):
    """Compare any fine reading in a band with the block average in the same band."""
    committed = lock(plan)
    if type(pin) is not str or pin != committed["policy_pin"]:
        raise ValueError("Unexpected label policy pin")
    _fields(observations, "partition segments")
    if observations["partition"] not in ("train", "valid"):
        raise ValueError("Use train or valid observations")
    period, width, lo, hi, spans = _contract(plan)
    pending = {(u, a): n for u, a, n in spans}
    totals = defaultdict(Counter)
    for s in _list(observations["segments"]):
        _fields(s, "unit start target_w")
        unit, start = _name(s["unit"]), _integer(s["start"])
        v = _list(s["target_w"])
        if pending.pop((unit, start), None) != len(v):
            raise ValueError("Unexpected, repeated or resized segment")
        _update(totals[unit], v, width, lo, hi)
    if pending:
        raise ValueError("Missing a registered segment")
    sites = [_row(k, totals[k], period) for k in sorted(totals)]
    full = [c for c in totals.values() if c["full"]]
    energy = [c for c in totals.values() if c["sum"]]
    # Keep all registered units. Within a unit, the rates condition on complete blocks.
    disagreement = None
    fraction = None
    if len(full) == len(sites):
        disagreement = _show(
            sum(Fraction(c["any_only"] + c["mean_only"], c["full"]) for c in full) / len(sites)
        )
    if len(energy) == len(sites):
        fraction = _show(sum(c["mean_in"] / c["sum"] for c in energy) / len(sites))
    planned = sum(r["planned_blocks"] for r in sites)
    complete = sum(r["full"] for r in sites)
    return dict(
        pin=pin,
        policy=committed,
        partition=observations["partition"],
        observation_pin=digest(observations),
        units=sites,
        summary=dict(
            units=len(sites),
            units_with_blocks=len(full),
            units_with_energy=len(energy),
            full_blocks=complete,
            planned_blocks=planned,
            block_coverage=complete / planned if planned else None,
            disagreements=sum(s["disagreements"] for s in sites),
            missing_blocks=sum(c["missing_blocks"] for c in totals.values()),
            tail_ticks=sum(c["tail_ticks"] for c in totals.values()),
            equal_unit_disagreement=disagreement,
            equal_unit_energy_fraction=fraction,
        ),
    )


def export(report, folder: Path, lang="en"):
    """Write a bilingual-ready review table without raw readings."""

    def tr(zh, en):
        return zh if lang == "zh" else en

    def percent(x):
        return "—" if x is None else f"{x:.4%}"

    p = report["policy"]
    s = report["summary"]
    rows = []
    for r in report["units"]:
        vals = [
            r[k]
            for k in (
                "unit",
                "full",
                "both",
                "any_only",
                "mean_only",
                "neither",
                "missing_blocks",
                "tail_ticks",
            )
        ]
        vals.insert(2, percent(r["block_coverage"]))
        vals.extend(
            (percent(r["disagreement"]), format(r["full_wh"], ".7g"), percent(r["energy_fraction"]))
        )
        rows.append([cell(str(v)) for v in vals])
    page = table_page(
        tr("时间平均改变了多少标签？", "How often does averaging change the label?"),
        tr(
            "比较细格至少命中一次与整块均值命中。只算完整块，缺测会改变比较范围。电量占比不能证明设备的实际开关状态。",
            "Compare any fine hit with a mean hit in the same closed band. Missing readings change which blocks qualify. Energy share cannot establish physical state.",
        ),
        [
            (tr("功率区间 W", "Band W"), str(p["band_w"])),
            (tr("每块秒数", "Seconds per block"), p["block_ticks"] * p["period_s"]),
            (tr("完整块 / 计划块", "Complete / planned"), f"{s['full_blocks']} / {s['planned_blocks']}"),
            (tr("完整块覆盖率", "Block coverage"), percent(s["block_coverage"])),
            (tr("标签不同", "Disagreements"), s["disagreements"]),
            (tr("单位等权差异率", "Equal-unit disagreement"), percent(s["equal_unit_disagreement"])),
            (tr("有电量的单位", "Units with energy"), f"{s['units_with_energy']} / {s['units']}"),
        ],
        tr(
            [
                "单位",
                "完整块",
                "覆盖率",
                "都命中",
                "仅细格",
                "仅均值",
                "都不命中",
                "有缺失的块",
                "尾部格",
                "差异率",
                "完整块 Wh",
                "均值命中的电量占比",
            ],
            [
                "Unit",
                "Full",
                "Coverage",
                "Both",
                "Fine only",
                "Coarse only",
                "Neither",
                "Missing blocks",
                "Tail ticks",
                "Disagree",
                "Full Wh",
                "Energy in coarse positives",
            ],
        ),
        rows,
        lang=lang,
        brand="PAPER2TRIAL / LABEL SCALE",
        footer=tr(
            "每段独立分块，尾部短段另计，缺口不补零。长横线表示分母不足。Wh 按等时区间平均功率计算，瞬时读数只能估算。",
            "Segments restart the clock. Tails are separate. Dashes flag undefined rates. Wh use interval means. Instantaneous samples yield estimates.",
        ),
    )
    folder.mkdir(parents=True, exist_ok=False)
    save_json(folder / "labels.json", report)
    (folder / "labels.html").write_text(page, encoding="utf8")
