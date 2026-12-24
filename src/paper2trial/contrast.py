"""Compare one fixed intervention across validation periods.

An observed median improvement in a surrogate or a subgroup is reported
separately from changes in the declared endpoint. Each panel keeps its own
denominator and review gates. The replication unit remains the case.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from statistics import median

from .fetch import save_json
from .trials import Plan, _average, _gain, _index, _number, digest, review


@dataclass(frozen=True)
class Contrast:
    candidate: str
    endpoint: str
    plans: list[str]
    min_wins: int
    min_gain_pct: float
    min_repeat_wins: int
    rivals: list[str] = field(default_factory=list)
    proxy: str = ""

    def check(self, plan: Plan):
        if not isinstance(self.rivals, list):
            raise ValueError("Rivals must be a list of method identifiers")
        labels = [self.candidate, plan.control, *self.rivals]
        if not all(isinstance(x, str) and x in plan.methods for x in labels) or len(set(labels)) != len(
            labels
        ):
            raise ValueError("Require distinct registered candidates, controls and rivals")
        if (
            not isinstance(self.endpoint, str)
            or self.endpoint not in plan.directions
            or not isinstance(self.proxy, str)
            or (self.proxy and self.proxy not in plan.directions)
            or self.proxy == self.endpoint
        ):
            raise ValueError("Choose a registered endpoint and an optional distinct proxy")
        if (
            not isinstance(self.plans, list)
            or not self.plans
            or not all(isinstance(p, str) for p in self.plans)
            or len(self.plans) != len(set(self.plans))
        ):
            raise ValueError("List each validation plan pin once")
        if (
            not _number(self.min_gain_pct)
            or self.min_gain_pct < 0
            or not all(
                type(n) is int and 1 <= n <= len(plan.cases) for n in (self.min_wins, self.min_repeat_wins)
            )
        ):
            raise ValueError("Set a nonnegative gain and positive case counts")


def _period(plan):
    bounds = plan.budget.get("valid_percent")
    if (
        not isinstance(bounds, list)
        or len(bounds) != 2
        or not all(_number(n) for n in bounds)
        or not 0 <= bounds[0] < bounds[1] <= 100
    ):
        raise ValueError("Register a half-open valid_percent interval per plan")
    return bounds


def _invariant(plan):
    definition = plan.definition()
    # The snapshot pin includes the validation range in many runners. Keep
    # every other training detail and record both original pins in the report.
    budget = definition["budget"]
    budget.pop("valid_percent", None)
    budget.pop("pin", None)
    return digest(definition)


def _contrast(plan, index, candidate, rival, metric):
    changes = []
    for case in plan.cases:

        def score(method):
            rows = [index.get((case, s, method)) for s in plan.seeds]
            if any(not r or r["status"] != "ok" for r in rows):
                return None
            return _average([r["metrics"][metric] for r in rows])

        a, b = score(rival), score(candidate)
        delta, gain = _gain(a, b, plan.directions[metric])
        changes.append(dict(case=case, base=a, candidate=b, delta=delta, gain_pct=gain))
    gains = [r["gain_pct"] for r in changes if _number(r["gain_pct"])]
    wins = [r["case"] for r in changes if _number(r["gain_pct"]) and r["gain_pct"] > 0]
    full = len(gains) == len(changes)
    return dict(
        rival=rival,
        metric=metric,
        direction=plan.directions[metric],
        wins=wins,
        cases=changes,
        complete=full,
        median_pct=median(gains) if full else None,
        worst_pct=min(gains) if full else None,
    )


def _match(index, plan, anchor, seen):
    ids = set()
    actual = {}
    for (case, seed, method), row in index.items():
        if row["status"] != "ok":
            continue
        ids.add(row["valid_id"])
        unit = (case, seed)
        if actual.setdefault(unit, row["valid_id"]) != row["valid_id"]:
            raise ValueError("Unpaired validation evidence")
        fixed = {k: row[k] for k in plan.pairing if k not in ("budget_id", "valid_id")}
        if anchor.setdefault(unit, fixed) != fixed:
            raise ValueError("Different TRAIN, input, target or other paired conditions")
    if ids & seen:
        raise ValueError("Reused validation identity")
    seen.update(ids)


def compare(policy: Contrast, panels):
    """Recalculate every review. The strongest positive decision asks for a new check."""
    pairs = list(panels)
    if not pairs:
        raise ValueError("Supply comparison panels")
    first = pairs[0][0]
    policy.check(first)
    if policy.plans != [p.pin for p, _ in pairs]:
        raise ValueError("Missing, reordered or changed validation plans")
    base = _invariant(first)
    targets = [first.control, *policy.rivals]
    seen = set()
    anchor = {}
    repeated = {r: set(first.cases) for r in targets}
    outputs = []
    previous_end = 0
    issues = []
    missing = False
    for plan, rows in pairs:
        if _invariant(plan) != base:
            raise ValueError("Only validation intervals and their snapshot pin may vary")
        period = _period(plan)
        if period[0] < previous_end:
            raise ValueError("Overlapping or unordered validation intervals")
        previous_end = period[1]
        rows = list(rows)
        index, _ = _index(plan, rows)
        _match(index, plan, anchor, seen)
        report = review(plan, rows)
        summary = next(m for m in report["methods"] if m["method"] == policy.candidate)
        if summary["decision"] != "replicate":
            issues.extend([f"{period} / {v}" for v in summary["reasons"]])
        if report["missing"] or report["failures"] or summary["decision"] == "incomplete":
            missing = True
            issues.append(f"{period} / incomplete registered matrix")
        contrasts = []
        for rival in targets:
            outcome = _contrast(plan, index, policy.candidate, rival, policy.endpoint)
            proxy = _contrast(plan, index, policy.candidate, rival, policy.proxy) if policy.proxy else None
            repeated[rival].intersection_update(outcome["wins"])
            if not outcome["complete"] or (proxy and not proxy["complete"]):
                kind = "unavailable"
                missing = True
                issues.append(f"{period} / {rival} / undefined metric or zero reference")
            else:
                positive = outcome["median_pct"] > 0
                p = proxy and proxy["median_pct"] > 0
                if not proxy:
                    kind = "endpoint" if positive else "neither"
                elif positive:
                    kind = "both" if p else "endpoint"
                else:
                    kind = "proxy" if p else "neither"
                if (
                    not positive
                    or outcome["median_pct"] < policy.min_gain_pct
                    or len(outcome["wins"]) < policy.min_wins
                ):
                    issues.append(f"{period} / {rival} / endpoint gate")
            contrasts.append(dict(rival=rival, endpoint=outcome, proxy=proxy, median_improvement=kind))
        outputs.append(
            dict(
                period=period,
                plan=plan.pin,
                snapshot=plan.budget.get("pin"),
                primary_review=summary,
                contrasts=contrasts,
                missing=report["missing"],
                failures=report["failures"],
            )
        )
    joint = set.intersection(*repeated.values())
    if len(joint) < policy.min_repeat_wins:
        issues.append("Too few cases beat every comparator in every period")
    if len(outputs) < 2:
        issues.append("One period only")
    decision = "incomplete" if missing else "hold" if issues else "check_fresh_data"
    return dict(
        policy=asdict(policy),
        policy_pin=digest(asdict(policy)),
        evaluation_unit="case",
        expected=len(first.cases),
        primary=first.primary,
        control=first.control,
        periods=outputs,
        repeat_wins={r: sorted(s) for r, s in repeated.items()},
        joint_wins=sorted(joint),
        decision=decision,
        reasons=issues,
        warning="Descriptive VALID audit. Different IDs and declared ranges cannot prove disjoint observations, independent fits, prior registration or a causal mechanism.",
    )


def export(report, target: Path, lang="en"):
    if target.exists() and any(target.iterdir()):
        raise ValueError("Use a fresh contrast directory")
    save_json(target / "contrast.json", report)
    zh = lang == "zh"

    def label(x):
        return str(x).replace("|", "/").replace("<", "&lt;").replace("\n", " ").replace("\r", " ")

    def number(x):
        return "—" if x is None else f"{x:+.2f}%"

    p = report["policy"]
    heading = "验证分段对照" if zh else "Validation contrasts"
    decisions = {"check_fresh_data": "值得在新数据复核", "hold": "暂不推进", "incomplete": "证据不完整"}
    what = {
        "endpoint": "终点",
        "proxy": "辅助指标",
        "both": "两项",
        "neither": "均无",
        "unavailable": "缺失",
    }
    result = decisions[report["decision"]] if zh else report["decision"]
    lines = [
        f"# {heading} · {label(p['candidate'])}",
        "",
        f"**{result}**",
        "",
        ("每个时段都胜过所有对照的任务" if zh else "Cases beating every control in every period")
        + f" · {len(report['joint_wins'])}/{report['expected']}",
        "",
        (
            "正值代表改善，表中为配对相对变化的中位数。决策还要求原计划、最差对照、胜出任务数和完整性检查通过。"
            if zh
            else "Positive median paired gains indicate improvement. Review gates, comparators, wins and completeness still apply."
        ),
        "",
        ("|验证段 %|对照|终点 " if zh else "|Period %|Comparator|Endpoint ")
        + label(p["endpoint"])
        + ("|辅助 " if zh else "|Proxy ")
        + label(p["proxy"] or "—")
        + ("|终点胜出|中位数改善|" if zh else "|Endpoint wins|Improved medians|"),
        "|---|---|---:|---:|---:|---|",
    ]
    for run in report["periods"]:
        a, b = run["period"]
        for r in run["contrasts"]:
            v = r["endpoint"]
            proxy = number(r["proxy"]["median_pct"]) if r["proxy"] else "—"
            kind = r["median_improvement"]
            lines.append(
                f"|[{a}, {b})|{label(r['rival'])}|{number(v['median_pct'])}|{proxy}|{len(v['wins'])}/{report['expected']}|{what[kind] if zh else kind}|"
            )
    lines.extend(
        [
            "",
            (
                "固定任务集合，验证时间段不能当成新增独立样本。登记区间与指纹无法证明底层观测互斥、事前登记或机制因果关系。"
                if zh
                else report["warning"]
            ),
            "",
        ]
    )
    if report["reasons"]:
        lines.append("## 未通过的检查" if zh else "## Checks to revisit")
        lines.extend(["", *["- " + label(s) for s in report["reasons"]]])
    (target / "contrast.md").write_text("\n".join(lines) + "\n", encoding="utf8")
