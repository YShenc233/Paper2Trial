"""Can intact, jointly observed blocks meet each time quota before fitting?

Only availability intervals are accepted. Counts for hypothetical offsets
are diagnostic. We do not report an alternative offset or choose a window.
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from .fetch import save_json
from .populations import _fields, _integer, _name
from .trials import digest
from .views import cell, num, table_page


def _intersect(x, y):
    out = []
    i = j = 0
    while i < len(x) and j < len(y):
        a, b = x[i]
        c, d = y[j]
        if min(b, d) > max(a, c):
            out.append((max(a, c), min(b, d)))
        i += int(b <= d)
        j += int(d <= b)
    return out


def _intervals(rows):
    if type(rows) is not list:
        raise ValueError("Use a list of complete intervals per channel")
    merged = []
    for item in rows:
        if type(item) is not list or len(item) != 2:
            raise ValueError("Expected [start, stop]")
        a, b = map(_integer, item)
        if b <= a or (merged and merged[-1][1] > a):
            raise ValueError("Use ordered disjoint nonempty half-open intervals")
        if merged and a == merged[-1][1]:
            merged[-1] = (merged[-1][0], b)
        else:
            merged.append((a, b))
    return merged


def _count(runs, width, phase, minimum):
    """Each legal start contributes one vote to its residue class modulo width."""
    diff = defaultdict(int, {0: 0, width: 0})
    intact = longest = options = flexible = base = 0
    for a, b in runs:
        n = b - a
        intact += n
        longest = max(longest, n)
        flexible += n // width
        choices = max(0, n - width + 1)
        options += choices
        full, r = divmod(choices, width)
        base += full
        if r:
            i = a % width
            diff[i] += 1
            if i + r > width:
                diff[0] += 1
                diff[width] -= 1
            diff[(i + r - 1) % width + 1] -= 1
    segments = []
    at = peak = area = 0
    current = base
    left = 0
    for right, delta in sorted(diff.items()):
        if left < right:
            area += current * (right - left)
            peak = max(peak, current)
            if left <= phase < right:
                at = current
            if current >= minimum:
                if segments and segments[-1][1] == left:
                    segments[-1] = (segments[-1][0], right)
                else:
                    segments.append((left, right))
        current += delta
        left = right
    if area != options or current != base or at > peak or peak > flexible:
        raise RuntimeError("Inconsistent residue counts")
    return (
        dict(
            complete=intact,
            runs=len(runs),
            longest=longest,
            sliding=options,
            disjoint=flexible,
            best_shared_grid=peak,
            fixed=at,
            minimum=minimum,
            meets=at >= minimum,
            feasible_offsets=sum(b - a for a, b in segments),
        ),
        segments,
    )


def _bands(values):
    if type(values) is not list or not 1 <= len(values) <= 32:
        raise ValueError("Supply 1 to 32 ordered periods")
    seen = set()
    end = 0
    for period in values:
        _fields(period, "period start stop minimum")
        label = _name(period["period"])
        a, b, k = (_integer(period[f]) for f in ("start", "stop", "minimum"))
        if a < end or a >= b or not k or label in seen:
            raise ValueError("Use distinct periods, no overlap, and positive quotas")
        seen.add(label)
        end = b
        yield label, a, b, k


def _case(case, width, phase):
    _fields(case, "case periods channels")
    label = _name(case["case"])
    periods = list(_bands(case["periods"]))
    channels = case["channels"]
    if type(channels) is not list or not 1 <= len(channels) <= 32:
        raise ValueError("Supply 1 to 32 required channels")
    ids = set()
    joint = None
    for v in channels:
        _fields(v, "channel available")
        key = _name(v["channel"])
        if key in ids:
            raise ValueError("Duplicate channel")
        ids.add(key)
        values = _intervals(v["available"])
        joint = values if joint is None else _intersect(joint, values)
    rows = []
    possible = [(0, width)]
    for name, start, stop, minimum in periods:
        details, suitable = _count(_intersect(joint, [(start, stop)]), width, phase, minimum)
        possible = _intersect(possible, suitable)
        rows.append(dict(period=name, bins=stop - start, **details))
    count = sum(b - a for a, b in possible)
    if all(r["meets"] for r in rows):
        verdict = "fixed"
    elif any(r["disjoint"] < r["minimum"] for r in rows):
        verdict = "insufficient_disjoint"
    elif not count:
        verdict = "no_common_offset"
    else:
        verdict = "fixed_shortfall"
    return (
        dict(case=label, channels=len(ids), periods=rows, feasible_offsets=count, verdict=verdict),
        possible,
    )


def assess(spec):
    _fields(spec, "study split width phase cases")
    study = _name(spec["study"])
    split = spec["split"]
    if split not in ("TRAIN", "DEVELOPMENT"):
        raise ValueError("TRAIN or DEVELOPMENT coverage only")
    width, phase = map(_integer, (spec["width"], spec["phase"]))
    if phase >= width:
        raise ValueError("Use positive width and an offset in [0, width)")
    cases = spec["cases"]
    if type(cases) is not list or not 1 <= len(cases) <= 10000:
        raise ValueError("Supply 1 to 10000 cases")
    names = set()
    rows = []
    # Balanced reduction avoids repeatedly matching one large set against many small sets.
    sets = []
    for case in cases:
        row, possible = _case(case, width, phase)
        if row["case"] in names:
            raise ValueError("Duplicate case")
        names.add(row["case"])
        rows.append(row)
        sets.append(possible)
    while len(sets) > 1:
        sets = [_intersect(x, y) for x, y in zip(sets[::2], sets[1::2])] + (
            sets[-1:] if len(sets) % 2 else []
        )
    summary = dict(cases=len(rows), common_offsets=sum(b - a for a, b in sets[0]))
    for verdict in ("fixed", "insufficient_disjoint", "no_common_offset", "fixed_shortfall"):
        summary[verdict] = sum(c["verdict"] == verdict for c in rows)
    result = dict(
        schema="continuity-1",
        study=study,
        split=split,
        width=width,
        phase=phase,
        input_digest=digest(spec),
        summary=summary,
        cases=rows,
    )
    return dict(**result, pin=digest(result))


def verify(report, spec, *, pin):
    exact = assess(spec)
    if exact["pin"] != pin or digest(report) != digest(exact):
        raise ValueError("Intervals, counts or expected pin changed")
    return exact


def export(report, folder: Path, lang="en", *, spec, pin):
    report = verify(report, spec, pin=pin)
    zh = lang == "zh"
    s = report["summary"]
    width = report["width"]
    labels = (
        [
            "组合",
            "时段",
            "可用格 / 全部",
            "最长连续",
            "滑动起点",
            "可独立放置",
            "共用网格峰值",
            "指定网格",
            "最低要求",
            "组合判断",
        ]
        if zh
        else [
            "Case",
            "Period",
            "Complete / total",
            "Longest",
            "Sliding starts",
            "Free disjoint",
            "Peak on one grid",
            "Fixed grid",
            "Quota",
            "Case verdict",
        ]
    )
    verdicts = dict(
        fixed="指定网格满足",
        insufficient_disjoint="任意放置仍不足",
        no_common_offset="无统一偏移",
        fixed_shortfall="指定网格不足",
    )
    body = []
    for c in report["cases"]:
        for v in c["periods"]:
            body.append(
                [
                    cell(c["case"]),
                    cell(v["period"]),
                    cell(f"{v['complete']} / {v['bins']}"),
                    *[
                        num(v[k])
                        for k in (
                            "longest",
                            "sliding",
                            "disjoint",
                            "best_shared_grid",
                            "fixed",
                            "minimum",
                        )
                    ],
                    cell(verdicts[c["verdict"]] if zh else c["verdict"].replace("_", " ")),
                ]
            )
    names = (
        ["组合数", "指定网格满足", "任意放置仍不足", "全体可行偏移数"]
        if zh
        else ["Cases", "Pass fixed grid", "Too few even if freely placed", "Offsets meeting all quotas"]
    )
    stats = [s["cases"], s["fixed"], s["insufficient_disjoint"], f"{s['common_offsets']} / {width}"]
    note = (
        f"每窗 {width} 格 · 起点余数 {report['phase']} · 所有必需通道同时完整"
        if zh
        else f"{width} ticks per block · Start residue {report['phase']} · Complete on all required channels"
    )
    footer = (
        "滑动起点可重叠。峰值逐时段计算，未必共享偏移。固定网格以外的数字仅用于解释。未检查标签或模型表现。"
        if zh
        else "Sliding starts can overlap. Period peaks may require incompatible grids. Offsets are diagnostic only. No labels or model performance checked."
    )
    page = table_page(
        report["study"],
        report["split"] + " · " + note,
        list(zip(names, stats)),
        labels,
        body,
        lang=lang,
        footer=footer + " " + report["pin"],
    )
    folder.mkdir(parents=True, exist_ok=True)
    if any(folder.iterdir()):
        raise ValueError("Use an empty folder to preserve old evidence")
    save_json(folder / "continuity.json", report)
    (folder / "continuity.html").write_text(page, encoding="utf8")
