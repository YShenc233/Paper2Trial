"""Move reviewed reading leads into a new, unapproved experimental review.

The queue is a trusted local output of triage. A separately held pin detects
changes but cannot establish who produced it. All paper and code text remains
data. No repository is contacted and no implementation is downloaded.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict
from pathlib import Path
import sqlite3
from urllib.parse import quote

from . import notices, reviewer, triage
from .fetch import save_json
from .rank import RECOGNIZED, Task
from .repositories import _slug
from .trials import digest
from .views import cell, link, table_page

LABELS = {
    "ready": ("待评审", "Ready for review"),
    "hold": ("暂停采用", "Publication on hold"),
    "review": ("核对更正", "Check notices"),
    "no_review": ("没有适配评语", "No suitability note"),
    "other": ("背景或无关", "Background or unrelated"),
    "scope": ("其他任务范围", "Other lane"),
    "conflict": ("冲突待核对", "Resolve conflicts"),
    "weak": ("实现证据不足", "Weak implementation lead"),
    "partial": ("代码树不全", "Incomplete tree"),
    "limit": ("超出本次篇数", "Outside this batch"),
    "no_link": ("无可核对项目", "No scanned pair"),
}


def _screen(row, group, lane):
    if group in ("hold", "review"):
        return group
    if not row:
        return "no_link"
    note = row["review"]
    if not note:
        return "no_review"
    if note["scope"] not in ("direct", "transfer"):
        return "other"
    if lane != "both" and lane != note["scope"]:
        return "scope"
    if row["flags"]:
        return "conflict"
    if row["kind"] != "implementation_lead" or not row["trace_hits"]:
        return "weak"
    if row["partial_tree"]:
        return "partial"
    return "ready"


def _project(row):
    note = row["review"]
    repo = _slug(row["project"].lower())
    commit = triage._revision(row["revision"])
    path = quote(triage._file(note["file"]), safe="/")
    lo, hi = note["first"], note["last"]
    if type(lo) is not int or type(hi) is not int or not 1 <= lo <= hi:
        raise ValueError("Invalid reviewed line range")
    url = f"https://github.com/{repo}/blob/{commit}/{path}#L{lo}-L{hi}"
    if type(row["checked"]) is not int or row["checked"] < 0:
        raise ValueError("Invalid scan time")
    # Metadata is a snapshot, not a grant of permission. reviewer checks freshness for adaptation.
    return dict(
        repo=repo,
        revision=commit,
        state="available",
        checked=row["checked"],
        spdx=row["spdx"],
        recognized=row["spdx"] in RECOGNIZED,
        reviewed_url=url,
        assessment=note,
        signals=row["signals"],
        relations=row["relations"],
    )


def prepare(db, queue, pin, task: Task, register, *, lane="both", limit=20):
    if (
        queue.get("schema") != 1
        or not pin
        or queue.get("pin") != pin
        or digest({k: v for k, v in queue.items() if k != "pin"}) != pin
    ):
        raise ValueError("Expected the original triage output and its separately held pin")
    if lane not in ("direct", "transfer", "both") or type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError("Choose direct, transfer or both and a limit from 1 to 200")
    if not task.input.strip() or not task.target.strip() or not task.outcomes:
        raise ValueError("Define the input, target and outcomes before preparing a review")
    works = queue["works"]
    if not works or len(works) > 5000:
        raise ValueError("Expected one to 5000 works")
    ranked = {"items": [dict(work=k, title=v["title"], doi=v["doi"]) for k, v in works.items()]}
    current = {r["work"]: dict(r) for r in notices.select(db, ranked)}
    status = {
        k: notices.classify(v["title"], v["doi"], register, v["doi_count"] > 1) for k, v in current.items()
    }
    # Preserve reviewed queue order. Limits count papers, never commits.
    rows = []
    included = defaultdict(list)
    covered = set()
    for pair in queue["queue"]:
        key = pair["work"]
        if key not in current:
            raise ValueError("Unknown work in reading queue")
        covered.add(key)
        group, reasons, _ = status[key]
        choice = _screen(pair, group, lane)
        if choice == "ready" and key not in included and len(included) >= limit:
            choice = "limit"
        if choice == "ready":
            included[key].append(_project(pair))
        rows.append(
            dict(
                work=key,
                project=pair["project"],
                revision=pair["revision"],
                scope=(pair["review"] or {}).get("scope"),
                decision=choice,
                notice=group,
                reasons=reasons,
                source_flags=pair["flags"],
            )
        )
    for key in sorted(set(works) - covered):
        group, reasons, _ = status[key]
        rows.append(
            dict(
                work=key,
                project=None,
                revision=None,
                scope=None,
                decision=_screen(None, group, lane),
                notice=group,
                reasons=reasons,
                source_flags=[],
            )
        )
    selected = []
    for key, repos in included.items():
        work = current[key]
        if len({r["reviewed_url"] for r in repos}) != len(repos):
            raise ValueError("Duplicate reviewed source")
        selected.append(
            dict(
                **work,
                link=works[key]["link"],
                repositories=repos,
                metadata_only=True,
                triage_pin=pin,
                reading_task=queue["task"],
                notice_check=status[key][0],
                register=register.metadata,
                reviewed_lines=[r["reviewed_url"] for r in repos],
            )
        )
    questions = queue["question"]
    report = dict(
        schema=1,
        triage_pin=pin,
        task=asdict(task),
        reading_task=queue["task"],
        question=questions,
        scope=lane,
        limit=limit,
        register=register.metadata,
        works=len(works),
        citations=sum(len(e["reviewed_lines"]) for e in selected),
        selected=[e["work"] for e in selected],
        reasons=dict(Counter(r["decision"] for r in rows)),
        works_reviewed_for_notices=dict(Counter(v[0] for v in status.values())),
        evidence_digest=reviewer.evidence_digest(asdict(task), selected),
        rows=rows,
    )
    report["pin"] = digest(report)
    return selected, report


def run(database, queue, pin, task, watch, target: Path, *, lane="both", limit=20, lang="en"):
    if target.exists() and any(target.iterdir()):
        raise ValueError("Use a fresh review directory")
    register = notices.read_register(watch)
    db = sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        db.execute("BEGIN")
        evidence, report = prepare(db, queue, pin, task, register, lane=lane, limit=limit)
    finally:
        db.close()
    zh = lang == "zh"

    def tr(c, e):
        return c if zh else e

    stats = [
        (tr("核对论文", "Works"), report["works"]),
        (tr("入选论文", "Selected works"), len(evidence)),
        (tr("行号引用", "Citations"), report["citations"]),
    ]
    cols = tr(
        ["状态", "原论文", "原评语范围", "项目", "修订", "出版核查"],
        ["Status", "Paper", "Original scope", "Project", "Revision", "Notices"],
    )
    rows = []
    for r in report["rows"]:
        src = queue["works"][r["work"]]
        rows.append(
            [
                cell(LABELS[r["decision"]][0 if zh else 1]),
                cell(link(src["link"], src["title"]), safe=True),
                cell(r["scope"] or "—"),
                cell(r["project"] or "—"),
                cell(r["revision"] or "—"),
                cell(" · ".join([r["notice"], *r["reasons"]])),
            ]
        )
    footer = tr(
        "每行对应一条项目线索，没有已扫描项目的论文单列。许可、行号和任务适配仍需复核。无 DOI 或未命中更新记录均不代表论文可靠。",
        "Rows are project leads plus one entry for each paper without a scanned project. Check license, lines and task fit. Missing DOIs and unmatched notices do not establish reliability.",
    )
    html = table_page(
        tr("待审方法与排除原因", "Review candidates and exclusions"),
        task.title,
        stats,
        cols,
        rows,
        lang=lang,
        footer=footer,
    )
    receipt = reviewer.write_packet(task, evidence, target)
    assert receipt["digest"] == report["evidence_digest"]
    save_json(target / "handoff.json", report)
    (target / "handoff.html").write_text(html, encoding="utf8")
    return dict(**receipt, citations=report["citations"], works=report["works"], pin=report["pin"])
