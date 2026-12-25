"""Audit unit identity and time coverage before inspecting predictive outcomes.

Each case is a single independently fitted comparison. List all inputs to that
fit, including any pretraining or adaptation data available at unit level.
Ranges are half open and use the same coordinate system within each unit.
"""

from __future__ import annotations

from bisect import bisect_right
from collections import Counter, defaultdict
import json
from pathlib import Path
import unicodedata

from .fetch import save_json
from .trials import digest
from .views import cell, num, table_page


def _unique(pairs):
    obj = {}
    for k, v in pairs:
        if k in obj:
            raise ValueError("Repeated object key")
        obj[k] = v
    return obj


def read(path: Path):
    return json.loads(path.read_text(encoding="utf8"), object_pairs_hook=_unique)


def _fields(x, required):
    if type(x) is not dict or set(x) != set(required.split()):
        raise ValueError(f"Expected exactly the fields {required}")


def _name(x):
    if (
        not isinstance(x, str)
        or not 0 < len(x) <= 180
        or x != x.strip()
        or any(unicodedata.category(c).startswith("C") for c in x)
    ):
        raise ValueError("Use nonempty identifiers without control characters or surrounding spaces")
    return unicodedata.normalize("NFC", x)


def _integer(x):
    if type(x) is not int or not 0 <= x <= 2**63 - 1:
        raise ValueError("Expected a nonnegative integer coordinate")
    return x


def _support(rows):
    if type(rows) is not list or not rows:
        raise ValueError("Both fit and evaluation need at least one interval")
    parts = defaultdict(list)
    for r in rows:
        if type(r) is not list or len(r) != 3:
            raise ValueError("Expected [unit, begin, end]")
        unit, lo, hi = _name(r[0]), _integer(r[1]), _integer(r[2])
        if lo >= hi:
            raise ValueError("An interval must have positive length")
        parts[unit].append((lo, hi))
    result = {}
    for unit, ranges in sorted(parts.items()):
        # Unions avoid counting the same observation repeatedly for sliding windows.
        union = []
        for a, b in sorted(ranges):
            if union and a <= union[-1][1]:
                union[-1][1] = max(union[-1][1], b)
            else:
                union.append([a, b])
        result[unit] = union
    return result


def _compare(left, right):
    if not left:
        return "unseen", 0, None
    ends = [b for _, b in left]
    distance = None
    overlap = 0
    for a, b in right:
        pos = bisect_right(ends, a)
        if pos:
            gap = a - ends[pos - 1]
            distance = gap if distance is None else min(distance, gap)
        while pos < len(left) and left[pos][0] < b:
            u, v = left[pos]
            overlap += min(v, b) - max(u, a)
            pos += 1
        if pos < len(left):
            gap = left[pos][0] - b
            distance = gap if distance is None else min(distance, gap)
    if overlap:
        return "overlap", overlap, 0
    if ends[-1] <= right[0][0]:
        return "later", 0, distance
    if right[-1][1] <= left[0][0]:
        return "earlier", 0, distance
    return "interleaved", 0, distance


def audit(spec):
    """Determine support per fitted case, then count distinct units within namespace."""
    _fields(spec, "schema cases")
    if _integer(spec["schema"]) != 1 or type(spec["cases"]) is not list or not spec["cases"]:
        raise ValueError("Expected a nonempty schema 1 case list")
    seen = set()
    canonical = []
    rows = []
    units = set()
    groups = defaultdict(list)
    for c in spec["cases"]:
        _fields(c, "case namespace claim gap fit evaluate")
        name = _name(c["case"])
        namespace = _name(c["namespace"])
        claim = _name(c["claim"])
        if name in seen or claim not in {"describe", "unseen", "later"}:
            raise ValueError("Case IDs must be unique and claims must be describe, unseen or later")
        seen.add(name)
        gap = _integer(c["gap"])
        fit = _support(c["fit"])
        test = _support(c["evaluate"])
        canonical.append(dict(case=name, namespace=namespace, claim=claim, gap=gap, fit=fit, evaluate=test))
        for unit, ranges in test.items():
            units.add((namespace, unit))
            used = fit.get(unit, [])
            kind, overlap, nearest = _compare(used, ranges)
            problems = []
            if overlap:
                problems.append("overlap")
            elif nearest is not None and nearest < gap:
                problems.append("gap")
            if claim != "describe" and kind != claim:
                problems.append("claim")
            record = dict(
                case=name,
                namespace=namespace,
                unit=unit,
                claim=claim,
                observed=kind,
                fit_units=len(fit),
                fit_length=sum(b - a for a, b in used),
                evaluation_length=sum(b - a for a, b in ranges),
                shared_length=overlap,
                nearest_gap=nearest,
                required_gap=gap,
                issues=problems,
            )
            rows.append(record)
            groups[name].append(record)
    counts = Counter(r["observed"] for r in rows)
    details = []
    for name, items in sorted(groups.items()):
        kinds = sorted({x["observed"] for x in items})
        details.append(
            dict(
                case=name,
                namespace=items[0]["namespace"],
                claim=items[0]["claim"],
                kinds=kinds,
                units=len(items),
                flagged=sum(bool(x["issues"]) for x in items),
            )
        )
    report = dict(
        schema=1,
        input_digest=digest(dict(schema=1, cases=sorted(canonical, key=lambda x: x["case"]))),
        cases=len(seen),
        distinct_evaluation_units=len(units),
        case_units=len(rows),
        counts=dict(sorted(counts.items())),
        mixed=len(counts) > 1,
        flagged_cases=sum(x["flagged"] > 0 for x in details),
        groups=details,
        rows=sorted(rows, key=lambda x: (x["case"], x["unit"])),
    )
    report["pin"] = digest(report)
    return report


def export(report, folder: Path, lang="en"):
    if report.get("pin") != digest({k: v for k, v in report.items() if k != "pin"}):
        raise ValueError("Audit changed before export")
    zh = lang == "zh"
    title = "验证对象与时间范围" if zh else "Evaluation units and time ranges"
    description = (
        "按每个模型实际使用的拟合区间核对。同一来源的重复对象只在唯一对象数中去重。"
        if zh
        else "Checks each fit separately. Distinct evaluation units are deduplicated within their namespace."
    )
    names = dict(
        unseen="未见对象",
        later="同一对象后续时段",
        earlier="同一对象更早时段",
        interleaved="时段交错",
        overlap="区间重叠",
        gap="间距不足",
        claim="声明不符",
        describe="描述范围",
    )

    def tr(v):
        return names[v] if zh else v

    body = []
    for r in report["rows"]:
        issues = ", ".join(tr(x) for x in r["issues"])
        body.append(
            [
                cell(r["case"]),
                cell(r["namespace"]),
                cell(r["unit"]),
                cell(tr(r["claim"])),
                cell(tr(r["observed"])),
                num(r["fit_length"]),
                num(r["evaluation_length"]),
                num(r["shared_length"]),
                num(r["nearest_gap"]),
                num(r["required_gap"]),
                cell(issues or "—"),
            ]
        )
    labels = (
        (
            "案例",
            "来源",
            "对象",
            "声明",
            "实测关系",
            "该对象拟合长度",
            "验证长度",
            "重叠长度",
            "最近间距",
            "要求间距",
            "问题",
        )
        if zh
        else (
            "Case",
            "Namespace",
            "Unit",
            "Claim",
            "Observed",
            "Fit length for unit",
            "Evaluation length",
            "Shared length",
            "Nearest gap",
            "Required gap",
            "Issues",
        )
    )
    stats = (
        ("案例", "案例与对象组合", "不同验证对象", "需复核案例")
        if zh
        else ("Cases", "Case-unit pairs", "Distinct evaluation units", "Flagged cases")
    )
    values = [
        (label, str(report[k]))
        for label, k in zip(stats, ("cases", "case_units", "distinct_evaluation_units", "flagged_cases"))
    ]
    foot = (
        "区间左闭右开。长度单位由输入定义。仅核对列出的数据。未列出的别名、预训练、特征或标签来源仍需另查。"
        if zh
        else "Half-open ranges in the input coordinate system. Check omitted aliases, pretraining, features and labels separately."
    )
    if report["mixed"]:
        foot += (
            " 多种验证关系并存，应分开解释。"
            if zh
            else " Different evaluation populations are present. Break down claims by population."
        )
    page = table_page(title, description, values, labels, body, lang=lang, footer=foot)
    folder.mkdir(exist_ok=True, parents=True)
    save_json(folder / "populations.json", report)
    (folder / "populations.html").write_text(page, encoding="utf8")
