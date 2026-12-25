"""Uniform archive requests of different lengths at fixed annotation time.

Plan with the availability calendar alone. Optional retrospective TRAIN counts
are joined only after all requests have been fixed. No acquisition score can
see the retrospective counts.
"""

from __future__ import annotations

from collections import Counter
from math import lcm
from pathlib import Path

from . import support
from .fetch import save_json
from .support import _label, _list, _number, _object
from .trials import digest


def _runs(starts, duration):
    runs = []
    start = 0
    for i in range(1, len(starts)):
        gap = starts[i] - starts[i - 1]
        if gap < duration:
            raise ValueError("Provide ordered, nonoverlapping complete blocks")
        if gap > duration:
            runs.append((start, i))
            start = i
    return [*runs, (start, len(starts))]


def _eligible(runs, tile, edge):
    keep = []
    for left, right in runs:
        n = (right - left) // tile * tile
        start = left if edge == "left" else right - n
        keep.extend(range(start, start + n))
    return keep


def _geometry(spec):
    _object(spec, "split population_id capacity step_seconds starts budget widths edge")
    if spec["split"] != "train":
        raise ValueError("Only a TRAIN availability calendar is supported")
    _label(spec["population_id"])
    capacity = _number(spec["capacity"], 1, 10_000_000)
    duration = capacity * _number(spec["step_seconds"], 1, 86_400)
    starts = [_number(x, 0, 2**53 - 1) for x in _list(spec["starts"], 500_000)]
    runs = _runs(starts, duration)
    budget = _number(spec["budget"], 1, min(support.MAX_DRAW, len(starts)))
    widths = [_number(x, 1, budget) for x in _list(spec["widths"], 24)]
    if len(set(widths)) != len(widths) or any(budget % w for w in widths):
        raise ValueError("Use distinct divisors of the block budget")
    if max(widths) * capacity > 10_000_000:
        raise ValueError("Limit each request to 10 million readings")
    if spec["edge"] not in ("left", "right"):
        raise ValueError("Anchor whole tiles at left or right edges")
    common = _eligible(runs, lcm(*widths), spec["edge"])
    if len(common) < budget:
        raise ValueError("Too few blocks on common support. Reduce the budget or change widths.")
    return runs, duration, common


def _rank(size, seed):
    if seed is None:
        return None
    _number(seed, 0, 2**32 - 1)
    import numpy as np

    priority = np.empty(size, dtype=int)
    priority[np.random.default_rng(seed).permutation(size)] = np.arange(size)
    return priority.tolist()


def _quote(spec, width, duration, common, ranks, available):
    starts = spec["starts"]
    candidates = common[::width]
    count = len(candidates)
    requests = spec["budget"] // width
    span = duration * width
    adjacent = sum(starts[b] == starts[a] + span for a, b in zip(candidates, candidates[1:]))
    pairs = requests * (requests - 1) / (count * (count - 1)) if count > 1 else 0
    quote = dict(
        width=width,
        seconds=span,
        requests=requests,
        possible=count,
        available_alone=available,
        adjacent=adjacent,
        expected_runs=requests - adjacent * pairs,
    )
    if ranks is not None:
        # Disjoint equal-sized requests have exchangeable minima of a uniform permutation.
        ticket = [min(ranks[j] for j in common[i : i + width]) for i in range(0, len(common), width)]
        chosen = sorted(sorted(range(count), key=ticket.__getitem__)[:requests])
        picked = [candidates[j] for j in chosen]
        merged = sum(starts[b] == starts[a] + span for a, b in zip(picked, picked[1:]))
        quote.update(
            starts=[starts[i] for i in picked],
            indices=[a + j for a in picked for j in range(width)],
            runs=requests - merged,
        )
    return quote


def plan(spec, *, seed=None):
    """Seal a calendar-based design, optionally with one coupled draw across widths."""
    runs, duration, common = _geometry(spec)
    ranks = _rank(len(spec["starts"]), seed)
    quotes = [
        _quote(spec, w, duration, common, ranks, len(_eligible(runs, w, spec["edge"])))
        for w in spec["widths"]
    ]
    result = dict(
        schema=1,
        split="train",
        population_id=spec["population_id"],
        calendar=digest(spec),
        budget=spec["budget"],
        seconds=spec["budget"] * duration,
        edge=spec["edge"],
        population=len(spec["starts"]),
        stretches=len(runs),
        eligible=len(common),
        tile=lcm(*spec["widths"]),
        inclusion=spec["budget"] / len(common),
        eligible_indices=common,
        seed=seed,
        quotes=quotes,
    )
    return {**result, "pin": digest(result)}


def audit(spec, sealed, labels, *, pin):
    """Retrospective support, never used to propose requests. Accept only a pinned prior design."""
    _object(labels, "split calendar rows positive negative")
    if not isinstance(sealed, dict):
        raise ValueError("Supply a sealed plan")
    expected = plan(spec, seed=sealed.get("seed"))
    if expected["pin"] != pin or digest(expected) != digest(sealed):
        raise ValueError("Plan, calendar or pin changed")
    if labels["split"] != "train" or labels["calendar"] != expected["calendar"]:
        raise ValueError("Retrospective counts must match the TRAIN calendar")
    counts = {}
    for row in _list(labels["rows"], 500_000):
        if not isinstance(row, list) or len(row) != 2:
            raise ValueError("Expected [start,positive_count] for each block")
        start = _number(row[0], 0, 2**53 - 1)
        if start in counts:
            raise ValueError("Duplicate retrospective block")
        counts[start] = _number(row[1], 0, spec["capacity"])
    if set(counts) != set(spec["starts"]):
        raise ValueError("TRAIN counts must cover exactly the complete calendar")
    ordered = [counts[t] for t in spec["starts"]]
    kept = [ordered[i] for i in expected["eligible_indices"]]
    reports = []
    for r in expected["quotes"]:
        w = r["width"]
        hist = Counter(sum(kept[i : i + w]) for i in range(0, len(kept), w))
        risk = support.audit(
            dict(
                split="train",
                population_id=spec["population_id"],
                capacity=spec["capacity"] * w,
                positive=labels["positive"],
                negative=labels["negative"],
                designs=[
                    dict(
                        name="uniform",
                        strata=[dict(counts=[list(x) for x in sorted(hist.items())], draw=r["requests"])],
                    )
                ],
            )
        )
        result = dict(width=w, risk=risk["designs"][0])
        if "indices" in r:
            result["realized_positive_readings"] = sum(ordered[j] for j in r["indices"])
        reports.append(result)
    out = dict(
        schema=1,
        split="train",
        plan=pin,
        label_digest=digest(labels),
        positive=labels["positive"],
        negative=labels["negative"],
        all_positives=sum(ordered),
        retained_positives=sum(kept),
        active_blocks=sum(x > 0 for x in ordered),
        eligible_active_blocks=sum(x > 0 for x in kept),
        reports=reports,
    )
    return {**out, "pin": digest(out)}


def export(sealed, target: Path, *, report=None, lang="en"):
    from .views import cell, num, table_page

    if target.exists() and any(target.iterdir()):
        raise ValueError("Use a fresh spans directory")
    if report is not None and report["plan"] != sealed["pin"]:
        raise ValueError("Support report refers to a different plan")
    zh = lang == "zh"
    stats = [
        ("可用块" if zh else "Blocks", sealed["population"]),
        ("共同范围" if zh else "Common pool", sealed["eligible"]),
        ("连续段" if zh else "Stretches", sealed["stretches"]),
        ("标注秒数" if zh else "Labeled seconds", sealed["seconds"]),
    ]
    head = (
        ["每次块数", "每次秒数", "单独可用块", "共同范围候选段", "请求数", "合并后期望段数", "本次段数"]
        if zh
        else [
            "Blocks per request",
            "Seconds each",
            "Eligible alone",
            "Candidates",
            "Requests",
            "Expected runs",
            "Drawn runs",
        ]
    )
    if report:
        head += (
            ["预计正例数", "未抽到正例 %", "样本不足 %"]
            if zh
            else ["Expected positives", "Empty %", "Unsupported %"]
        )

    def pct(p):
        if p["impossible"] or p["certain"]:
            return num(100 if p["certain"] else 0)
        v = p["value"] * 100
        if v < 0.0001 or v > 99.9999:
            return cell("<0.0001" if v < 1 else ">99.9999", "num", v)
        return num(v, 4)

    rows = []
    for i, r in enumerate(sealed["quotes"]):
        row = [num(r[k]) for k in ("width", "seconds", "available_alone", "possible", "requests")]
        row.extend([num(r["expected_runs"], 3), num(r["runs"]) if "runs" in r else cell("—")])
        if report:
            risk = report["reports"][i]["risk"]
            row.extend(
                [num(risk["expected_positives"], 2), pct(risk["no_activity"]), pct(risk["unsupported"])]
            )
        rows.append(row)
    title = "相同标注时长，需要调取多少段？" if zh else "Fixed time, how many archive requests?"
    detail = f"{sealed['population_id']} · {sealed['edge']} · {sealed['pin'][:12]}"
    tip = (
        "只在共同范围内等概率无放回抽取。相邻请求可以合并。未入选范围的块没有抽中机会。"
        if zh
        else "Sample uniformly without replacement on common support. Merge adjacent requests. Excluded blocks have no chance of selection."
    )
    if report:
        excluded = report["all_positives"] - report["retained_positives"]
        p, n = report["positive"], report["negative"]
        tip += (
            f" 共同范围外有 {excluded} 个正例。回顾训练池，要求至少 {p} 个正例和 {n} 个负例。"
            if zh
            else f" Excluded positive readings {excluded}. TRAIN minimum of {p} positives and {n} negatives."
        )
    html = table_page(title, detail, stats, head, rows, lang=lang, footer=tip)
    save_json(target / "plan.json", sealed)
    if report:
        save_json(target / "support.json", report)
    (target / "spans.html").write_text(html, encoding="utf8")
