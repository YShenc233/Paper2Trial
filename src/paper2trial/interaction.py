"""Audit two changes on four registered arms of the same validation run.

A difference of paired changes describes an observed interaction. Assigning the
right labels to the four corners and isolating the intervention still requires
a domain review. No tests, model selection or modifications to the experiment.
"""

from __future__ import annotations

from collections import defaultdict
import json
from math import isfinite
from pathlib import Path
import re
from statistics import mean, median

from . import bridge
from .fetch import save_json
from .identity import validate_field
from .trials import digest, review


def _summarize(rows):
    def stats(key):
        values = [x[key] for x in rows]
        if any(v is None for v in values):
            return None
        return dict(
            mean=mean(values),
            median=median(values),
            positive=sum(v > 0 for v in values),
            negative=sum(v < 0 for v in values),
            ties=values.count(0),
            min=min(values),
            max=max(values),
        )

    return dict(
        n=len(rows),
        reversals=sum(x["reversed"] for x in rows),
        left=stats("left"),
        right=stats("right"),
        difference=stats("difference"),
        left_pct=stats("left_pct"),
        right_pct=stats("right_pct"),
        difference_pp=stats("difference_pp"),
    )


def _difference(a, b):
    value = a - b
    if not isfinite(value):
        raise ValueError("Nonfinite interaction")
    return value


def _effects(left, right, a, b):
    values = (left, right, a, b)
    if any(v is not None and not isfinite(v) for v in values):
        raise ValueError("Nonfinite gain")
    return dict(
        left=left,
        right=right,
        difference=_difference(left, right),
        left_pct=a,
        right_pct=b,
        difference_pp=_difference(a, b) if a is not None and b is not None else None,
        reversed=left < 0 < right or right < 0 < left,
    )


def _contrasts(scores, sign):
    a, b, c, d = scores
    left = sign * _difference(b, a)
    right = sign * _difference(d, c)
    return _effects(left, right, left / a * 100 if a > 0 else None, right / c * 100 if c > 0 else None)


def _unit(value):
    if type(value) is int or isinstance(value, str) and value.strip():
        return value
    raise ValueError("Every case needs one nonempty string or integer unit")


def compare(folder: Path, project: Path, *, arms, match, unit=None, metric=None):
    """Ordered arms are left before/after then right before/after."""
    if (
        not isinstance(arms, (list, tuple))
        or len(arms) != 4
        or not all(isinstance(a, str) for a in arms)
        or len(set(arms)) != 4
    ):
        raise ValueError("Supply four different registered methods")
    if (
        not isinstance(match, (list, tuple))
        or not match
        or not all(isinstance(k, str) for k in match)
        or len(set(match)) != len(match)
    ):
        raise ValueError("List one or more distinct matching trace fields")
    if unit is not None and (
        not isinstance(unit, str)
        or not re.fullmatch("[A-Za-z][A-Za-z_0-9]{0,63}", unit)
        or unit in match
        or unit
        in {
            "method",
            "seed",
            "status",
            "test_read",
            "binding",
            "plan",
            "split",
            "budget_id",
            "target",
            "input",
        }
    ):
        raise ValueError("Invalid unit field")
    receipt = json.loads(bridge.read(folder / "binding.json"))
    plan = bridge.verify(receipt, project)
    if not set(arms).issubset(plan.methods):
        raise ValueError("Unknown interaction method")
    metric = plan.primary if metric is None else metric
    if not isinstance(metric, str) or metric not in plan.directions:
        raise ValueError("Choose a registered metric")
    rows = bridge._load_rows(folder, receipt["pin"])
    status = review(plan, rows)
    if status["missing"] or status["failures"]:
        raise ValueError("Interaction audit requires a complete successful matrix")
    chosen = [r for r in rows if r["method"] in arms]
    for k in match:
        validate_field(plan, chosen, k)
    by = {(r["method"], r["case"], r["seed"]): r for r in chosen}
    sign = 1 if plan.directions[metric] == "max" else -1
    cases = []
    clusters = defaultdict(list)
    for c in plan.cases:
        seeds = []
        units = set()
        for seed in plan.seeds:
            four = [by[m, c, seed] for m in arms]
            if any(len({r[k] for r in four}) != 1 for k in match):
                raise ValueError(f"Unmatched intervention input at {c}/{seed}")
            units.update(_unit(r.get(unit) if unit else c) for r in four)
            scores = [r["metrics"][metric] for r in four]
            if any(v is None for v in scores):
                raise ValueError(f"Missing {metric} at {c}/{seed}")
            seeds.append(
                dict(
                    seed=seed,
                    values=scores,
                    matched={k: four[0][k] for k in match},
                    **_contrasts(scores, sign),
                )
            )
        if len(units) != 1:
            raise ValueError(f"Unit changed within {c}")
        group = units.pop()
        means = [mean(r["values"][i] for r in seeds) for i in range(4)]
        case = dict(
            case=c,
            unit=group,
            means=means,
            seeds=seeds,
            reversed_seeds=sum(x["reversed"] for x in seeds),
            **_contrasts(means, sign),
        )
        cases.append(case)
        clusters[group].append(case)
    units = []
    for group, members in clusters.items():

        def avg(k, members=members):
            values = [r[k] for r in members]
            return None if None in values else mean(values)

        units.append(
            dict(
                unit=group,
                cases=[x["case"] for x in members],
                **_effects(avg("left"), avg("right"), avg("left_pct"), avg("right_pct")),
            )
        )
    result = dict(
        schema=1,
        scope="descriptive_validation",
        binding=receipt["pin"],
        plan=plan.pin,
        observations=digest(rows),
        arms=list(arms),
        match=list(match),
        unit=unit,
        metric=metric,
        direction=plan.directions[metric],
        cases=cases,
        units=units,
        summary=dict(seeds=len(plan.seeds), cases=_summarize(cases), units=_summarize(units)),
    )
    return {**result, "pin": digest(result)}


def verify(report, folder, project, *, pin):
    if not isinstance(report, dict) or report.get("pin") != pin:
        raise ValueError("Wrong interaction pin")
    current = compare(folder, project, **{k: report.get(k) for k in ("arms", "match", "unit", "metric")})
    if current["pin"] != pin or digest(current) != digest(report):
        raise ValueError("Interaction observation or specification changed")
    return True


def export(report, target: Path, lang="en"):
    from .views import cell, num, table_page

    if target.exists() and any(target.iterdir()):
        raise ValueError("Use a fresh interaction directory")
    if digest({k: v for k, v in report.items() if k != "pin"}) != report["pin"]:
        raise ValueError("Interaction report changed")
    zh = lang == "zh"

    def pick(en, cn):
        return cn if zh else en

    s = report["summary"]
    c, u = s["cases"], s["units"]
    a, b, x, y = report["arms"]
    title = pick("Does the same change help both methods?", "同一个改动，在两种方法上都有用吗？")
    caption = f"{a} → {b}   /   {x} → {y} · " + report["metric"]
    caption += pick(". Matched within case and seed on ", "。按任务、种子配对，核对字段为 ") + ", ".join(
        report["match"]
    )
    caption += pick(
        ". Positive gains mean improvement. Difference is left minus right.",
        "。正值代表改善，差值为左组改善量减去右组改善量。",
    )
    if c["difference_pp"] is None:
        caption += pick(
            " Nonpositive baseline. The affected percentage summaries are unavailable.",
            " 有基准值不大于零，相关的百分比汇总不显示。",
        )
    stats = [
        (pick("Cases", "任务"), c["n"]),
        (pick("Reversals", "任务反向"), c["reversals"]),
        (pick("Units", "分组数"), u["n"]),
        (pick("Unit reversals", "组均值反向"), u["reversals"]),
        (pick("Seeds per case", "每项种子数"), s["seeds"]),
        (pick("Median case difference", "任务差值中位数"), f"{c['difference']['median']:+.5g}"),
        (pick("Median unit difference", "分组差值中位数"), f"{u['difference']['median']:+.5g}"),
    ]
    columns = (
        [
            "层次",
            "标识",
            "分组",
            "左前",
            "左后",
            "右前",
            "右后",
            "左改善",
            "右改善",
            "差值",
            "差值百分点",
            "反向",
            "反向种子数",
        ]
        if zh
        else [
            "Level",
            "ID",
            "Unit",
            "L before",
            "L after",
            "R before",
            "R after",
            "Left gain",
            "Right gain",
            "Difference",
            "Diff. pp",
            "Reversal",
            "Seeds reversed",
        ]
    )
    data = []
    for group, all_rows in ((False, report["cases"]), (True, report["units"] if report["unit"] else [])):
        for row in all_rows:
            here = [
                cell(pick("Unit", "分组") if group else pick("Case", "任务")),
                cell(str(row.get("case", row["unit"]))),
                cell(str(row["unit"])),
            ]
            here.extend(num(v, 5) for v in row.get("means", [None] * 4))
            here.extend(
                num(row[k], 5, signed=True) for k in ("left", "right", "difference", "difference_pp")
            )
            here.extend(
                [
                    cell(pick("Yes", "是") if row["reversed"] else pick("No", "否")),
                    num(row.get("reversed_seeds")),
                ]
            )
            data.append(here)
    footer = pick(
        "Average seeds within each case, then average case gains within each unit. Ties do not reverse. Descriptive only. Keep the registered decision.",
        "先在任务内对种子取均值，再在组内平均任务改善量。平局不算反向。仅供描述，保留原登记判定。",
    )
    page = table_page(title, caption, stats, columns, data, lang=lang, footer=footer)
    save_json(target / "interaction.json", report)
    (target / "interaction.html").write_text(page, encoding="utf-8")
