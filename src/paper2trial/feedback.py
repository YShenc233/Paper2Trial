"""Descriptive comparisons for the next literature search.

Never change the decision in a registered comparison. Alternative contrasts
and routing are post hoc, even when supplied with a pre-existing binding.
"""

from __future__ import annotations
from collections import Counter
from statistics import mean, median
import json
from pathlib import Path
import re

from . import bridge
from .trials import digest, review

CUES = {
    "coverage": ("安全指标未达标", "Safeguard failed"),
    "negative": ("负对照追平或更好", "Negative matched or beat candidate"),
    "ablation": ("消融对照追平或更好", "Ablation matched or beat candidate"),
    "overlap": ("至少一个任务的方案记录相同", "Matching observations in at least one case"),
    "support": ("部分任务缺少更新样本", "Some updates lack support"),
    "tradeoff": ("次要指标退步", "Secondary regression"),
    "baseline": ("未稳定超越简单预测", "Weak against a null"),
    "variation": ("不同任务的变化方向相反", "Gains and losses across cases"),
    "replication": ("需独立复验", "Independent replication"),
    "shortfall": ("总体主指标未达门槛", "Primary threshold missed"),
    "prior": ("领域近邻和简单对照", "Nearest prior work and simple controls"),
}


def compare(folder: Path, project: Path, method: str, *, trace=None):
    """Check sources, re-evaluate the matrix, then compare each fixed challenger."""
    receipt = json.loads((folder / "binding.json").read_text(encoding="utf8"))
    plan = bridge.verify(receipt, project)
    entries = receipt["definition"]["entries"]
    if method not in entries or entries[method]["role"] != "candidate":
        raise ValueError("Choose a registered candidate")
    rows = bridge._load_rows(folder, receipt["pin"])
    report = review(plan, rows)
    if report["missing"] or report["failures"]:
        raise ValueError("Incomplete matrix. Resolve or report all missing or failed cases first.")
    focus = next(x for x in report["methods"] if x["method"] == method)
    if focus["decision"] == "incomplete":
        raise ValueError("The candidate has unresolved metrics")
    primary = report["primary"]
    direction = 1 if plan.directions[primary] == "min" else -1
    index = {(r["method"], r["case"], r["seed"]): r for r in rows}
    if trace is not None:
        if trace in {
            "plan",
            "binding",
            "budget_id",
            "train_id",
            "valid_id",
            *plan.pairing,
        } or not re.fullmatch("[a-zA-Z][a-zA-Z_0-9]{0,63}", trace):
            raise ValueError("Use a per-method SHA-256 field, not a pairing identifier")
        if any(
            not isinstance(r.get(trace), str) or not re.fullmatch("[a-f0-9]{64}", r[trace]) for r in rows
        ):
            raise ValueError("Every observation must carry the requested trace")
    target = {x["case"]: x for x in report["cases"] if x["method"] == method}
    reasons = focus["reasons"]
    evidence = {"prior": [primary]}

    def note(key, item):
        evidence.setdefault(key, []).append(item)

    for reason in reasons:
        if reason.startswith("failed safeguard"):
            note("coverage", reason)
        if reason.startswith("regressed "):
            note("tradeoff", reason)
        if reason == "weak against null predictor":
            note("baseline", reason)
        if reason in {"too few case wins", "small median gain"}:
            note("shortfall", reason)
    if 0 < focus["wins"] < len(plan.cases) and any(
        x["metrics"][primary]["delta"] < 0 for x in target.values()
    ):
        note("variation", dict(wins=focus["wins"], cases=len(plan.cases)))
    for case in plan.cases:
        missing = [s for s in plan.seeds if index[method, case, s].get("supported") is False]
        if missing:
            note("support", dict(case=case, seeds=missing))
    rivals = []
    for other in plan.methods:
        if other == method:
            continue
        role = entries[other]["role"]
        results = []
        equal = []
        for case in plan.cases:
            same = trace and all(
                index[method, case, s][trace] == index[other, case, s][trace] for s in plan.seeds
            )
            if same:
                equal.append(case)

            def value(name):
                vs = [index[name, case, s]["metrics"][primary] for s in plan.seeds]
                return mean(vs) if None not in vs else None

            a, b = value(method), value(other)
            delta = direction * (b - a) if a is not None and b is not None else None
            results.append(dict(case=case, delta=delta, equal_trace=bool(same) if trace else None))
        counts = Counter(
            "unknown"
            if r["delta"] is None
            else "win"
            if r["delta"] > 0
            else "loss"
            if r["delta"] < 0
            else "tie"
            for r in results
        )
        margin = None if counts["unknown"] else median(v["delta"] for v in results)
        rivals.append(
            dict(
                method=other,
                role=role,
                median_delta=margin,
                wins=counts["win"],
                ties=counts["tie"],
                losses=counts["loss"],
                unknown=counts["unknown"],
                cases=results,
            )
        )
        if role in ("negative", "ablation") and margin is not None and margin <= 0:
            note(role, dict(method=other, median_delta=margin))
        if equal:
            note("overlap", dict(method=other, field=trace, matching_cases=equal))
    if focus["decision"] == "replicate":
        note("replication", method)
    prior = {source["work"] for entry in entries.values() for source in entry["evidence"]}
    return dict(
        binding=receipt["pin"],
        records=digest(rows),
        plan=plan.pin,
        question=plan.question,
        hypothesis=plan.hypothesis,
        falsifier=plan.falsifier,
        method=method,
        primary=primary,
        direction=plan.directions[primary],
        control=plan.control,
        registered=focus,
        trace=trace,
        signals=evidence,
        contrasts=rivals,
        prior=sorted(prior),
        scope="Post-hoc questions only. No new decision and no automatic training.",
    )
