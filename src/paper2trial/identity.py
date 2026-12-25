"""Exact identity checks across registered methods, at a chosen stage of a trial.

One group means the same recorded trace in every paired case and seed. No
result is removed and no equivalence outside the observed support is asserted.
"""

from __future__ import annotations

from collections import defaultdict
from itertools import combinations
import json
from pathlib import Path
import re

from . import bridge
from .fetch import save_json
from .trials import digest, review


def validate_field(plan, rows, field):
    """Reject common identifiers that enforce pairing before the comparison."""
    if (
        not isinstance(field, str)
        or field
        in {
            "plan",
            "binding",
            "budget_id",
            "train_id",
            "valid_id",
            "method",
            "case",
            "seed",
            "split",
            "status",
            "test_read",
            "input",
            "target",
            *plan.pairing,
        }
        or not re.fullmatch("[a-zA-Z][a-zA-Z_0-9]{0,63}", field)
    ):
        raise ValueError("Use a per-method SHA-256 field, not a pairing identifier")
    if any(not isinstance(r.get(field), str) or not re.fullmatch("[a-f0-9]{64}", r[field]) for r in rows):
        raise ValueError("Every observation must carry the requested trace")


def _groups(names, signature):
    classes = defaultdict(list)
    for key in names:
        classes[signature(key)].append(key)
    return list(classes.values())


def compare(folder: Path, project: Path, *, trace, upstream=None, kind="artifact"):
    """Rebuild the matrix and compare traces only within the same case and seed."""
    if kind not in ("artifact", "predictions"):
        raise ValueError("Choose artifact or predictions")
    if trace == upstream:
        raise ValueError("Choose different fields for upstream and downstream checks")
    binding = json.loads(bridge.read(folder / "binding.json"))
    plan = bridge.verify(binding, project)
    rows = bridge._load_rows(folder, binding["pin"])
    status = review(plan, rows)
    if status["missing"] or status["failures"]:
        raise ValueError("Identity audit requires a complete successful matrix")
    validate_field(plan, rows, trace)
    if upstream is not None:
        validate_field(plan, rows, upstream)
    cells = [(c, s) for c in plan.cases for s in plan.seeds]
    methods = plan.methods
    by = {(r["method"], r["case"], r["seed"]): r for r in rows}

    def levels(field):
        def signature(m):
            return tuple(by[m, c, s][field] for c, s in cells)

        return _groups(methods, signature)

    groups = levels(trace)
    cases = []
    total_distinct = 0
    for c, s in cells:
        local = _groups(methods, lambda m: by[m, c, s][trace])
        total_distinct += len(local)
        cases.append(dict(case=c, seed=s, distinct=len(local), shared=[g for g in local if len(g) > 1]))

    primary = plan.primary
    contrasts = []
    for left, right in combinations(methods, 2):
        counts = defaultdict(int)
        shared = defaultdict(int)
        conflicts = []
        for c, s in cells:
            a, b = by[left, c, s], by[right, c, s]
            same = a[trace] == b[trace]
            if same:
                shared[c] += 1
                counts["equal"] += 1
            if upstream is not None:
                if a[upstream] == b[upstream]:
                    counts["up_same_out_same" if same else "up_same_out_diff"] += 1
                else:
                    counts["up_diff_out_same" if same else "up_diff_out_diff"] += 1
            x, y = a["metrics"][primary], b["metrics"][primary]
            if x is None or y is None:
                counts["unknown_score"] += 1
            elif x != y and same:
                conflicts.append(dict(case=c, seed=s, left=x, right=y))
            elif x == y and not same:
                counts["tie_only"] += 1
        full = sum(n == len(plan.seeds) for n in shared.values())
        partial = len(shared) - full
        flow = None
        if upstream is not None:
            flow = {
                k: counts[k]
                for k in ("up_same_out_same", "up_same_out_diff", "up_diff_out_same", "up_diff_out_diff")
            }
        contrasts.append(
            dict(
                left=left,
                right=right,
                matching=counts["equal"],
                different=len(cells) - counts["equal"],
                all_seeds=full,
                mixed_seeds=partial,
                tied_score_only=counts["tie_only"],
                unknown_score=counts["unknown_score"],
                differing_scores=conflicts,
                flow=flow,
            )
        )
    contrasts.sort(key=lambda row: (-row["matching"], row["left"], row["right"]))
    disagreements = sum(len(x["differing_scores"]) for x in contrasts)
    result = dict(
        schema=1,
        binding=binding["pin"],
        plan=plan.pin,
        observations=digest(rows),
        kind=kind,
        trace=trace,
        upstream=upstream,
        primary=primary,
        control=plan.control,
        roles={m: binding["definition"]["entries"][m]["role"] for m in methods},
        summary=dict(
            arms=len(methods),
            cases=len(plan.cases),
            seeds=len(plan.seeds),
            cells=len(cells),
            records=len(rows),
            distinct_per_cell_sum=total_distinct,
            patterns=len(groups),
            mismatched_score_pairs=disagreements,
            inspect_metrics=kind == "predictions" and disagreements > 0,
        ),
        classes=groups,
        upstream_classes=levels(upstream) if upstream is not None else None,
        cells=cases,
        contrasts=contrasts,
    )
    return {**result, "pin": digest(result)}


def verify(report, folder, project, *, pin):
    if not isinstance(report, dict) or report.get("pin") != pin:
        raise ValueError("Wrong identity pin")
    current = compare(
        folder, project, trace=report.get("trace"), upstream=report.get("upstream"), kind=report.get("kind")
    )
    if current["pin"] != pin or digest(current) != digest(report):
        raise ValueError("Identity record changed")
    return True


def export(report, target: Path, lang="en"):
    from .views import cell, num, table_page

    if target.exists() and any(target.iterdir()):
        raise ValueError("Use a fresh identity directory")
    if digest({k: v for k, v in report.items() if k != "pin"}) != report["pin"]:
        raise ValueError("Identity report changed")
    s = report["summary"]
    zh = lang == "zh"

    def pick(en, cn):
        return cn if zh else en

    title = pick("Which methods produced identical records?", "哪些方法给出了相同记录？")
    note = (
        pick(
            "One comparison per case and seed. An identical pattern matches across the entire matrix. Trace field ",
            "按同一任务和种子逐项配对，全表均相同才归入同一组。比较字段为 ",
        )
        + report["trace"]
    )
    if report["upstream"]:
        note += pick(". Upstream field ", "。上游字段为 ") + report["upstream"]
    if s["inspect_metrics"]:
        note += pick(
            ". Inspect identical prediction digests with different scores.",
            "。发现预测指纹相同、主指标不同的组合，请核对评分过程。",
        )
    stats = [
        (pick("Methods", "方法"), s["arms"]),
        (pick("Patterns", "全表指纹组"), s["patterns"]),
        (pick("Records", "记录"), s["records"]),
        (pick("Distinct within cells", "逐格去重后"), s["distinct_per_cell_sum"]),
    ]
    columns = (
        [
            "左方法",
            "右方法",
            "相同格",
            "不同格",
            "全种子相同的任务",
            "部分种子相同的任务",
            "指纹异分数同",
            "指纹同分数异",
            "分数缺失",
            "上游同下游异",
            "上游异下游同",
        ]
        if zh
        else [
            "Left",
            "Right",
            "Match",
            "Differ",
            "All seeds match",
            "Some seeds match",
            "Score tie only",
            "Scores differ on match",
            "Missing scores",
            "Same input / different trace",
            "Different input / same trace",
        ]
    )
    rows = []
    for x in report["contrasts"]:
        flow = x["flow"] or {}
        rows.append(
            [
                cell(x["left"]),
                cell(x["right"]),
                num(x["matching"]),
                num(x["different"]),
                num(x["all_seeds"]),
                num(x["mixed_seeds"]),
                num(x["tied_score_only"]),
                num(len(x["differing_scores"])),
                num(x["unknown_score"]),
                num(flow.get("up_same_out_diff")),
                num(flow.get("up_diff_out_same")),
            ]
        )
    note += pick(". Primary metric ", "。主指标为 ") + report["primary"]
    footer = pick(
        "A matching trace only identifies the chosen field in these observations. Inspect raw contracts, shapes and masks. Keep the original methods and decisions.",
        "指纹相同仅说明本次记录中的指定字段相同。请核对形状、单位、掩码和计算方式。保留全部方法和原判定。",
    )
    html = table_page(title, note, stats, columns, rows, lang=lang, footer=footer)
    save_json(target / "identity.json", report)
    (target / "identity.html").write_text(html, encoding="utf-8")
