"""Identify fixed-quota plans that cannot change selection probabilities."""

from __future__ import annotations

from collections import defaultdict
from fractions import Fraction
from itertools import groupby

from .allocation import _number
from .fetch import save_json
from .populations import _fields
from .quota_replay import _folder, freeze
from .trials import digest
from .views import cell, table_page


def _capacity(count, chance):
    """Fill as many eligible units as possible before one partial selection."""
    mass = count * chance
    full = int(mass)
    return full * (1 - chance) + max(Fraction(), mass - full - chance)


def _reason(n, k, m, movement, limit):
    if k in (0, n):
        return "fixed_quota"
    if m < 2:
        return "insufficient_priorities"
    if not movement:
        return "tied"
    return "saturated" if movement == limit else "partial"


def _amounts(shift, ceiling, unrestricted, n, span):
    bound = shift * span / n if span is not None else None
    if not shift:
        bound = Fraction()
    amounts = dict(shift=shift, ceiling=ceiling, unrestricted=unrestricted, mean_bound=bound)
    return dict(
        **{k: float(v) if v is not None else None for k, v in amounts.items()},
        exact={k: str(v) if v is not None else None for k, v in amounts.items()},
    )


def assess(plan, *, gain_span=None):
    """Audit a frozen quota plan before reading any outcomes.

    Missing priorities retain the uniform chance within each stratum. Shift is
    half the L1 distance from those uniform probabilities, in expected slots.
    The ceiling keeps the observed availability mask. Unrestricted assumes
    priorities for everyone. Both keep quotas fixed.

    Under additive, assignment-independent gains whose within-stratum range
    is at most gain_span, mean_bound bounds the absolute expected mean change
    against the lottery on the full cohort. The range is conditional on a
    stated assumption, never inferred from the plan. A zero shift determines
    zero expected mean change even without a range assumption.
    """
    _fields(plan, "design rates pin")
    if freeze(plan["design"]) != plan:
        raise ValueError("Changed frozen plan")
    span = _number(gain_span) if gain_span is not None else None
    if span is not None and span < 0:
        raise ValueError("Expected a nonnegative gain span")

    design = plan["design"]
    rates = {row["id"]: Fraction(row["probability"]) for row in plan["rates"]}
    slots = {row["id"]: row["slots"] for row in design["strata"]}
    strata = []
    totals = defaultdict(Fraction)
    for tag, group in groupby(design["units"], key=lambda row: row["stratum"]):
        units = list(group)
        n, k = len(units), slots[tag]
        m = sum(u["priority"] is not None for u in units)
        chance = Fraction(k, n)
        delta = [rates[u["id"]] - chance for u in units]
        shift = sum(map(abs, delta), Fraction()) / 2
        ceiling = _capacity(m, chance)
        unrestricted = _capacity(n, chance)
        if sum(delta) or not 0 <= shift <= ceiling <= unrestricted:
            raise ArithmeticError("Invalid selection probabilities")
        strata.append(
            dict(
                id=tag,
                units=n,
                slots=k,
                ranked=m,
                changed=sum(d != 0 for d in delta),
                uniform=str(chance),
                reason=_reason(n, k, m, shift, ceiling),
                **_amounts(shift, ceiling, unrestricted, n, span),
            )
        )
        totals["shift"] += shift
        totals["ceiling"] += ceiling
        totals["unrestricted"] += unrestricted

    counts = {k: sum(row[k] for row in strata) for k in ("units", "slots", "ranked", "changed")}
    summary = dict(**counts, **_amounts(**totals, n=len(rates), span=span))
    info = dict(
        schema=1,
        plan_pin=plan["pin"],
        uses_outcomes=False,
        question=design["question"],
        metric=design["metric"],
        gain_span=str(span) if span is not None else None,
        summary=summary,
        strata=strata,
    )
    return {**info, "pin": digest(info)}


def export(result, folder, lang="en"):
    if digest({k: v for k, v in result.items() if k != "pin"}) != result["pin"]:
        raise ValueError("Report changed before export")
    zh = lang == "zh"
    title = "优先级能改变多少名额？" if zh else "Can these priorities change who gets a slot?"
    reasons = {
        "fixed_quota": ("全选或全不选", "All or none"),
        "insufficient_priorities": ("可排序单位不足两个", "Fewer than two priorities"),
        "tied": ("同分使概率不变", "Ties preserve the lottery"),
        "partial": ("同分限制了调整", "Ties limit the shift"),
        "saturated": ("已达当前上限", "Current limit reached"),
    }
    s = result["summary"]
    stats = [
        ("概率有变化" if zh else "Changed probabilities", f"{s['changed']} / {s['units']}"),
        ("转移名额" if zh else "Shifted slots", s["exact"]["shift"]),
        ("当前上限" if zh else "Current limit", s["exact"]["ceiling"]),
        ("全员可排序时上限" if zh else "Limit with full coverage", s["exact"]["unrestricted"]),
        ("平均影响绝对值上限" if zh else "Absolute mean bound", s["exact"]["mean_bound"] or "—"),
    ]
    headers = (
        ["组", "名额", "有优先分", "概率变化", "转移名额", "当前上限", "全员可排序时上限", "解释"]
        if zh
        else ["Stratum", "Slots", "Scored", "Changed", "Shift", "Limit", "All scored", "Why"]
    )
    rows = [
        [
            cell(g["id"]),
            cell(g["slots"]),
            cell(f"{g['ranked']} / {g['units']}"),
            cell(g["changed"]),
            *(cell(g["exact"][k], sort=g[k]) for k in ("shift", "ceiling", "unrestricted")),
            cell(reasons[g["reason"]][0 if zh else 1]),
        ]
        for g in result["strata"]
    ]

    assumed = result["gain_span"] or "—"
    note = (
        f"未读结果。转移名额是相对组内抽签的概率增加量之和，可含小数。上限保留当前缺分者的抽签概率。"
        f"假设组内各单位的加时收益极差至多为 {assumed}，横线表示未知。能调整名额不代表效果会提高。"
        if zh
        else f"No outcomes read. Shift adds the increases in selection probability over the within-group lottery. "
        f"The current limit holds unscored units at lottery odds. The assumed within-group range of gains "
        f"is {assumed}. A dash means unknown. A positive shift alone cannot establish a benefit."
    )
    page = table_page(
        title,
        result["question"],
        stats,
        headers,
        rows,
        lang=lang,
        footer=f"{note} {result['metric']} · {result['pin']}",
    )
    _folder(folder)
    save_json(folder / "feasibility.json", result)
    (folder / "feasibility.html").write_text(page, encoding="utf8")
