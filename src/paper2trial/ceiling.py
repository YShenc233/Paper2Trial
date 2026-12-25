"""Necessary conditions for a paired improvement under a fixed change budget.

The caller certifies bounds. No procedure here reads labels, estimates an
effect, removes unsupported cases, or decides whether to launch a worker.
"""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path
import re
from statistics import median

from .fetch import save_json
from .populations import _fields, _integer, _name
from .trials import digest
from .views import cell, num, table_page


def _cap(lo, hi, budget, floor):
    """Supremum of 1 - max(floor, baseline - budget) / baseline for lo <= baseline <= hi."""
    # Below the intersection the floor binds. Above, the budget binds.
    best = max(lo, min(hi, floor + budget))
    return Fraction(min(budget, best - floor), best)


def _percent(value):
    return dict(numerator=value.numerator, denominator=value.denominator, percent=float(value * 100))


def _one(item):
    _fields(item, "case unit baseline_lower baseline_upper change_upper loss_floor null_upper")
    case, unit = _name(item["case"]), _name(item["unit"])
    lo, hi, change, floor = (
        _integer(item[k]) for k in ("baseline_lower", "baseline_upper", "change_upper", "loss_floor")
    )
    if lo == 0 or lo > hi or floor > hi:
        raise ValueError(
            "Use a positive ordered baseline interval. The certified floor also applies to the baseline."
        )
    null = item["null_upper"]
    if null is not None:
        null = _integer(null)
    # One case, same loss scale. A shared floor is valid for every candidate, including baseline.
    low = max(lo, floor)
    upper = _cap(low, hi, change, floor)
    best_loss = max(floor, low - change)
    row = dict(
        case=case,
        unit=unit,
        baseline_lower=lo,
        baseline_upper=hi,
        change_upper=change,
        loss_floor=floor,
        null_upper=null,
        candidate_lower=best_loss,
        gain_cap=_percent(upper),
        win_possible=upper > 0,
        null_win_possible=None if null is None else best_loss < null,
    )
    return row, upper


def assess(spec):
    """Rule out a gain target only under the bounds in the supplied development contract."""
    _fields(spec, "study split timing protocol justification cases targets bounds")
    if spec["split"] not in ("train", "valid") or spec["timing"] not in ("before", "after"):
        raise ValueError("Use train or valid and declare before or after observing the candidate")
    pin = spec["protocol"]
    if type(pin) is not str or re.fullmatch("[0-9a-f]{64}", pin) is None:
        raise ValueError("Provide the SHA-256 of the fixed study protocol")
    study = _name(spec["study"])
    why = _name(spec["justification"])
    gates = spec["targets"]
    _fields(gates, "median_gain_bp wins null_wins")
    gain, wins, nulls = (_integer(gates[k]) for k in ("median_gain_bp", "wins", "null_wins"))
    if type(spec["cases"]) is not list or type(spec["bounds"]) is not list:
        raise ValueError("Declare a case list and a bound per case")
    cases = [_name(k) for k in spec["cases"]]
    n = len(cases)
    if not 1 <= n <= 100_000 or n != len(set(cases)) or len(spec["bounds"]) != n:
        raise ValueError("Require 1 to 100000 unique cases with fixed denominators")
    if gain > 10000 or max(wins, nulls) > n:
        raise ValueError("Target exceeds percentage or case count")
    lookup = {}
    for item in spec["bounds"]:
        row, cap = _one(item)
        if row["case"] in lookup:
            raise ValueError("Duplicate case")
        lookup[row["case"]] = (row, cap)
    if set(lookup) != set(cases):
        raise ValueError("Bounds must match the declared cohort exactly")
    rows = [lookup[k][0] for k in cases]
    if any(r["null_upper"] is None for r in rows) and (
        nulls or any(r["null_upper"] is not None for r in rows)
    ):
        raise ValueError("Supply null bounds for every case or disable the null contrast for all cases")
    upper = median(lookup[k][1] for k in cases)
    win_cap = sum(z["win_possible"] for z in rows)
    null_cap = None if rows[0]["null_upper"] is None else sum(z["null_win_possible"] for z in rows)
    excluded = []
    if upper < Fraction(gain, 10000):
        excluded.append("median_gain_bp")
    if win_cap < wins:
        excluded.append("wins")
    if null_cap is not None and null_cap < nulls:
        excluded.append("null_wins")
    summary = dict(
        cases=n,
        median_gain_cap=_percent(upper),
        wins_cap=win_cap,
        null_wins_cap=null_cap,
        excluded=excluded,
        verdict="ruled_out" if excluded else "inconclusive",
    )
    report = dict(
        schema="ceiling/1",
        study=study,
        protocol=pin,
        split=spec["split"],
        timing=spec["timing"],
        justification=why,
        targets=dict(gates),
        rows=rows,
        summary=summary,
    )
    return {**report, "pin": digest(report)}


def verify(report):
    """Rebuild the report rather than trusting stored totals or a recomputed digest."""
    try:
        data = {k: report[k] for k in ("study", "protocol", "split", "timing", "justification", "targets")}
        raw = (
            "case",
            "unit",
            "baseline_lower",
            "baseline_upper",
            "change_upper",
            "loss_floor",
            "null_upper",
        )
        data["cases"] = [x["case"] for x in report["rows"]]
        data["bounds"] = [{k: x[k] for k in raw} for x in report["rows"]]
        rebuilt = assess(data)
        if digest(report) != digest(rebuilt):
            raise ValueError("Mismatched ceiling report")
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError("Invalid ceiling report") from exc
    return rebuilt


def export(report, folder: Path, lang="en"):
    r = verify(report)
    s = r["summary"]
    zh = lang == "zh"
    excluded = bool(s["excluded"])
    t = r["targets"]
    when = (
        ("看过候选后" if zh else "Retrospective")
        if r["timing"] == "after"
        else ("观察候选前" if zh else "Prospective")
    )
    decision = (
        ("按所给上界已排除" if excluded else "仍需实验")
        if zh
        else ("Ruled out under stated bounds" if excluded else "Inconclusive")
    )
    labels = (
        [
            "组合",
            "单位",
            "基准下界",
            "基准上界",
            "改动上界",
            "共同下界",
            "候选下界",
            "改善上限 %",
            "可能严格胜基准",
            "空模型上界",
            "可能严格胜空模型",
        ]
        if zh
        else [
            "Case",
            "Unit",
            "Base low",
            "Base high",
            "Change cap",
            "Shared floor",
            "Candidate low",
            "Max gain %",
            "Could beat base",
            "Null high",
            "Could beat null",
        ]
    )

    def possible(v):
        if v is None:
            return "—"
        if zh:
            return "未排除" if v else "已排除"
        return "Open" if v else "Excluded"

    body = [
        [
            cell(x["case"]),
            cell(x["unit"]),
            *[
                num(x[k])
                for k in (
                    "baseline_lower",
                    "baseline_upper",
                    "change_upper",
                    "loss_floor",
                    "candidate_lower",
                )
            ],
            num(x["gain_cap"]["percent"], 5),
            cell(possible(x["win_possible"])),
            num(x["null_upper"]),
            cell(possible(x["null_win_possible"])),
        ]
        for x in r["rows"]
    ]
    names = (
        ["改善中位上限 / 目标", "胜数上限 / 目标", "胜空模型上限 / 目标", "固定组合"]
        if zh
        else ["Median cap / target", "Wins cap / target", "Null wins cap / target", "Cases"]
    )
    goals = [
        f"{s['median_gain_cap']['percent']:.5f}% / {t['median_gain_bp'] / 100:.2f}%",
        f"{s['wins_cap']} / {t['wins']}",
        "—" if s["null_wins_cap"] is None else f"{s['null_wins_cap']} / {t['null_wins']}",
        s["cases"],
    ]
    descriptions = dict(median_gain_bp="改善中位数", wins="胜基准", null_wins="胜空模型")
    flags = ", ".join(descriptions[k] if zh else k for k in s["excluded"])
    note = " · ".join(filter(None, [when, r["split"], decision, flags, r["justification"]]))
    caveat = (
        "上限以输入约束成立为条件。未排除不代表所有目标可同时达到。按逐项精确分数判定，显示值经过舍入。"
        if zh
        else "Conditional on the supplied bounds. Open targets may be jointly unattainable. Gates use exact fractions before display rounding."
    )
    page = table_page(
        r["study"],
        note,
        list(zip(names, goals)),
        labels,
        body,
        lang=lang,
        footer=caveat + " " + r["protocol"],
    )
    folder.mkdir(parents=True, exist_ok=True)
    if any(folder.iterdir()):
        raise ValueError("Keep previous decisions intact. Use an empty output directory")
    save_json(folder / "ceiling.json", r)
    (folder / "ceiling.html").write_text(page, encoding="utf8")
