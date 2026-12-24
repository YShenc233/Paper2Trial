"""Do cheap training runs preserve the ranking of the same methods?

All inputs are local VALID records from registered trials. This is an audit
of a screening procedure, never a winner selector or a significance test.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from itertools import combinations
import json
import math
from pathlib import Path
from statistics import mean, median

from .fetch import save_json
from .trials import Plan, _index, _number, digest


@dataclass(frozen=True)
class Policy:
    methods: list[str]
    cases: list[str]
    reference: str
    metric: str
    top_k: int
    min_tau: float
    min_overlap: float
    min_reference_wins: int
    varying: list[str]

    def __post_init__(self):
        if not 2 <= len(self.methods) <= 256 or self.reference not in self.methods:
            raise ValueError("Choose 2–256 methods including a common reference")
        for keys in (self.methods, self.cases, self.varying):
            if (
                not keys
                or len(keys) != len(set(keys))
                or any(not isinstance(k, str) or not k.strip() for k in keys)
            ):
                raise ValueError("List distinct methods, cases and budget differences")
        if type(self.top_k) is not int or not 1 <= self.top_k < len(self.methods):
            raise ValueError("Use a top-k smaller than the number of methods")
        if not (
            _number(self.min_tau)
            and -1 <= self.min_tau <= 1
            and _number(self.min_overlap)
            and 0 <= self.min_overlap <= 1
            and type(self.min_reference_wins) is int
            and 0 <= self.min_reference_wins <= len(self.cases)
        ):
            raise ValueError("Invalid audit thresholds")


def tau_b(a, b):
    """Kendall's tau-b for paired ranks. Ties count in the appropriate denominator."""
    if len(a) != len(b):
        raise ValueError("Unmatched ranks")
    x = y = net = 0
    for i, j in combinations(range(len(a)), 2):
        u = int(a[i] > a[j]) - int(a[i] < a[j])
        v = int(b[i] > b[j]) - int(b[i] < b[j])
        x += bool(u)
        y += bool(v)
        net += u * v
    return net / math.sqrt(x * y) if x and y else None


def membership(values, k):
    """Fractional membership for tied scores at the cutoff, higher is better."""
    boundary = sorted(values, reverse=True)[k - 1]
    left = k - sum(v > boundary for v in values)
    ties = values.count(boundary)
    return [float(v > boundary) if v != boundary else left / ties for v in values]


def case_audit(early, late, k):
    tau = tau_b(early, late)
    a = membership(early, k)
    b = membership(late, k)
    overlap = sum(min(x, y) for x, y in zip(a, b, strict=True)) / k
    chosen = membership(early, 1)
    regret = max(late) - sum(x * y for x, y in zip(chosen, late, strict=True))
    return dict(tau=tau, overlap=overlap, regret=max(0.0, regret), short_membership=a, long_membership=b)


def _validate(p, q, policy):
    if p.stage != "exploration" or q.stage != "exploration" or p.seeds != q.seeds:
        raise ValueError("Use the same one exploration seed on both sides")
    for plan in (p, q):
        if not set(policy.methods) <= set(plan.methods) or set(policy.cases) != set(plan.cases):
            raise ValueError("Predeclare all cases and the same subset of arms")
        if plan.primary != policy.metric or (policy.min_reference_wins and not plan.null_metric):
            raise ValueError("Primary or null metric not declared")
    if (
        p.directions[p.primary] != q.directions[q.primary]
        or p.null_metric != q.null_metric
        or set(p.pairing) != set(q.pairing)
    ):
        raise ValueError("Mismatch in direction, null or pairing rules")
    differing = {
        key
        for key in p.budget.keys() | q.budget.keys()
        if key not in p.budget or key not in q.budget or digest(p.budget[key]) != digest(q.budget[key])
    }
    if not differing or not differing <= set(policy.varying):
        raise ValueError("Budgets must differ only on declared axes")
    return sorted(differing)


def audit(policy: Policy, early: Plan, early_rows, late: Plan, late_rows):
    axes = _validate(early, late, policy)
    indices = (_index(early, early_rows)[0], _index(late, late_rows)[0])
    direction = 1 if early.directions[policy.metric] == "max" else -1
    seed = early.seeds[0]
    fields = set(early.pairing) - {"budget_id"}
    pairs = []
    missing = []
    for case in policy.cases:
        observed = None
        null = None
        scores = [[], []]
        for idx, side in enumerate(indices):
            for name in policy.methods:
                row = side.get((case, seed, name))
                if not row or row["status"] != "ok" or not _number(row["metrics"][policy.metric]):
                    missing.append(
                        dict(
                            case=case,
                            method=name,
                            budget=idx,
                            reason=(row or {}).get("reason", "absent or undefined metric"),
                        )
                    )
                    continue
                match = {k: row[k] for k in fields}
                if observed is not None and observed != match:
                    raise ValueError("Supports or inputs differ across budgets or methods")
                observed = match
                if early.null_metric:
                    value = row["metrics"][early.null_metric]
                    if not _number(value):
                        if policy.min_reference_wins:
                            missing.append(dict(case=case, method=name, budget=idx, reason="missing null"))
                            continue
                    elif null is not None and value != null:
                        raise ValueError("Null metric changed on the same support")
                    else:
                        null = value
                scores[idx].append(direction * row["metrics"][policy.metric])
        if any(len(side) != len(policy.methods) for side in scores):
            continue
        stats = case_audit(*scores, policy.top_k)

        def passed(side):
            if null is None:
                return None
            return side[policy.methods.index(policy.reference)] > null * direction

        pairs.append(
            dict(
                case=case,
                **stats,
                short_reference_beats_null=passed(scores[0]),
                long_reference_beats_null=passed(scores[1]),
                null=null,
                short=[direction * t for t in scores[0]],
                long=[direction * t for t in scores[1]],
            )
        )
    full = len(pairs) == len(policy.cases)

    def aggregate(key, fn=median):
        return fn([r[key] for r in pairs]) if full and all(r[key] is not None for r in pairs) else None

    tau = aggregate("tau")
    overlap = aggregate("overlap")
    wins = aggregate("short_reference_beats_null", sum)
    reasons = []
    if tau is None or overlap is None:
        reasons.append("missing results or all-tied ranks")
        decision = "incomplete"
    else:
        if tau < policy.min_tau:
            reasons.append("rank reversals")
        if overlap < policy.min_overlap:
            reasons.append("unstable shortlist")
        if policy.min_reference_wins and (wins is None or wins < policy.min_reference_wins):
            reasons.append("short reference too weak against null")
        decision = "screen" if not reasons else "diagnostics_only"
    return dict(
        policy=asdict(policy),
        policy_pin=digest(asdict(policy)),
        early=early.pin,
        late=late.pin,
        axes=axes,
        direction=early.directions[policy.metric],
        seed=seed,
        expected=len(policy.cases),
        completed=len(pairs),
        cases=pairs,
        missing=missing,
        median_tau=tau,
        median_overlap=overlap,
        short_reference_wins=wins,
        long_reference_wins=aggregate("long_reference_beats_null", sum),
        mean_selection_regret=aggregate("regret", mean),
        decision=decision,
        reasons=reasons,
    )


def read_pair(folder: Path):
    plan = Plan.read(folder / "plan.json")
    lines = (folder / "records.jsonl").read_text(encoding="utf8").splitlines()
    return plan, [json.loads(line) for line in lines if line.strip()]


def export(report, target: Path, lang="en"):
    """Write a short human-readable decision, all rank evidence is in JSON."""
    if target.exists() and any(target.iterdir()):
        raise ValueError("Use a fresh stability directory")
    save_json(target / "stability.json", report)
    zh = lang == "zh"
    decisions = {
        "incomplete": "证据不完整",
        "diagnostics_only": "仅用于诊断，不能据此淘汰候选",
        "screen": "可辅助初筛，仍需独立复核",
    }

    def num(v):
        return "—" if v is None else f"{v:.3f}"

    outcome = decisions[report["decision"]] if zh else report["decision"]
    lines = [
        "# " + ("短训排名能否外推" if zh else "Can a short run screen candidates?"),
        "",
        f"**{outcome}** · {report['completed']}/{report['expected']}",
        "",
        ("各任务中位数" if zh else "Case medians")
        + f" · Kendall τ-b {num(report['median_tau'])} · Top-{report['policy']['top_k']} "
        + ("重合度 " if zh else "overlap ")
        + num(report["median_overlap"]),
        "",
        ("短训参考胜过空模型" if zh else "Short reference beats the null")
        + f" · {num(report['short_reference_wins'])} / {report['expected']}",
        "",
        (
            "代价为按短训第一名选择时，在更高预算上的主指标损失。并列时均分名额。"
            if zh
            else "Regret measures lost performance at the later budget. Ties split the available slots."
        ),
        "",
        ("|任务|τ-b|重合度|选择代价|" if zh else "|Case|τ-b|Overlap|Regret|"),
        "|---|---:|---:|---:|",
    ]
    for r in report["cases"]:
        name = r["case"].replace("|", "/").replace("<", "&lt;").replace("\n", " ")
        lines.append(f"|{name}|{num(r['tau'])}|{num(r['overlap'])}|{num(r['regret'])}|")
    (target / "stability.md").write_text("\n".join(lines) + "\n", encoding="utf8")
