"""Find missing observation regimes before a short training run.

Inputs describe time and source identity only. Ticks are half-open integers in
one common unit. The optional proposal never changes the supplied selection.
"""

from __future__ import annotations

import csv
import heapq
import re
from bisect import bisect_right
from collections import Counter, defaultdict
from pathlib import Path

from .fetch import save_json
from .trials import digest

BLOCKS = ("split", "series", "block", "start", "end", "selected")
PERIODS = ("series", "regime", "start", "end")


def _name(v):
    if not isinstance(v, str) or not v or v != v.strip() or len(v) > 256 or not v.isprintable():
        raise ValueError("Invalid nonempty identifier")
    return v


def _tick(text):
    if type(text) is int:
        value = text
    elif isinstance(text, str) and re.fullmatch("-?(?:0|[1-9][0-9]{0,18})", text):
        value = int(text)
    else:
        raise ValueError("Use integer ticks")
    if abs(value) > 2**63 - 1:
        raise ValueError("Tick exceeds 63 bits")
    return value


def _timeline(rows, *, training):
    fields = BLOCKS if training else PERIODS
    seen = set()
    table = defaultdict(list)
    for row in rows:
        if not isinstance(row, dict) or set(row) != set(fields):
            raise ValueError("Expected fields " + ", ".join(fields))
        stream = _name(row["series"])
        a, b = _tick(row["start"]), _tick(row["end"])
        if a >= b:
            raise ValueError("Expected positive duration")
        if training:
            if row["split"] != "train":
                raise ValueError("Only TRAIN blocks are eligible")
            key = _name(row["block"])
            if (stream, key) in seen:
                raise ValueError("Repeated block ID within series")
            seen.add((stream, key))
            choice = row["selected"]
            if type(choice) not in (str, int) or choice not in ("0", "1", 0, 1):
                raise ValueError("Use 0 or 1 for selected")
            table[stream].append((a, b, key, int(choice)))
        else:
            label = _name(row["regime"])
            if (stream, label) in seen:
                raise ValueError("Use a distinct regime ID for each time span")
            seen.add((stream, label))
            table[stream].append((a, b, label))
    if not table:
        raise ValueError("Expected at least one row")
    for values in table.values():
        values.sort()
        if any(x[1] > y[0] for x, y in zip(values, values[1:])):
            raise ValueError("Overlapping intervals in one series")
        if training and len({x[1] - x[0] for x in values}) != 1:
            raise ValueError("Use equal-duration blocks within each series")
    return dict(table)


def allocate(counts: dict[str, int], budget: int) -> dict[str, int]:
    """Cover every eligible regime, minimizing squared error in quota counts."""
    if not counts or type(budget) is not int or not all(type(n) is int and n > 0 for n in counts.values()):
        raise ValueError("Invalid regime sizes or budget")
    for k in counts:
        _name(k)
    total = sum(counts.values())
    if not len(counts) <= budget <= total:
        raise ValueError("Cannot cover all regimes with the requested budget")
    assigned = {k: 1 for k in sorted(counts)}
    queue = []

    def offer(k):
        q = assigned[k]
        if q < counts[k]:
            # Marginal increase in squared error, scaled by total.
            heapq.heappush(queue, ((2 * q + 1) * total - 2 * budget * counts[k], k))

    for k in assigned:
        offer(k)
    for _ in range(budget - len(counts)):
        _, k = heapq.heappop(queue)
        assigned[k] += 1
        offer(k)
    return assigned


def _classify(blocks, periods):
    starts = [x[0] for x in periods]
    groups = {p[2]: [] for p in periods}
    flagged = []
    for a, b, key, take in blocks:
        pos = bisect_right(starts, a) - 1
        if pos >= 0 and b <= periods[pos][1]:
            groups[periods[pos][2]].append((key, take))
            continue
        left = pos >= 0 and a < periods[pos][1]
        right = pos + 1 < len(starts) and starts[pos + 1] < b
        reason = "boundary" if left or right else "unmapped"
        flagged.append(dict(block=key, selected=take, reason=reason))
    return groups, flagged


def _proposal(groups, budget, seed, stream):
    eligible = {k: len(v) for k, v in groups.items() if v}
    if budget < len(eligible):
        return dict(status="too_few_slots")
    if not eligible or budget > sum(eligible.values()):
        return dict(status="insufficient_mapped_blocks")
    quotas = allocate(eligible, budget)
    chosen = set()
    for k, n in quotas.items():
        ids = [v[0] for v in groups[k]]
        ids.sort(key=lambda v: (digest(["eras-v1", seed, stream, k, v]), v))
        chosen.update(ids[:n])
    assert len(chosen) == budget
    return dict(status="proposed", counts=quotas, blocks=sorted(chosen))


def audit(blocks, periods, *, seed: int | None = None):
    """Audit TRAIN support, optionally proposing a different selection by ID."""
    if seed is not None and (type(seed) is not int or not 0 <= seed < 2**63):
        raise ValueError("Use a nonnegative integer seed below 2^63")
    draws = _timeline(blocks, training=True)
    spans = _timeline(periods, training=False)
    if set(draws) != set(spans):
        raise ValueError("Block and period series must match exactly")
    report = {
        "schema": "eras-v1",
        "split": "train",
        "seed": seed,
        "input": digest([draws, spans]),
        "series": {},
    }
    tally = Counter(
        {
            k: 0
            for k in (
                "blocks",
                "selected",
                "omitted",
                "unobserved",
                "boundary",
                "unmapped",
                "selected_flagged",
                "infeasible",
            )
        }
    )
    for stream in sorted(draws):
        raw = draws[stream]
        n = len(raw)
        budget = sum(r[-1] for r in raw)
        observed, issues = _classify(raw, spans[stream])
        sizes = {k: len(v) for k, v in observed.items()}
        selected = {k: sum(x[1] for x in v) for k, v in observed.items()}
        omitted = [k for k in observed if sizes[k] and not selected[k]]
        empty = [k for k in observed if not sizes[k]]
        flags = Counter(v["reason"] for v in issues)
        unsafe = sum(v["selected"] for v in issues)
        tally.update(
            blocks=n,
            selected=budget,
            omitted=len(omitted),
            unobserved=len(empty),
            boundary=flags["boundary"],
            unmapped=flags["unmapped"],
            selected_flagged=unsafe,
        )
        stats = []
        for start, end, key in spans[stream]:
            stats.append(
                dict(
                    regime=key,
                    start=start,
                    end=end,
                    total=sizes[key],
                    selected=selected[key],
                    population_share=sizes[key] / n,
                    draw_share=selected[key] / budget if budget else None,
                )
            )
        item = dict(
            blocks=n,
            selected=budget,
            block_ticks=raw[0][1] - raw[0][0],
            groups=stats,
            omitted=omitted,
            unobserved=empty,
            flagged=issues,
            selected_flagged=unsafe,
        )
        if seed is not None:
            proposal = _proposal(observed, budget, seed, stream)
            tally["infeasible"] += int(proposal["status"] != "proposed")
            item["proposal"] = proposal
        report["series"][stream] = item
    report["summary"] = dict(tally)
    report["decision"] = (
        "inspect"
        if any(tally[v] for v in ("omitted", "unobserved", "boundary", "unmapped", "infeasible"))
        else "covered"
    )
    return {**report, "pin": digest(report)}


def _csv(path, expected):
    with Path(path).open("r", encoding="utf-8-sig", newline="") as f:
        try:
            rows = csv.DictReader(f, strict=True)
            if tuple(rows.fieldnames or ()) != expected:
                raise ValueError("Expected CSV header " + ",".join(expected))
            yield from rows
        except csv.Error as error:
            raise ValueError("Malformed CSV input") from error


def audit_files(blocks: Path, periods: Path, *, seed: int | None = None):
    return audit(_csv(blocks, BLOCKS), _csv(periods, PERIODS), seed=seed)


def verify(report, blocks, periods, *, pin: str):
    """Recompute from source rows. The trusted pin must be stored independently."""
    if not isinstance(report, dict) or type(pin) is not str or report.get("pin") != pin:
        raise ValueError("Unexpected report pin")
    expected = audit(blocks, periods, seed=report.get("seed"))
    if expected["pin"] != pin or digest(expected) != digest(report):
        raise ValueError("The input or report has changed")
    return expected


def export(report, target: Path, lang="en"):
    from .views import cell, num, table_page

    if target.exists() and any(target.iterdir()):
        raise ValueError("Use a fresh era directory")
    zh = lang == "zh"
    words = {
        "proposed": ("已建议", "Proposed"),
        "too_few_slots": ("名额不足", "Too few slots"),
        "insufficient_mapped_blocks": ("可用块不足", "Insufficient mapped blocks"),
        "audit": ("仅检查", "Audit only"),
        "boundary": ("跨边界", "Boundary"),
        "unmapped": ("未标注", "Unmapped"),
        "observed": ("已覆盖", "Covered"),
        "missing": ("抽样漏掉", "Omitted"),
        "empty": ("无观测", "Unobserved"),
    }

    def label(k):
        return words[k][0 if zh else 1]

    rows = []
    for stream, record in report["series"].items():
        proposal = record.get("proposal", {})
        state = label(proposal.get("status", "audit"))
        for group in record["groups"]:
            k = group["regime"]
            result = "observed" if group["selected"] else ("missing" if group["total"] else "empty")
            rows.append(
                [
                    cell(stream),
                    cell(k),
                    cell(label(result)),
                    num(group["total"]),
                    num(group["selected"]),
                    num(100 * group["population_share"], 2),
                    num(None if group["draw_share"] is None else 100 * group["draw_share"], 2),
                    num(proposal.get("counts", {}).get(k)),
                    cell(state),
                ]
            )
        for issue in ("boundary", "unmapped"):
            flags = [v for v in record["flagged"] if v["reason"] == issue]
            if flags:
                taken = sum(f["selected"] for f in flags)
                rows.append(
                    [
                        cell(stream),
                        cell("—"),
                        cell(label(issue)),
                        num(len(flags)),
                        num(taken),
                        num(100 * len(flags) / record["blocks"], 2),
                        num(100 * taken / record["selected"] if record["selected"] else None, 2),
                        num(None),
                        cell(state),
                    ]
                )
    t = report["summary"]
    stats = [
        ("总块数" if zh else "Blocks", t["blocks"]),
        ("已抽取" if zh else "Selected", t["selected"]),
        ("漏掉时期" if zh else "Omitted", t["omitted"]),
        ("边界与未标注" if zh else "Flagged", t["boundary"] + t["unmapped"]),
    ]
    title = "训练样本覆盖了哪些时期？" if zh else "Which regimes does the training draw cover?"
    subtitle = (
        "按序列逐一比较等长训练块。占比包含跨界和无记录的块。建议名单单独列出，原样本保持不变。"
        if zh
        else "Compare equal-duration TRAIN blocks within each series. Shares include flagged blocks. A proposed draw leaves the input untouched."
    )
    header = (
        ["序列", "时期", "状态", "总体块数", "抽样块数", "总体占比 %", "样本占比 %", "建议名额", "建议状态"]
        if zh
        else ["Series", "Regime", "Status", "Pool", "Draw", "Pool %", "Draw %", "Quota", "Proposal"]
    )
    footer = (
        "即使时期齐全，仍要检查事件数、数据质量和时间泄漏。前瞻实验只能用当时已知的元数据。"
        if zh
        else "Check event counts, quality and temporal leakage separately. Use only metadata available at the time of a prospective study."
    )
    html = table_page(title, subtitle, stats, header, rows, lang=lang, footer=footer)
    save_json(target / "eras.json", report)
    (target / "eras.html").write_text(html, encoding="utf-8")
