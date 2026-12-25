"""A compact, read-only comparison of two experiment inventories.

Progress counters never imply evidence. Locked evaluations never contain
scores. A result may guide the next question only after a complete screen.
"""

from __future__ import annotations
from collections import Counter
from pathlib import Path

from .fetch import save_json
from .populations import _fields, _integer, _name
from .queue import _HASH, _time
from .trials import digest
from .views import cell, table_page

_STAGES = ("planned", "running", "paused", "finished", "archived")
_ACTIONS = {
    "verify": (
        "核对协议、版本或计数，暂停解释。",
        "Verify the protocol, revision or counts before interpreting this entry.",
    ),
    "failure": (
        "检查失败类型、资源与分母，保留失败记录。",
        "Check failure type, resources and denominator. Preserve failed attempts.",
    ),
    "locked": ("仅查看完成状态和存档情况。", "Check completion and archival status only."),
    "audit": (
        "先核对分母、缺失项和预先登记的对照。",
        "Audit support, missing results and the registered comparison.",
    ),
    "null": (
        "与空模型逐例配对，检查少报、误报和活动期表现。",
        "Pair with the null predictor. Inspect underprediction, false positives and active periods.",
    ),
    "guard": (
        "找保护指标退化的样例，再查能解释冲突的简化对照。",
        "Inspect cases failing a safeguard. Search for simpler explanations of the trade-off.",
    ),
    "replicate": (
        "换未参与筛选的时间或群体，复验最强反例。",
        "Replicate the strongest counterexample on untouched times or groups.",
    ),
    "diagnose": (
        "检查最差样例、相同输入的简单对照和重复尝试。",
        "Inspect worst cases, simple matched controls and previous attempts.",
    ),
    "archive": ("保留原记录和排除依据。", "Keep the record and its reason for exclusion."),
    "progress": (
        "继续查下一组问题，等完整比较。",
        "Research the next question while the comparison finishes.",
    ),
}


def _pin(v):
    if type(v) is not str or not _HASH.fullmatch(v):
        raise ValueError("Invalid fingerprint")
    return v


def _screen(s, total):
    _fields(s, "plan candidate control primary cases wins null_wins median_gain decision reasons")
    out = {k: _name(s[k]) for k in ("candidate", "control", "primary")}
    m = _integer(s["cases"])
    if not 1 <= m <= total or out["candidate"] == out["control"]:
        raise ValueError("Check case count and control")
    for k in ("wins", "null_wins"):
        if k == "null_wins" and s[k] is None:
            continue
        if _integer(s[k]) > m:
            raise ValueError("Too many wins")
    gain = s["median_gain"]
    if gain is not None and (type(gain) not in (float, int) or not -1e300 < gain < 1e300):
        raise ValueError("Invalid or non-finite relative gain")
    d = s["decision"]
    why = s["reasons"]
    if d not in ("hold", "incomplete", "replicate") or type(why) is not list:
        raise ValueError("Bad screen decision")
    reasons = [_name(r) for r in why]
    if d == "replicate" and (gain is None or reasons):
        raise ValueError("Unresolved screening result")
    if d != "replicate" and not reasons:
        raise ValueError("Supply the reason for holding the comparison")
    return dict(
        out,
        plan=_pin(s["plan"]),
        cases=m,
        wins=s["wins"],
        null_wins=s["null_wins"],
        median_gain=gain,
        decision=d,
        reasons=reasons,
    )


def census(snapshot):
    """Normalize one inventory. Unknown fields and repeated protocols are errors."""
    _fields(snapshot, "observed studies")
    _time(snapshot["observed"])
    studies = snapshot["studies"]
    if type(studies) is not list:
        raise ValueError("Expected a study list")
    rows = {}
    seen = set()
    for item in studies:
        _fields(item, "id protocol scope total completed failed stage question screen")
        ident, protocol = _name(item["id"]), _pin(item["protocol"])
        if ident in rows or protocol in seen:
            raise ValueError("Repeated study or protocol")
        seen.add(protocol)
        total, done, failed = (_integer(item[k]) for k in ("total", "completed", "failed"))
        scope, stage = item["scope"], item["stage"]
        if scope not in ("validation", "locked") or stage not in _STAGES:
            raise ValueError("Unknown scope or stage")
        if (
            total == 0
            or done + failed > total
            or (stage == "planned" and done + failed)
            or (stage == "finished" and done != total)
        ):
            raise ValueError("Inconsistent completion counts")
        screen = item["screen"]
        if screen is not None:
            if scope != "validation" or stage != "finished":
                raise ValueError("Only a finished validation study may supply a screen")
            screen = _screen(screen, total)
        rows[ident] = dict(
            id=ident,
            protocol=protocol,
            scope=scope,
            stage=stage,
            question=_name(item["question"]),
            total=total,
            completed=done,
            failed=failed,
            screen=screen,
        )
    return rows


def _concern(old, new):
    if not new:
        return "missing"
    if not old:
        return ""
    if old["protocol"] != new["protocol"]:
        return "protocol_change"
    if old["scope"] != new["scope"] or old["total"] != new["total"]:
        return "scope_change"
    if any(old[k] > new[k] for k in ("completed", "failed")):
        return "counter_decrease"
    if old["stage"] == "archived" and new["stage"] != "archived":
        return "reopened"
    if new["stage"] == "archived":
        return ""
    if old["stage"] == "finished" and new["stage"] != "finished":
        return "reopened"
    if old["screen"] is not None and old["screen"] != new["screen"]:
        return "revised_screen"
    return ""


def _focus(row):
    if row["stage"] == "archived":
        return "archive"
    if row["failed"] or row["stage"] == "paused":
        return "failure"
    if row["scope"] == "locked":
        return "locked"
    if row["stage"] != "finished":
        return "progress"
    screen = row["screen"]
    if not screen or screen["decision"] == "incomplete":
        return "audit"
    if screen["decision"] == "replicate":
        return "replicate"
    if "weak against null predictor" in screen["reasons"]:
        return "null"
    if any(w.startswith(("failed safeguard", "regressed ")) for w in screen["reasons"]):
        return "guard"
    return "diagnose"


def compare(previous, current):
    """Report changes only. Full snapshots, their sources and earlier failures stay with the caller."""
    a, b = census(previous), census(current)
    if _time(previous["observed"]) >= _time(current["observed"]):
        raise ValueError("Use strictly increasing observation times")
    entries = []
    before = {v["protocol"]: k for k, v in a.items()}
    counts = Counter()
    new_completed = 0
    for ident in sorted(set(a) | set(b)):
        one, two = a.get(ident), b.get(ident)
        if one == two:
            continue
        error = _concern(one, two)
        if two and before.get(two["protocol"], ident) != ident:
            error = "reassigned"
        key = "verify" if error else _focus(two)
        counts[key] += 1
        row = two or one
        diff = two["completed"] - one["completed"] if one and not error else None
        if diff is not None:
            new_completed += diff
        # An amendment or missing ID does not transfer either screen into the reading suggestions.
        entries.append(
            dict(
                id=ident,
                focus=key,
                concern=error or None,
                protocol=row["protocol"],
                previous_protocol=one["protocol"] if one else None,
                previous_stage=one["stage"] if one else None,
                stage=two["stage"] if two else None,
                scope=row["scope"],
                completed=two["completed"] if two else None,
                failed=two["failed"] if two else None,
                total=two["total"] if two else None,
                new_completions=diff,
                question=row["question"],
                screen=None if error else two["screen"],
            )
        )
    entries.sort(key=lambda item: list(_ACTIONS).index(item["focus"]))
    info = dict(
        schema=1,
        previous=digest(previous),
        current=digest(current),
        since=previous["observed"],
        observed=current["observed"],
        changed=len(entries),
        unchanged=len(set(a) | set(b)) - len(entries),
        comparable_completions=new_completed,
        concerns=counts["verify"],
        focus=dict(sorted(counts.items())),
        entries=entries,
    )
    return dict(info, pin=digest(info))


def export(report, folder: Path, lang="en"):
    if report.get("pin") != digest({k: v for k, v in report.items() if k != "pin"}):
        raise ValueError("Report changed")
    zh = lang == "zh"
    headings = (
        [
            "项目",
            "变化",
            "新完成",
            "完成 / 总数",
            "失败",
            "先检查什么",
            "问题",
            "原对照",
            "胜 / 案例",
            "胜空模型",
            "改善中位数",
            "依据",
            "协议",
        ]
        if zh
        else [
            "Study",
            "Transition",
            "New",
            "Done / total",
            "Failed",
            "Next check",
            "Question",
            "Control",
            "Wins / cases",
            "Beat null",
            "Median gain",
            "Evidence",
            "Protocol",
        ]
    )
    stats = (
        ["有变化", "未变化", "可比新增结果", "待核实"]
        if zh
        else ["Changed", "Unchanged", "Comparable completions", "Verify"]
    )
    fields = ("changed", "unchanged", "comparable_completions", "concerns")
    body = []
    for e in report["entries"]:
        s = e["screen"]
        result = "–" if not s or s["median_gain"] is None else f"{s['median_gain']:+.2f}%"
        info = [
            e["id"],
            (e["previous_stage"] or "–") + " → " + (e["stage"] or "–"),
            e["new_completions"],
            f"{e['completed']} / {e['total']}" if e["stage"] else "–",
            e["failed"],
            _ACTIONS[e["focus"]][0 if zh else 1],
            e["question"],
            f"{s['candidate']} / {s['control']} · {s['primary']}" if s else "–",
            f"{s['wins']} / {s['cases']}" if s else "–",
            s["null_wins"] if s else None,
            result,
            e["concern"] or (" · ".join([s["decision"], *s["reasons"]]) if s else "–"),
            e["protocol"],
        ]
        body.append([cell("–" if x is None else x) for x in info])
    foot = (
        "只列变化。首次出现、消失或待核实的项目不计入可比新增结果。通过初筛仍要独立复验。先核对实时额度，历史报告不授权继续工作。"
        if zh
        else "Only changes appear here. New, missing and disputed studies contribute no comparable progress. Replication is pending. Always check the current budget separately."
    )
    page = table_page(
        "这次需要看什么" if zh else "What changed",
        report["since"] + " → " + report["observed"],
        list(zip(stats, [report[k] for k in fields])),
        headings,
        body,
        lang=lang,
        footer=foot,
    )
    folder.mkdir(exist_ok=True, parents=True)
    save_json(folder / "changes.json", report)
    (folder / "changes.html").write_text(page, encoding="utf8")
