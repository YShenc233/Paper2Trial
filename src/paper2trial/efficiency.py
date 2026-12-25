"""Audit recorded microbenchmarks. No device control, training or score selection."""

from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
import json
import math
from pathlib import Path
from statistics import median

from .fetch import save_json
from .trials import digest


def _unique(items):
    out = {}
    for name, value in items:
        if name in out:
            raise ValueError("Repeated JSON field " + name)
        out[name] = value
    return out


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)


def _fields(obj, keys):
    if not isinstance(obj, dict) or set(obj) != set(keys.split()):
        raise ValueError("Expected exactly " + keys)


def _string(value):
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError("Expected a nonempty label without outer whitespace")
    return value


def _integer(value, low=1):
    if type(value) is not int or value < low or value > 2**63 - 1:
        raise ValueError("Expected an integer in range")
    return value


def _list(obj, empty=False):
    if not isinstance(obj, list) or (not empty and not obj):
        raise ValueError("Expected a list")
    return obj


def _key(row):
    return _string(row["model"]), _integer(row["window"])


def seal(design):
    """Bind measurement conditions and the expected denominator before reading durations."""
    _fields(design, "protocol device environment data split scope clock precision rounds cells")
    for key in ("protocol", "device", "environment", "data", "clock", "precision"):
        _string(design[key])
    if design["split"] != "train" or design["scope"] not in ("single_gpu", "shared_cpu"):
        raise ValueError("Use TRAIN measurements and one hardware scope")
    if _integer(design["rounds"]) > 1000:
        raise ValueError("Too many rounds")
    seen = set()
    for cell in _list(design["cells"]):
        _fields(cell, "model window output operations")
        key = _key(cell)
        if key in seen:
            raise ValueError("Duplicate benchmark cell")
        seen.add(key)
        _string(cell["output"])
        ops = set()
        for op in _list(cell["operations"]):
            _fields(op, "name batch warmup calls")
            if _string(op["name"]) in ops:
                raise ValueError("Duplicate operation")
            ops.add(op["name"])
            for field in ("batch", "calls"):
                _integer(op[field])
            _integer(op["warmup"], 0)
    if len(seen) * design["rounds"] > 100000:
        raise ValueError("Too many measurements")
    body = {"schema": 1, "design": deepcopy(design)}
    return {**body, "pin": digest(body)}


def _span(row):
    a, b = (_integer(row[k], 0) for k in ("start_ns", "end_ns"))
    if b <= a:
        raise ValueError("A recorded session must have positive duration")
    return a, b


def _conflicts(intervals):
    """Flag every overlapping session, including intervals inside an earlier long one."""
    frontier = -1
    previous = None
    bad = set()
    for start, end, key in sorted(intervals, key=lambda item: item[0]):
        if start < frontier:
            bad.update([previous, key])
        if end > frontier:
            frontier = end
            previous = key
    return bad


def _describe(series, op):
    if len(_list(series)) != op["calls"]:
        raise ValueError("Unexpected sample count")
    if any(type(v) not in (int, float) or not 1e-9 <= v <= 1e12 or not math.isfinite(v) for v in series):
        raise ValueError("Positive finite milliseconds required")
    n = len(series)
    return dict(
        median_ms=median(series),
        p95_ms=sorted(series)[math.ceil(0.95 * n) - 1] if n >= 20 else None,
        items_per_s=1000 * op["batch"] * n / math.fsum(series),
    )


def audit(plan, record, *, pin):
    """Screen sessions for contamination, keeping rejected and missing slots visible."""
    _fields(plan, "schema design pin")
    if type(plan["schema"]) is not int or seal(plan["design"]) != plan or plan["pin"] != pin:
        raise ValueError("Check the sealed plan against the independent pin")
    _fields(record, "plan sessions interference")
    if record["plan"] != pin:
        raise ValueError("Measurements belong to another plan")
    design = plan["design"]
    gpu = design["scope"] == "single_gpu"
    grid = {_key(item): item for item in design["cells"]}
    rounds = range(1, design["rounds"] + 1)
    intervals = []
    for event in _list(record["interference"], True):
        _fields(event, "device start_ns end_ns")
        a, b = _span(event)
        if _string(event["device"]) == design["device"]:
            intervals.append((a, b, None))
    sessions = {}
    for row in _list(record["sessions"], True):
        _fields(row, "model window round device start_ns end_ns timings_ms" + (" processes" if gpu else ""))
        k = _key(row)
        number = _integer(row["round"])
        tag = (k, number)
        if k not in grid or number not in rounds or tag in sessions:
            raise ValueError("Unexpected or repeated round")
        if _string(row["device"]) != design["device"]:
            raise ValueError("Device changed")
        a, b = _span(row)
        intervals.append((a, b, tag))
        flags = []
        if gpu:
            counts = _list(row["processes"])
            if len(counts) < 2:
                raise ValueError("At least start and end process counts are required")
            if any(v != 1 for v in [_integer(i, 0) for i in counts]):
                flags.append("process_count")
        ops = grid[k]["operations"]
        values = row["timings_ms"]
        if not isinstance(values, dict) or set(values) != {op["name"] for op in ops}:
            raise ValueError("Operation set differs from plan")
        scores = {op["name"]: _describe(values[op["name"]], op) for op in ops}
        if math.fsum(v for seq in values.values() for v in seq) * 1e6 > b - a + 1000:
            raise ValueError("Serial calls exceed session duration")
        sessions[tag] = dict(round=number, scores=scores, flags=flags)
    conflicts = _conflicts(intervals)
    results = []
    flags = defaultdict(int)
    complete = 0
    for k, cell in grid.items():
        reports = []
        for number in rounds:
            tag = (k, number)
            entry = sessions.get(tag, dict(round=number, flags=["missing"]))
            if tag in conflicts:
                entry["flags"].append("overlap")
            if entry["flags"]:
                entry.pop("scores", None)
                for flag in entry["flags"]:
                    flags[flag] += 1
            reports.append(entry)
        valid = [r for r in reports if not r["flags"]]
        ok = len(valid) == len(rounds)
        complete += int(ok)
        stats = []
        for op in cell["operations"]:
            summary = None
            if ok:
                rows = [r["scores"][op["name"]] for r in valid]
                meds = [r["median_ms"] for r in rows]
                summary = dict(
                    median_ms=median(meds),
                    min_ms=min(meds),
                    max_ms=max(meds),
                    median_p95_ms=median(r["p95_ms"] for r in rows) if op["calls"] >= 20 else None,
                    median_items_per_s=median(r["items_per_s"] for r in rows),
                )
            stats.append(dict(**op, summary=summary))
        results.append(
            dict(
                model=k[0],
                window=k[1],
                output=cell["output"],
                valid=len(valid),
                rounds=reports,
                operations=stats,
            )
        )
    report = dict(
        schema=1,
        plan=pin,
        observations=digest(record),
        design=deepcopy(design),
        cells=results,
        summary=dict(
            complete=complete,
            planned=len(grid),
            expected=len(grid) * len(rounds),
            received=len(sessions),
            flags=dict(flags),
        ),
    )
    return {**report, "pin": digest(report)}


def export(plan, target: Path, *, report=None, lang="en"):
    from .views import table_page, cell, num

    if target.exists() and any(target.iterdir()):
        raise ValueError("Use a fresh efficiency directory")
    if not isinstance(plan, dict) or seal(plan.get("design")) != plan:
        raise ValueError("Changed plan")
    if report is not None:
        if (
            report.get("plan") != plan["pin"]
            or report.get("design") != plan["design"]
            or report.get("pin") != digest({k: v for k, v in report.items() if k != "pin"})
        ):
            raise ValueError("Changed report or different plan")
    design = plan["design"]
    zh = lang == "zh"
    headers = (
        [
            "模型",
            "窗口",
            "输出",
            "计时单元",
            "批量",
            "预热",
            "次数",
            "合格轮次",
            "中位 ms",
            "P95 ms",
            "样本/秒",
            "待查",
        ]
        if zh
        else [
            "Model",
            "Window",
            "Output",
            "Operation",
            "Batch",
            "Warm-up",
            "Calls",
            "Valid rounds",
            "Median ms",
            "P95 ms",
            "Items/s",
            "Review",
        ]
    )
    rows = []

    def show(value):
        if value is None:
            return cell("—")
        return num(value, 4)

    for row in report["cells"] if report else design["cells"]:
        flags = sorted({f for r in row.get("rounds", []) for f in r["flags"]})
        if zh:
            flags = [
                {"overlap": "时间重叠", "missing": "未测", "process_count": "进程数异常"}[s] for s in flags
            ]
        base = [cell(row["model"]), num(row["window"]), cell(row["output"])]
        for op in row["operations"]:
            s = op.get("summary") or {}
            fraction = f"{row.get('valid', 0)}/{design['rounds']}"
            rows.append(
                base
                + [
                    cell(op["name"]),
                    num(op["batch"]),
                    num(op["warmup"]),
                    num(op["calls"]),
                    cell(fraction),
                    show(s.get("median_ms")),
                    show(s.get("median_p95_ms")),
                    show(s.get("median_items_per_s")),
                    cell(", ".join(flags)),
                ]
            )
    stats = [
        ("测量范围" if zh else "Scope", design["scope"]),
        ("精度" if zh else "Precision", design["precision"]),
        ("每组轮数" if zh else "Rounds", design["rounds"]),
        (
            "完整组数" if zh else "Complete",
            f"{report['summary']['complete'] if report else 0}/{len(design['cells'])}",
        ),
    ]
    title = (
        ("效率测量" if zh else "Efficiency audit") if report else ("效率方案" if zh else "Efficiency plan")
    )
    subtitle = " · ".join([design["environment"], design["data"], design["clock"], plan["pin"][:12]])
    note = (
        "只比较同条件、同输出和同批量。按轮取中位数，单轮少于 20 次不报 P95。观测到进程数异常、同设备时段重叠或缺少轮次时不汇总。端点采样可能漏掉短时争用。CPU 为共享主机。"
        if zh
        else "Compare like conditions, outputs and batches. Medians across rounds. No P95 below 20 calls. Missing, overlapping or contested rounds withhold the whole cell. Process probes can miss brief contention. CPU runs share the host."
    )
    html = table_page(title, subtitle, stats, headers, rows, lang=lang, footer=note)
    save_json(target / "plan.json", plan)
    if report:
        save_json(target / "efficiency.json", report)
    (target / "efficiency.html").write_text(html, encoding="utf8")
