"""Check bracketing serial and concurrent replays from recorded TRAIN measurements."""

from __future__ import annotations

from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path
import re
from statistics import mean

from ._measure import _conflicts, _fields, _integer, _key, _list, _span, _string, read as read
from .fetch import save_json
from .trials import digest


def seal(design):
    """Pin the replay grid, workload and scope of initial-state evidence."""
    _fields(
        design, "protocol device environment split data seed warmup steps initial_scope trace_scope cells"
    )
    if design["split"] != "train":
        raise ValueError("Replays must be TRAIN-only")
    for name in ("protocol", "device", "environment", "data", "initial_scope", "trace_scope"):
        _string(design[name])
    _integer(design["seed"], 0)
    _integer(design["warmup"], 0)
    _integer(design["steps"])
    grid = set()
    for spec in _list(design["cells"]):
        _fields(spec, "model window width")
        key = _key(spec)
        if key in grid or _integer(spec["width"], 2) > 64:
            raise ValueError("Duplicate replay cell or too many workers")
        grid.add(key)
    if sum(x["width"] + 2 for x in design["cells"]) > 100000:
        raise ValueError("Replay grid is too large")
    body = dict(schema="isolation/v1", design=deepcopy(design))
    return {**body, "pin": digest(body)}


def _sessions(design, record):
    """Validate inputs before calculating any agreement or timing statistic."""
    grid = {_key(s): s["width"] for s in design["cells"]}
    groups = defaultdict(dict)
    names = Counter()
    intervals = []
    for event in _list(record["interference"], True):
        _fields(event, "device start_ns end_ns")
        start, end = _span(event)
        if _string(event["device"]) == design["device"]:
            intervals.append((start, end, None))
    for obs in _list(record["sessions"], True):
        _fields(
            obs,
            "model window phase rank device process seed warmup steps data_sha initial_sha trace_sha final_sha start_ns end_ns",
        )
        key = _key(obs)
        if key not in grid:
            raise ValueError("Unplanned replay")
        phase, rank = _string(obs["phase"]), _integer(obs["rank"], 0)
        if (
            phase not in ("before", "shared", "after")
            or rank >= (grid[key] if phase == "shared" else 1)
            or (phase, rank) in groups[key]
        ):
            raise ValueError("Duplicate or invalid replay slot")
        if obs["device"] != design["device"] or any(
            _integer(obs[f], int(f == "steps")) != design[f] for f in ("seed", "warmup", "steps")
        ):
            raise ValueError("Replay conditions changed")
        for k in ("data_sha", "initial_sha", "trace_sha", "final_sha"):
            if not re.fullmatch("[a-f0-9]{64}", _string(obs[k])):
                raise ValueError("Expected lower-case SHA-256 for " + k)
        _span(obs)
        names[_string(obs["process"])] += 1
        groups[key][phase, rank] = obs
    for key, group in groups.items():
        # Reserve the entire bracket. Even a known job during the gap can affect device state.
        intervals.append(
            (min(x["start_ns"] for x in group.values()), max(x["end_ns"] for x in group.values()), key)
        )
    return groups, {k for k, n in names.items() if n > 1}, _conflicts(intervals)


def _compare(spec, slots, reused, conflicts):
    w = spec["width"]
    flags = []
    if len(slots) != w + 2:
        flags.append("incomplete")
    if any(o["process"] in reused for o in slots.values()):
        flags.append("reused_process")
    if _key(spec) in conflicts:
        flags.append("interference")
    for name in ("data", "initial"):
        if len({x[name + "_sha"] for x in slots.values()}) > 1:
            flags.append(name + "_drift")
    result = dict(
        spec,
        sessions=len(slots),
        flags=flags,
        overlap_ns=None,
        shared_span_ns=None,
        ratio=None,
        serial_ns=None,
        exact=None,
    )
    if len(slots) != w + 2:
        return result
    left, right = slots["before", 0], slots["after", 0]
    shared = [slots["shared", i] for i in range(w)]
    starts = [x["start_ns"] for x in shared]
    ends = [x["end_ns"] for x in shared]
    if left["end_ns"] > min(starts) or max(ends) > right["start_ns"]:
        flags.append("bad_bracket")
    overlap = min(ends) - max(starts)
    if overlap <= 0:
        flags.append("no_common_overlap")
    first, last = (t["end_ns"] - t["start_ns"] for t in (left, right))
    result.update(
        serial_ns=[first, last], overlap_ns=max(overlap, 0), shared_span_ns=max(ends) - min(starts)
    )
    # Evidence of equality is limited to the stated trace and final-state fields.
    exact = {}
    for what in ("trace", "final"):
        name = what + "_sha"
        if left[name] != right[name]:
            flags.append("serial_" + what + "_drift")
        if any(x[name] != left[name] for x in shared):
            flags.append("shared_" + what + "_differs_from_first")
        exact[what] = dict(
            serial=left[name] == right[name],
            matches_first=sum(x[name] == left[name] for x in shared),
            matches_last=sum(x[name] == right[name] for x in shared),
            within_shared=len({x[name] for x in shared}) == 1,
        )
    result["exact"] = exact
    if not flags:
        result["ratio"] = w * mean([first, last]) / result["shared_span_ns"]
    return result


def audit(plan, record, *, pin):
    """Never aggregate unlike cells. Keep affected replays and withhold their speedups."""
    _fields(plan, "schema design pin")
    if seal(plan["design"]) != plan or pin != plan["pin"]:
        raise ValueError("Changed isolation plan or pin")
    _fields(record, "plan sessions interference")
    if record["plan"] != pin:
        raise ValueError("Record does not match pin")
    design = plan["design"]
    groups, reused, conflicts = _sessions(design, record)
    rows = [_compare(spec, groups[_key(spec)], reused, conflicts) for spec in design["cells"]]
    summary = dict(
        planned=len(rows),
        complete=sum(not x["flags"] for x in rows),
        sessions=len(record["sessions"]),
        reused_processes=len(reused),
    )
    obj = dict(
        schema="isolation-audit/v1",
        plan=pin,
        observations=digest(record),
        design=deepcopy(design),
        cells=deepcopy(rows),
        summary=summary,
    )
    return {**obj, "pin": digest(obj)}


def export(plan, target: Path, *, report=None, lang="en"):
    """Output an offline, sortable list of valid and withheld cells."""
    from .views import table_page, cell, num

    if target.exists() and any(target.iterdir()):
        raise ValueError("Use a fresh isolation directory")
    if not isinstance(plan, dict) or seal(plan.get("design")) != plan:
        raise ValueError("Changed isolation plan")
    design = plan["design"]
    if report is not None and (
        not isinstance(report, dict)
        or report.get("schema") != "isolation-audit/v1"
        or report.get("plan") != plan["pin"]
        or report.get("design") != design
        or report.get("pin") != digest({k: v for k, v in report.items() if k != "pin"})
    ):
        raise ValueError("Changed report or different plan")
    zh = lang == "zh"
    stats = [
        (
            "对照完整" if zh else "Eligible",
            f"{report['summary']['complete'] if report else 0}/{len(design['cells'])}",
        ),
        ("种子" if zh else "Seed", design["seed"]),
        ("预热步数" if zh else "Warmup", design["warmup"]),
        ("计时步数" if zh else "Measured steps", design["steps"]),
    ]
    headers = (
        ["模型", "窗口", "并发", "记录数", "共同重叠 ms", "并发总时长 ms", "吞吐倍数", "核查"]
        if zh
        else [
            "Model",
            "Window",
            "Width",
            "Observed",
            "Overlap ms",
            "Shared span ms",
            "Throughput ×",
            "Flags",
        ]
    )
    rows = []

    def ms(value):
        return num(None if value is None else value / 1e6, 3)

    for entry in report["cells"] if report else design["cells"]:
        rows.append(
            [
                cell(entry["model"]),
                num(entry["window"]),
                num(entry["width"]),
                cell(f"{entry.get('sessions', 0)}/{entry['width'] + 2}"),
                ms(entry.get("overlap_ns")),
                ms(entry.get("shared_span_ns")),
                num(entry.get("ratio"), 3),
                cell(", ".join(entry.get("flags", []))),
            ]
        )
    title = "复现与进程隔离" if zh else "Replay and process isolation"
    subtitle = " · ".join(
        [
            design["environment"],
            design["data"],
            design["initial_scope"],
            design["trace_scope"],
            plan["pin"][:12],
        ]
    )
    note = (
        "串行、并发、再串行。只有记录完整、进程各异、并发区间共同重叠且所报指纹完全相同时才给出吞吐倍数。探针可能只覆盖部分初始状态。计时限于声明的训练步。"
        if zh
        else "Serial, shared, then serial. A ratio requires distinct processes, a common overlap, a clean bracket and matching declared fingerprints. Initial probes may be partial. Timing covers only measured TRAIN steps."
    )
    html = table_page(title, subtitle, stats, headers, rows, lang=lang, footer=note)
    save_json(target / "plan.json", plan)
    if report:
        save_json(target / "isolation.json", report)
    (target / "isolation.html").write_text(html, encoding="utf8")
