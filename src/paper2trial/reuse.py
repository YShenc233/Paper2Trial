"""Count validation reuse across registered studies without pooling their effects.

The order and coordinates come from an externally pinned manifest. The same
axis + unit + coordinate must refer to the same validation observation. A
unit can have several axes (e.g. different tasks or sampling frames).
"""

from __future__ import annotations

from collections import Counter, defaultdict
import json
from pathlib import Path

from .fetch import save_json
from .populations import _compare, _fields, _name, _support, _unique, read
from .tradeoffs import audit as tradeoffs
from .trials import Plan, digest
from .views import cell, num, table_page


def _length(ranges):
    return sum(b - a for a, b in ranges)


def _nested(rows, axis):
    return {(axis, unit): spans for unit, spans in _support(rows).items()}


def _merge(key, left, right):
    unit = key[1]
    return _support([[unit, a, b] for a, b in (*left, *right)])[unit]


def _signature(case, identities):
    _fields(case, "axis valid_id ranges")
    key = _name(case["valid_id"])
    support = _nested(case["ranges"], _name(case["axis"]))
    if identities.setdefault(key, support) != support:
        raise ValueError("One validation ID maps to different coordinates")
    return support


def _touch(prior, current, seen):
    result = []
    for (axis, unit), ranges in sorted(current.items()):
        previous = prior.get((axis, unit), [])
        n = _length(ranges)
        relation, shared, gap = _compare(previous, ranges)
        category = (
            "full"
            if n == shared
            else "partial"
            if shared
            else "disjoint"
            if previous
            else "other_axis"
            if unit in seen
            else "first_unit"
        )
        result.append(
            dict(
                axis=axis,
                unit=unit,
                length=n,
                prior=shared,
                category=category,
                relation=relation if previous else None,
                gap=gap,
            )
        )
    return result


def _histogram(events):
    hist = Counter()
    for points in events.values():
        depth = 0
        start = 0
        for pos, delta in sorted(points.items()):
            if depth:
                hist[depth] += pos - start
            depth += delta
            start = pos
    return {str(k): hist[k] for k in sorted(hist)}


def _count(plan, rows, focus):
    eligible = set(plan.methods) - set(plan.diagnostic_only) - {plan.control}
    if focus not in eligible:
        raise ValueError("Focus must be an eligible registered treatment")
    scored = [r for r in rows if r["status"] == "ok"]
    observed_methods = {r["method"] for r in scored}
    exposure = defaultdict(Counter)
    for r in scored:
        exposure[r["case"]][r["method"]] += 1
    return dict(
        required=len(plan.cases) * len(plan.methods) * len(plan.seeds),
        failed=sum(r["status"] == "failed" for r in rows),
        stopped=sum(r["status"] == "stopped" for r in rows),
        scored=len(scored),
        eligible=len(eligible),
        eligible_scored=len(eligible & observed_methods),
        diagnostic=len(plan.diagnostic_only),
        diagnostic_scored=len(observed_methods.intersection(plan.diagnostic_only)),
    ), exposure


def _case_map(plan, study, rows, identities):
    cases = study["cases"]
    if type(cases) is not dict or set(cases) != set(plan.cases):
        raise ValueError("Provide the complete plan case map")
    coverage = {key: _signature(v, identities) for key, v in cases.items()}
    for r in rows:
        if r["status"] == "ok" and r.get("valid_id") != cases[r["case"]]["valid_id"]:
            raise ValueError("Record does not match the declared validation ID")
    return coverage


def _ordered(spec, panels, pin):
    _fields(spec, "schema measure studies")
    if type(spec["schema"]) is not int or spec["schema"] != 1 or type(spec["studies"]) is not list:
        raise ValueError("Expected a version 1 validation manifest")
    _name(spec["measure"])
    if len(panels) < 2 or len(panels) != len(spec["studies"]):
        raise ValueError("Supply at least two panels in manifest order, one per study")
    if not pin or digest(spec) != pin:
        raise ValueError("Wrong validation manifest pin")
    known, names = set(), set()
    for study, (plan, rows) in zip(spec["studies"], panels):
        _fields(study, "name plan focus cases")
        name = _name(study["name"])
        if plan.pin in known or name in names:
            raise ValueError("Repeated plan or study")
        known.add(plan.pin)
        names.add(name)
        rows = list(rows)
        if any(type(r) is not dict for r in rows):
            raise ValueError("Expected JSON object per trial")
        registration = tradeoffs(plan, rows, pin=study["plan"])
        yield name, study, plan, rows, registration


def audit(spec, panels, *, pin):
    """Use every recorded successful evaluation, even diagnostic and unpaired rows."""
    identities, prior, seen = {}, {}, set()
    history = defaultdict(Counter)
    studies = []
    total = Counter()
    for name, decl, plan, rows, reg in _ordered(spec, list(panels), pin):
        focus = decl["focus"]
        counts, exposure = _count(plan, rows, focus)
        counts["missing"] = len(reg["missing"])
        supports = _case_map(plan, decl, rows, identities)
        selected = next(m for m in reg["methods"] if m["registered"]["method"] == focus)
        merged = {}
        cases = []
        raw = 0
        for case in plan.cases:
            scores = exposure[case]
            use = supports[case]
            if scores:
                for key, ranges in use.items():
                    raw += _length(ranges)
                    merged[key] = _merge(key, merged.get(key, []), ranges)
            cases.append(
                dict(
                    case=case,
                    valid_id=decl["cases"][case]["valid_id"],
                    scores=dict(sorted(scores.items())),
                    observed=bool(scores),
                    complete_focus_pair=scores[focus] == len(plan.seeds) == scores[plan.control],
                    comparison_to_prior=_touch(prior, use, seen),
                )
            )
        touched = _touch(prior, merged, seen)
        current = sum(t["length"] for t in touched)
        repeat = sum(t["prior"] for t in touched)
        shared_units = {unit for axis, unit in merged}
        counts.update(
            expected_cases=len(cases),
            observed_cases=sum(t["observed"] for t in cases),
            complete_focus_pairs=sum(t["complete_focus_pair"] for t in cases),
            unit_appearances=len(shared_units),
            shared_units=len(seen & shared_units),
            new_units=len(shared_units - seen),
            gross=current,
            within_study_excess=raw - current,
            prior=repeat,
            first_coordinates=current - repeat,
        )
        for key, ranges in merged.items():
            prior[key] = _merge(key, prior.get(key, []), ranges)
            for a, b in ranges:
                history[key][a] += 1
                history[key][b] -= 1
        seen.update(shared_units)
        total.update(counts)
        flag = (
            "no_scores"
            if not merged
            else "all_reused"
            if current == repeat
            else "partly_reused"
            if repeat
            else "units_reused"
            if counts["shared_units"]
            else "first_in_list"
        )
        studies.append(
            dict(
                name=name,
                plan=plan.pin,
                observed=reg["observed"],
                tradeoffs_pin=reg["pin"],
                stage=plan.stage,
                primary=plan.primary,
                focus=focus,
                control=plan.control,
                registered=selected["registered"],
                joint=selected["counts"],
                counts=counts,
                flag=flag,
                units=touched,
                cases=cases,
            )
        )
    levels = _histogram(history)
    distinct = sum(levels.values())
    if total["first_coordinates"] != distinct or total["gross"] != sum(
        int(k) * n for k, n in levels.items()
    ):
        raise ValueError("Sequential and sweep coverage counts disagree")
    total["distinct_units"] = len(seen)
    total["distinct_coordinates"] = distinct
    total["repeated_coordinates"] = distinct - levels.get("1", 0)
    decision = (
        "no_scores"
        if not distinct
        else "seek_new_units"
        if total["shared_units"]
        else "check_unlisted_exposure"
    )
    body = dict(
        schema=1,
        manifest=pin,
        scope="declared_validation_history",
        measure=spec["measure"],
        guidance=decision,
        totals=dict(total),
        length_by_study_count=levels,
        studies=studies,
    )
    return dict(body, pin=digest(body))


def inspect(path: Path, folders, *, pin):
    """Reject repeated JSON keys in the manifest, plan and trial records."""
    spec = read(path)
    pairs = []
    for folder in folders:
        plan = read(folder / "plan.json")
        if type(plan) is not dict:
            raise ValueError("Expected a plan object")
        lines = (folder / "records.jsonl").read_text(encoding="utf8").splitlines()
        rows = [json.loads(line, object_pairs_hook=_unique) for line in lines if line.strip()]
        pairs.append((Plan(**plan), rows))
    return audit(spec, pairs, pin=pin)


def export(report, folder: Path, lang="en"):
    """Render a validation history. Preserve the original per-study decision."""
    zh = lang == "zh"
    totals = report["totals"]
    title = "多次验证用了多少相同样本？" if zh else "How much validation data was reused?"
    subtitle = (
        "按清单顺序。每组内合并相同坐标，计算它与此前已出分组的交集。计量单位为 "
        if zh
        else "In manifest order, intersect each study's scored coverage with the union of prior studies. Coordinate unit is "
    ) + report["measure"]
    names = (
        ("不同对象", "去重长度", "至少两组共用", "已出分记录")
        if zh
        else ("Distinct units", "Distinct length", "Used in ≥2 studies", "Scored rows")
    )
    stats = [
        (k, f"{totals[v]:,}")
        for k, v in zip(names, ("distinct_units", "distinct_coordinates", "repeated_coordinates", "scored"))
    ]
    labels = (
        (
            "次序",
            "研究",
            "主比较",
            "原判定",
            "已出分案例",
            "主对照完整",
            "出分记录",
            "诊断变体数¹",
            "对象",
            "曾见对象",
            "长度",
            "历史重合",
            "组内重复量",
            "重合率",
        )
        if zh
        else (
            "Order",
            "Study",
            "Focus",
            "Original decision",
            "Scored cases",
            "Complete focus pairs",
            "Scored rows",
            "Scored diagnostics¹",
            "Units",
            "Seen units",
            "Length",
            "Seen length",
            "Within-study excess",
            "Overlap %",
        )
    )
    body = []
    for rank, item in enumerate(report["studies"], 1):
        x = item["counts"]
        rate = 100 * x["prior"] / x["gross"] if x["gross"] else None
        body.append(
            [
                num(rank),
                cell(item["name"]),
                cell(item["focus"]),
                cell(item["registered"]["decision"]),
                *[
                    num(x[k])
                    for k in (
                        "observed_cases",
                        "complete_focus_pairs",
                        "scored",
                        "diagnostic_scored",
                        "unit_appearances",
                        "shared_units",
                        "gross",
                        "prior",
                        "within_study_excess",
                    )
                ],
                num(rate, 2),
            ]
        )
    note = (
        "¹ 只计有出分的诊断设置，每组分别计数。所有成功的验证记录都会计入覆盖。相同对象的不同坐标轴分开计算。结果仅限所列研究。不要把重复读数解释为独立证据，新增坐标也不证明统计独立。"
        if zh
        else "¹ Distinct scored diagnostic variants per study. All successful rows contribute to coverage. Axes on one unit are counted separately. Reuse is conditional on the list. Neither repeated nor new coordinates establish independent evidence."
    )
    folder.mkdir(exist_ok=True, parents=True)
    page = table_page(title, subtitle, stats, labels, body, lang=lang, footer=note)
    save_json(folder / "reuse.json", report)
    (folder / "reuse.html").write_text(page, encoding="utf8")
