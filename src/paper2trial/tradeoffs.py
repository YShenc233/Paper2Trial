"""Expose what validation wins cost, keeping the plan's original verdict.

The per-case screen intersects the actual cases. It is deliberately stricter
than plan-level medians and counts. It never supplies a promotion decision.
"""

from __future__ import annotations

import json
from pathlib import Path
from statistics import median

from . import bridge
from .fetch import save_json
from .stability import read_pair
from .trials import digest, review
from .views import cell, num, table_page


def _tests(plan):
    for mode, spec in (("delta", plan.tolerances), ("gain_pct", plan.relative_tolerances)):
        for name, cap in sorted(spec.items()):
            yield dict(metric=name, stat=mode, floor=-cap)


def _violations(checks, entry):
    values = []
    for t in checks:
        rec = entry["metrics"][t["metric"]]
        value = rec[t["stat"]]
        result = "unknown" if value is None else "pass" if value >= t["floor"] else "loss"
        values.append(dict(**t, value=value, result=result))
    return values


def _loss_table(plan, paired):
    out = []
    for t in _tests(plan):
        values = [p["metrics"][t["metric"]][t["stat"]] for p in paired.values()]
        measured = [x for x in values if x is not None]
        statistic = median(values) if len(measured) == len(plan.cases) else None
        out.append(
            dict(
                **t,
                n=len(measured),
                median=statistic,
                pass_median=None if statistic is None else statistic >= t["floor"],
            )
        )
    return out


def _case(plan, method, summary, case, pair):
    """Evaluate all checks, keeping known failures even when another slot is unknown."""
    raw = dict(
        case=case,
        method=method,
        control=plan.control,
        gain_pct=None,
        null_delta=None,
        primary_win=None,
        metrics={},
        checks=[],
        safeguards=[],
        losses=[],
        unknown=[],
        weak_null=None,
    )
    if not pair:
        return dict(raw, status="unpaired", unknown=["pair"])
    gain = pair["metrics"][plan.primary]["gain_pct"]
    raw.update(
        gain_pct=gain,
        metrics=pair["metrics"],
        null_delta=pair["null_delta"],
        primary_win=None if gain is None else gain > 0,
    )
    if gain is None:
        raw["unknown"].append("primary")
    if plan.null_metric:
        delta = pair["null_delta"]
        raw["weak_null"] = None if delta is None else delta <= 0
        if plan.min_null_wins:
            if delta is None:
                raw["unknown"].append("null")
            elif delta <= 0:
                raw["losses"].append("null")
    raw["checks"] = _violations(_tests(plan), pair)
    for check in raw["checks"]:
        label = check["metric"] + " " + check["stat"]
        if check["result"] == "unknown":
            raw["unknown"].append(label)
        elif check["result"] == "loss":
            raw["losses"].append(label)
    for check in summary["safeguards"]:
        name = check["rule"]["name"]
        issue = check["problems"].get(case, {"violations": [], "missing": []})
        raw["safeguards"].append(dict(name=name, **issue))
        for kind, key in (("violations", "losses"), ("missing", "unknown")):
            raw[key].extend(f"{name} / {v}" for v in issue[kind])
    if gain is None:
        status = "unavailable"
    elif gain <= 0:
        status = "no_win"
    elif raw["losses"]:
        status = "costly"
    elif raw["unknown"]:
        status = "unresolved"
    else:
        status = "aligned"
    return dict(raw, status=status)


def audit(plan, rows, *, pin):
    """Return the original review and an equal-case overlap diagnostic."""
    if not pin or plan.pin != pin:
        raise ValueError("Wrong plan pin")
    rows = list(rows)
    reg = review(plan, rows)
    paired = {(r["method"], r["case"]): r for r in reg["cases"]}
    panels = []
    details = []
    for original in reg["methods"]:
        name = original["method"]
        pairs = {c: paired[name, c] for c in plan.cases if (name, c) in paired}
        parts = [_case(plan, name, original, c, pairs.get(c)) for c in plan.cases]
        counts = {
            k: sum(r["status"] == k for r in parts)
            for k in ("unpaired", "unavailable", "no_win", "costly", "unresolved", "aligned")
        }
        if (
            sum(counts.values()) != len(plan.cases)
            or sum(counts[k] for k in ("costly", "unresolved", "aligned")) != original["wins"]
        ):
            raise ValueError("Review and diagnostic disagree on the denominator")
        panels.append(
            dict(
                registered=original,
                diagnostic_only=name in plan.diagnostic_only,
                counts=counts,
                thresholds=_loss_table(plan, pairs),
            )
        )
        details.extend(parts)
    body = dict(
        schema=1,
        plan=pin,
        control=plan.control,
        question=plan.question,
        primary=plan.primary,
        stage=plan.stage,
        seeds=plan.seeds,
        expected_cases=len(plan.cases),
        safeguards=plan.safeguards,
        null_metric=plan.null_metric,
        min_null_wins=plan.min_null_wins,
        min_gain_pct=plan.min_gain_pct,
        min_wins=plan.min_wins,
        directions=plan.directions,
        checks=list(_tests(plan)),
        scope="diagnostic_only",
        metrics_source="valid",
        source_pin=None,
        observed=digest(sorted(rows, key=lambda r: (r["case"], r["method"], r["seed"]))),
        missing=[list(k) for k in reg["missing"]],
        failures=[dict(v, key=list(v["key"])) for v in reg["failures"]],
        methods=panels,
        cases=details,
    )
    return dict(body, pin=digest(body))


def inspect(folder: Path, *, pin, project: Path | None = None):
    """Check optional source bindings, with the external plan pin required in both modes."""
    plan, rows = read_pair(folder)
    if project is None:
        return audit(plan, rows, pin=pin)
    receipt = json.loads(bridge.read(folder / "binding.json"))
    signed = bridge.verify(receipt, project)
    if signed.pin != plan.pin or any(r.get("binding") != receipt["pin"] for r in rows):
        raise ValueError("Records and source binding disagree")
    report = audit(plan, rows, pin=pin)
    report.pop("pin")
    report["source_pin"] = receipt["pin"]
    return dict(report, pin=digest(report))


def export(report, target: Path, lang="en"):
    if target.exists() and any(target.iterdir()):
        raise ValueError("Use a new tradeoffs directory")
    if digest({k: v for k, v in report.items() if k != "pin"}) != report.get("pin"):
        raise ValueError("Report fingerprint mismatch")
    zh = lang == "zh"

    def tr(a, b):
        return a if zh else b

    labels = {
        "unpaired": "配对不齐",
        "unavailable": "主指标不可比",
        "no_win": "未胜",
        "costly": "获胜但有代价",
        "unresolved": "获胜但证据不齐",
        "aligned": "获胜且逐项达标",
        "replicate": "建议复核",
        "hold": "暂缓",
        "incomplete": "未齐",
    }

    def desc(k):
        return labels[k] if zh else k

    def fmt(value):
        return "—" if value is None else f"{value:+.5g}"

    def limit(t, field):
        pct = "%" if t["stat"] == "gain_pct" else ""
        return f"{t['metric']} {fmt(t[field])}{pct} ≥ {fmt(t['floor'])}{pct}"

    rows = []
    for p in report["methods"]:
        v = p["registered"]
        c = p["counts"]
        note = [
            limit(t, "median").replace(" ≥ ", " < " if t["pass_median"] is False else " ? ")
            for t in p["thresholds"]
            if t["pass_median"] is not True
        ]
        rows.append(
            [
                cell(v["method"]),
                cell(desc(v["decision"])),
                num(v["median_gain"], 3, True),
                num(v["wins"]),
                num(c["aligned"]),
                num(c["costly"]),
                num(c["unresolved"]),
                num(c["no_win"]),
                num(c["unpaired"] + c["unavailable"]),
                cell(" · ".join(note)),
                cell(" · ".join(v["reasons"])),
            ]
        )
    counts = [
        (tr("参照", "Reference"), report["control"]),
        (tr("主指标", "Endpoint"), report["primary"]),
        (tr("每个方法的案例数", "Cases per method"), report["expected_cases"]),
        (tr("种子数", "Seeds"), len(report["seeds"])),
    ]
    columns = (
        [
            "方法",
            "原判定",
            "中位改善 %",
            "获胜",
            "同时达标",
            "有代价",
            "胜项待查",
            "未胜",
            "不可比",
            "未达或缺失的中位数",
            "原判定原因",
        ]
        if zh
        else [
            "Method",
            "Review",
            "Median %",
            "Wins",
            "Aligned",
            "Costly",
            "Unresolved wins",
            "No win",
            "Unknown",
            "Median checks to inspect",
            "Original reasons",
        ]
    )
    note = tr(
        "按注册的原判定选型。逐案交集只作诊断。点击下方链接核对案例。",
        "The registered decision stands. Inspect the case intersection as a diagnostic.",
    )
    link = tr("展开每个案例与代价", "Inspect paired cases")
    title = tr("哪些改善伴随其他指标退步？", "What did each validation gain cost?")

    def page(title, sub, cols, rows, other, text):
        result = table_page(title, sub, counts, cols, rows, lang=lang, footer=report["plan"])
        marker = "<main>"
        nav = f'<p><a href="{other}.html">{text}</a></p>'
        if marker not in result:
            raise ValueError("Missing navigation marker")
        return result.replace(marker, marker + nav, 1)

    summary = page(title, note, columns, rows, "cases", link)
    rows = []
    for r in report["cases"]:
        measured = []
        for t in r["checks"]:
            sep = {"pass": " ≥ ", "loss": " < ", "unknown": " ? "}[t["result"]]
            measured.append(limit(t, "value").replace(" ≥ ", sep))
        rows.append(
            [
                cell(r["method"]),
                cell(r["case"]),
                cell(desc(r["status"])),
                num(r["gain_pct"], 3, True),
                num(r["null_delta"], 5, True),
                cell(" · ".join(r["losses"])),
                cell(" · ".join(r["unknown"])),
                cell(" · ".join(measured)),
            ]
        )
    labels2 = (
        ["方法", "案例", "配对情况", "主指标改善 %", "相对空模型差值", "未达标", "待查", "单例容限检查"]
        if zh
        else [
            "Method",
            "Case",
            "Outcome",
            "Endpoint %",
            "Null delta",
            "Missed",
            "Unknown",
            "Case thresholds",
        ]
    )
    sub = tr(
        "正值有利。先在同一案例内平均登记种子。此表不更改原来的复核决定。",
        "Positive favors the candidate. Seeds are averaged within case. No decision changes.",
    )
    details = page(link, sub, labels2, rows, "tradeoffs", tr("回到方法总览", "Back to summary"))
    save_json(target / "tradeoffs.json", report)
    (target / "tradeoffs.html").write_text(summary, encoding="utf8")
    (target / "cases.html").write_text(details, encoding="utf8")
