"""Seal a continuation decision from early VALID observations, then audit it.

All methods finish the audit. A policy result never promotes a diagnostic arm.
The caller is responsible for the authenticity of the submitted digests.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from math import comb
from pathlib import Path
import re
from statistics import mean

from .fetch import save_json
from .trials import Plan, _number, digest, review

TRACE = ("initial_digest", "epoch_order_hash", "prefix_digest", "model_digest")


@dataclass(frozen=True)
class Rule:
    """Keep one secondary specialist, falling back to the original list on overlap."""

    secondary: str
    size: int = 2
    period: str = "fixed"
    proxy: str = ""
    fixed: list[str] = field(default_factory=list)

    def __post_init__(self):
        if type(self.size) is not int or self.size < 2:
            raise ValueError("Keep at least two methods")
        if (
            not isinstance(self.secondary, str)
            or not self.secondary.strip()
            or not isinstance(self.proxy, str)
        ):
            raise ValueError("Supply metric names")
        if self.period not in ("fixed", "later"):
            raise ValueError("Choose fixed or later VALID")
        if not isinstance(self.fixed, list) or not all(isinstance(v, str) for v in self.fixed):
            raise ValueError("Invalid fixed control")
        if self.fixed and (len(self.fixed) != self.size or len(set(self.fixed)) != self.size):
            raise ValueError("The fixed control must use equally many unique methods")


def _period(plan):
    span = plan.budget.get("valid_percent")
    if span is None and "valid_percent" not in plan.budget:
        return None
    if (
        not isinstance(span, list)
        or len(span) != 2
        or not all(_number(x) for x in span)
        or not 0 <= span[0] < span[1] <= 100
    ):
        raise ValueError("Invalid half-open validation interval")
    return span


def _check(rule: Rule, p: Plan, q: Plan):
    if p.stage != "exploration" or q.stage != "exploration":
        raise ValueError("Only single-seed exploration is eligible")
    if rule.size >= len(p.methods) or not set(rule.fixed) <= set(p.methods):
        raise ValueError("Leave at least one method out and name only registered controls")
    metrics = [p.primary, rule.secondary] + ([rule.proxy] if rule.proxy else [])
    if len(metrics) != len(set(metrics)) or not set(metrics) <= set(p.directions):
        raise ValueError("Use distinct registered metrics")

    def common(plan):
        spec = plan.definition()
        spec.pop("question")
        fields = spec["budget"]
        for key in ("pin", "epochs", "valid_percent"):
            fields.pop(key, None)
        return spec

    if digest(common(p)) != digest(common(q)):
        raise ValueError("Plan, training data contract or shared budget changed")
    lo, hi = p.budget.get("epochs"), q.budget.get("epochs")
    if type(lo) is not int or type(hi) is not int or not 0 < lo < hi:
        raise ValueError("Require strictly increasing epoch counts")
    a, b = _period(p), _period(q)
    if rule.period == "later":
        if a is None or b is None or b[0] < a[1]:
            raise ValueError("Expected disjoint, ordered validation periods")
    elif a != b:
        raise ValueError("Expected the same validation interval")


def _index(plan, rows, rule, *, early):
    reviewed = review(plan, rows)
    if reviewed["missing"] or reviewed["failures"]:
        raise ValueError("Keep the failures and complete every registered method before scoring")
    names = [plan.primary, rule.secondary]
    if rule.proxy and early:
        names.append(rule.proxy)
    if plan.null_metric:
        names.append(plan.null_metric)
    index = {case: {} for case in plan.cases}
    for row in rows:
        for key in TRACE:
            value = row.get(key)
            if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
                raise ValueError("Invalid trajectory evidence for " + key)
        if early and row["model_digest"] != row["prefix_digest"]:
            raise ValueError("Early checkpoint differs from the prefix")
        if not all(_number(row["metrics"].get(k)) for k in names):
            raise ValueError("Incomplete selection or evaluation metrics")
        index[row["case"]][row["method"]] = row
    return index


def _rank(plan, rows, metric):
    sign = 1 if plan.directions[metric] == "min" else -1
    return sorted(plan.methods, key=lambda m: sign * rows[m]["metrics"][metric])


def _choices(rule, p, rows):
    order = _rank(p, rows, p.primary)
    top = order[: rule.size]

    def reserve(other):
        best = other[0]
        return top if best in top else top[:-1] + [best]

    result = {"primary": top, "reserve": reserve(_rank(p, rows, rule.secondary))}
    if rule.proxy:
        proxy = _rank(p, rows, rule.proxy)
        result.update(proxy=proxy[: rule.size], split=reserve(proxy))
    if rule.fixed:
        result["fixed"] = list(rule.fixed)
    return result


def seal(rule: Rule, p: Plan, early_rows, q: Plan):
    """Use only the late plan, never its scores or records."""
    _check(rule, p, q)
    evidence = list(early_rows)
    early = _index(p, evidence, rule, early=True)
    base = dict(
        schema=1,
        policy=asdict(rule),
        early=p.pin,
        late=q.pin,
        records=digest(evidence),
        selections={case: _choices(rule, p, early[case]) for case in p.cases},
    )
    return dict(**base, pin=digest(base))


def _score(plan, rule, case, selected):
    """Resolve ties in registered order, including the final single decision."""
    first, other = plan.primary, rule.secondary
    ranking = _rank(plan, case, first)
    by_other = _rank(plan, case, other)

    def get(m, k):
        return case[m]["metrics"][k]

    def regret(m, k):
        winner = ranking[0] if k == first else by_other[0]
        return abs(get(m, k) - get(winner, k))

    def hit(m):
        return int(get(m, first) == get(ranking[0], first))

    def single(m):
        result = dict(hit=hit(m), regret=regret(m, first), single_regret=regret(m, other))
        if plan.null_metric:
            sign = 1 if plan.directions[first] == "min" else -1
            result["beats_null"] = int(sign * (get(m, first) - get(m, plan.null_metric)) < 0)
        return result

    def evaluate(ids):
        a = next(m for m in ranking if m in ids)
        b = next(m for m in by_other if m in ids)
        return dict(
            chosen=a,
            specialist=b,
            **single(a),
            set_regret=regret(b, other),
            choice_cost=regret(a, other) - regret(b, other),
            chosen_values={k: get(a, k) for k in plan.directions},
        )

    # A method wins a uniformly random k-subset if it appears alongside
    # k-1 methods ranked below it. The two marginal expectations suffice.
    n = len(ranking)
    k = rule.size
    w = [comb(n - i - 1, k - 1) / comb(n, k) for i in range(n - k + 1)]

    def expectation(order, fn):
        return sum(mass * fn(order[i]) for i, mass in enumerate(w))

    values = {m: single(m) for m in ranking}
    uniform = {key: expectation(ranking, lambda m: values[m][key]) for key in values[ranking[0]]}
    uniform["set_regret"] = expectation(by_other, lambda m: regret(m, other))
    uniform["choice_cost"] = max(0.0, uniform["single_regret"] - uniform["set_regret"])
    return dict(
        winners=[m for m in ranking if hit(m)],
        optimum=get(ranking[0], first),
        best_secondary=get(by_other[0], other),
        outcomes={**{k: evaluate(ids) for k, ids in selected.items()}, "uniform": uniform},
    )


def replay(lock, pin, p, early_rows, q, late_rows):
    """Recompute choices, verify trajectory prefixes and count every case."""
    if not isinstance(lock, dict) or not isinstance(lock.get("policy"), dict):
        raise ValueError("Expected a shortlist file")
    try:
        rule = Rule(**lock["policy"])
    except TypeError as exc:
        raise ValueError("Invalid shortlist schema") from exc
    raw = list(early_rows)
    expected = seal(rule, p, raw, q)
    if expected["pin"] != pin or digest(lock) != digest(expected):
        raise ValueError("The shortlist or its evidence has changed")
    early = {(r["case"], r["method"]): r for r in raw}
    late_data = list(late_rows)
    late = _index(q, late_data, rule, early=False)
    same = (set(p.pairing) - {"budget_id", "valid_id"}) | set(TRACE[:-1])
    for key, a in early.items():
        case, method = key
        b = late[case][method]
        if any(a[k] != b[k] for k in same):
            raise ValueError("Training prefix, inputs or pairing evidence changed")
        if (a["valid_id"] == b["valid_id"]) != (rule.period == "fixed"):
            raise ValueError("Validation IDs disagree with the registered period change")
    selections = lock["selections"]
    cases = {key: _score(q, rule, batch, selections[key]) for key, batch in late.items()}
    totals = {}
    for name in cases[p.cases[0]]["outcomes"]:
        vals = [v["outcomes"][name] for v in cases.values()]
        totals[name] = {
            k: (sum if k in ("hit", "beats_null") else mean)(v[k] for v in vals)
            for k in ("hit", "beats_null", "regret", "single_regret", "set_regret", "choice_cost")
            if k in vals[0]
        }
    base, proposal = totals["primary"], totals["reserve"]
    checks = {
        "lower_regret": proposal["regret"] < base["regret"],
        "kept_winners": proposal["hit"] >= base["hit"],
        "specialist_kept": proposal["set_regret"] <= base["set_regret"],
        "single_preserved": proposal["single_regret"] <= base["single_regret"],
    }
    if p.null_metric:
        checks["beats_null"] = proposal["beats_null"] >= max(p.min_null_wins, base["beats_null"])
    return dict(
        schema=1,
        shortlist=pin,
        early=p.pin,
        late=q.pin,
        late_records=digest(late_data),
        policy=asdict(rule),
        seed=p.seeds[0],
        primary=p.primary,
        directions=p.directions,
        epochs=[p.budget["epochs"], q.budget["epochs"]],
        periods=[_period(p), _period(q)],
        expected=len(cases),
        prefixes=len(early),
        summary=totals,
        cases=cases,
        checks=checks,
        decision="check_fresh_data" if all(checks.values()) else "hold",
    )


def export_seal(lock, target: Path):
    if target.exists() and any(target.iterdir()):
        raise ValueError("Use a fresh shortlist directory")
    save_json(target / "shortlist.json", lock)


def export(report, target: Path, lang="en"):
    """Keep totals and individual decisions together on one searchable page."""
    from .views import cell, num, table_page

    if target.exists() and any(target.iterdir()):
        raise ValueError("Use a fresh replay directory")
    save_json(target / "replay.json", report)
    zh = lang == "zh"
    labels = {
        "primary": "按主指标",
        "reserve": "辅助保留",
        "fixed": "固定组",
        "proxy": "按代理指标",
        "split": "代理保留",
        "uniform": "随机期望",
    }

    def row(case, name, r):
        return [
            cell(case),
            cell(labels[name] if zh else name),
            cell(r.get("chosen", "—")),
            cell(r.get("specialist", "—")),
            num(r["hit"], 3),
            num(r["regret"], 4),
            num(r["set_regret"], 4),
            num(r["choice_cost"], 4),
            num(r["single_regret"], 4),
            num(r.get("beats_null"), 3),
        ]

    rows = [row("汇总" if zh else "Summary", k, v) for k, v in report["summary"].items()]
    for label, entry in report["cases"].items():
        rows.extend(row(label, k, v) for k, v in entry["outcomes"].items())
    cols = (
        [
            "任务",
            "规则",
            "主指标选定",
            "辅助最优",
            "命中",
            "主指标代价",
            "集合辅助代价",
            "定夺代价",
            "单模型辅助代价",
            "胜过空模型",
        ]
        if zh
        else [
            "Case",
            "Rule",
            "Chosen",
            "Specialist",
            "Hits",
            "Regret",
            "Set gap",
            "Choice cost",
            "Single gap",
            "Null wins",
        ]
    )
    p = report["policy"]
    title = "短训候选复核" if zh else "Shortlist replay"
    subtitle = (
        f"主指标 {report['primary']}，辅助指标 {p['secondary']}。汇总给出命中和胜过空模型的总数、各代价的任务均值。单模型辅助代价等于集合辅助代价加定夺代价。"
        if zh
        else f"Select on {report['primary']}. Audit {p['secondary']}. Totals count hits and null wins. Costs are means across cases. Single gap equals set gap plus choice cost."
    )
    verdict = (
        {"hold": "暂不推进", "check_fresh_data": "新数据复核"}[report["decision"]]
        if zh
        else report["decision"]
    )
    stats = [
        ("决定" if zh else "Policy", verdict),
        ("任务" if zh else "Cases", report["expected"]),
        ("名额" if zh else "Places", p["size"]),
        ("轨迹核验" if zh else "Prefixes", report["prefixes"]),
    ]
    footer = (
        "只评价候选保留规则。最终主指标选定的模型使用了后期验证结果。摘要一致不能证明观测独立或事先登记。"
        if zh
        else "Only the selection rule is under study. Final choices use later validation scores. Digests cannot establish independence or precommitment."
    )
    html = table_page(title, subtitle, stats, cols, rows, lang=lang, footer=footer)
    (target / "replay.html").write_text(html, encoding="utf8")
