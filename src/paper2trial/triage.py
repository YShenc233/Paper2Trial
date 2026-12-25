"""Build an offline reading queue from pinned GitHub traces and a local paper set.

A link, README signal, license field, suitability note and permission to reuse
code answer different questions. This module can neither authorize nor run code.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath
import re
from urllib.parse import quote

from .fetch import save_json
from .rank import RECOGNIZED
from .repositories import _slug
from .trace import prepare
from .trials import digest
from .views import cell, link, table_page

KINDS = ("implementation_lead", "mention", "name_only", "unmatched")
VERDICTS = ("direct", "transfer", "background", "unrelated")


def _plain(x, limit=512):
    if not isinstance(x, str) or not x or len(x) > limit or x.strip() != x or not x.isprintable():
        raise ValueError("Use a short, nonempty printable value")
    return x


def _revision(s):
    if not re.fullmatch("[0-9a-f]{40}", _plain(s)):
        raise ValueError("Require a pinned commit")
    return s


def _file(path):
    p = PurePosixPath(_plain(path, 1024))
    if p.is_absolute() or ".." in p.parts or not p.parts or str(p) != path or "\\" in path:
        raise ValueError("Unsafe source path")
    return path


def _collect(papers, reports):
    # A run can cover a subset of the local corpus. Match immutable evidence by work.
    works = {p["work"]: p for p in prepare(papers)}
    by_key = {w: dict(works[w]) for w in works}
    for p in by_key.values():
        p.pop("key", None)
    if not isinstance(reports, list) or not reports or not all(isinstance(x, dict) for x in reports):
        raise ValueError("Supply at least one trace")
    aliases = defaultdict(set)
    observed = defaultdict(list)
    unscreened = defaultdict(set)
    indexed = defaultdict(set)
    snapshots = defaultdict(list)
    signals = defaultdict(list)
    for p in papers:
        if p["work"] in works:
            for r in p.get("repositories", []):
                indexed[p["work"], _slug(_plain(r["repo"])).casefold()].add(_plain(r["relation"]))
    for run in reports:
        include = set()
        for p in run["papers"]:
            w = p["work"]
            if w in include or w not in works or any(p.get(k) != v for k, v in by_key[w].items()):
                raise ValueError("Trace has duplicate or mismatched paper evidence")
            include.add(w)
        if not include:
            raise ValueError("Empty trace scope")
        for t in run["checked"]:
            if not isinstance(t, dict):
                raise ValueError("Malformed trace snapshot")
            if t["state"] != "scanned":
                if t.get("repo"):
                    unscreened[_slug(_plain(t["repo"])).casefold()].add(_plain(t["state"]))
                if t.get("hits"):
                    raise ValueError("Unscanned project has matches")
                continue
            canonical = _slug(_plain(t["project"])).casefold()
            key = (canonical, _revision(t["revision"]))
            for alias in (canonical, _slug(_plain(t["repo"])).casefold()):
                aliases[alias].add(key)
            observed[canonical].append(t["project"])
            if type(t["code"]["count"]) is not int or t["code"]["count"] < 0:
                raise ValueError("Invalid source count")
            snapshots[key].append(t)
            hits = set()
            for h in t["hits"]:
                w = h["work"]
                if w not in include or w in hits or h["kind"] not in KINDS[:-1]:
                    raise ValueError("Invalid, duplicate or out-of-scope hit")
                if h["kind"] == "implementation_lead" and not t["code"]["count"]:
                    raise ValueError("A lead must have source evidence")
                signals[w, key].append(h)
                hits.add(w)
    incoming = defaultdict(set)
    unmatched = []
    for (work, slug), kinds in sorted(indexed.items()):
        projects = aliases.get(slug, set())
        if not projects:
            unmatched.append(
                dict(
                    work=work,
                    repo=slug,
                    relations=sorted(kinds),
                    reasons=sorted(unscreened.get(slug, {"untraced"})),
                )
            )
        for key in projects:
            incoming[work, key].update(kinds)
    pairs = []
    used = defaultdict(set)
    for work, key in signals:
        if any(h["kind"] == KINDS[0] for h in signals[work, key]):
            used[key].add(work)
    names = defaultdict(set)
    revisions = defaultdict(set)
    conflicts = set()
    for alias, keys in aliases.items():
        if len({k[0] for k in keys}) > 1:
            conflicts.update(keys)
        for key in keys:
            names[key].add(alias)
            revisions[key[0]].add(key[1])
    for w, key in sorted(signals.keys() | incoming.keys()):
        sources = snapshots[key]
        labels = {_plain(t["spdx"]) if t["spdx"] else "" for t in sources}
        readmes = {t["readme"].get("sha256") for t in sources if t["readme"]["status"] == "read"}
        reasons = []
        if len(labels) != 1:
            reasons.append("license_conflict")
        if len(readmes) > 1:
            reasons.append("readme_conflict")
        if key in conflicts:
            reasons.append("alias_conflict")
        if len(revisions[key[0]]) > 1:
            reasons.append("multiple_revisions")
        if len(used[key]) > 1:
            reasons.append("multiple_papers")
        if len({(t["code"]["count"], t["code"]["truncated"]) for t in sources}) > 1:
            reasons.append("tree_conflict")
        kinds = {h["kind"] for h in signals[w, key]}
        # Retain conflicting evidence. A previous stronger guess must not override a downgrade.
        kind = max(kinds, key=KINDS.index) if kinds else "unmatched"
        if len(kinds) > 1:
            reasons.append("varying_signal")
        spdx = next(iter(labels)) if len(labels) == 1 else ""
        collapsed = dict(
            work=w,
            project=sorted(observed[key[0]])[0],
            revision=key[1],
            kind=kind,
            aliases=sorted(names[key]),
            trace_hits=len(signals[w, key]),
            observations=len(sources),
            observed_kinds=sorted(kinds, key=KINDS.index),
            signals=sorted({_plain(x) for h in signals[w, key] for x in h["evidence"]}),
            relations=sorted(incoming[w, key]),
            spdx=spdx,
            recognized=spdx in RECOGNIZED,
            code_count=max(t["code"]["count"] for t in sources),
            partial_tree=any(t["code"]["truncated"] for t in sources),
            checked=max(t["checked"] for t in sources),
            paths=sorted({_file(x) for t in sources for x in t["code"]["examples"]}),
            flags=reasons,
        )
        pairs.append(collapsed)
    return works, pairs, unmatched, len(snapshots)


def _notes(decisions, pairs):
    if decisions is None:
        return {}, None
    if (
        not isinstance(decisions, dict)
        or set(decisions) != {"task", "notes"}
        or not isinstance(decisions["notes"], list)
    ):
        raise ValueError("Review file needs a task and notes")
    task = _plain(decisions["task"])
    known = {(r["work"], r["project"].casefold(), r["revision"]) for r in pairs}
    selected = {}
    for note in decisions["notes"]:
        if not isinstance(note, dict) or set(note) != {
            "work",
            "project",
            "revision",
            "reason",
            "scope",
            "file",
            "first",
            "last",
        }:
            raise ValueError("Unexpected review schema")
        k = (_plain(note["work"]), _slug(_plain(note["project"])).casefold(), _revision(note["revision"]))
        if k not in known or k in selected or note["scope"] not in VERDICTS:
            raise ValueError("Repeated review or unknown project, work, scope or commit")
        if (
            any(type(note[t]) is not int for t in ("first", "last"))
            or not 1 <= note["first"] <= note["last"]
        ):
            raise ValueError("Expected a valid line range")
        selected[k] = dict(
            scope=note["scope"],
            reason=_plain(note["reason"], 1200),
            file=_file(note["file"]),
            first=note["first"],
            last=note["last"],
        )
    return selected, task


def build(papers, reports, *, decisions=None, question=None):
    """Return distinct work/project/commit triples with reasons, coverage and unresolved leads."""
    works, pairs, unmatched, seen = _collect(papers, reports)
    notes, task = _notes(decisions, pairs)
    if question is not None and (type(question) is not int or question < 1):
        raise ValueError("Question must be a positive number from a blindspots report")
    positions = {r["work"]: i for i, r in enumerate(papers)}
    focus = {}
    for row in papers:
        w = row["work"]
        if w not in works:
            continue
        eligible = [a for a in row.get("appearances", []) if question is None or a["question"] == question]
        if not eligible and question is not None:
            continue
        ranks = [a[k] for a in eligible for k in ("title_rank", "extended_rank") if a[k] is not None]
        if any(type(v) is not int or v < 1 for v in ranks):
            raise ValueError("Invalid retrieval position")
        focus[w] = dict(
            title=row["title"],
            link=row["link"],
            doi=row["doi"],
            rank=min(ranks, default=None),
            questions=sorted({_plain(str(a["question"])) for a in eligible}),
        )
    if not focus:
        raise ValueError("No papers for that question")
    queue = []
    for r in pairs:
        w = r["work"]
        if w not in focus:
            continue
        note = notes.get((w, r["project"].casefold(), r["revision"]))
        scope = note["scope"] if note else "not_reviewed"
        # A reading queue. Never turn a high rank or a reviewer annotation into execution.
        if scope in ("background", "unrelated"):
            lane = 5
        elif r["flags"]:
            lane = 3
        elif scope in ("direct", "transfer"):
            lane = 0 if scope == "direct" else 1
        elif r["kind"] == KINDS[0]:
            lane = 2 if r["recognized"] else 3
        else:
            lane = 4
        queue.append({**r, "review": note, "lane": lane})
    queue.sort(
        key=lambda r: (
            r["lane"],
            KINDS.index(r["kind"]),
            not r["recognized"],
            focus[r["work"]]["rank"] or 10**9,
            positions[r["work"]],
            r["project"],
            r["revision"],
        )
    )
    unmatched = [a for a in unmatched if a["work"] in focus]
    hits = [r for r in queue if r["trace_hits"]]
    leads = [r for r in queue if r["kind"] == KINDS[0]]
    summary = dict(
        inputs=len(papers),
        papers=len(focus),
        snapshots_all_scopes=seen,
        incomplete_traces=sum(not t["complete"] for t in reports),
        pairs=len(queue),
        raw_hits=sum(r["trace_hits"] for r in hits),
        distinct_hits=len(hits),
        aliases=sum(len(r["aliases"]) > 1 for r in queue),
        flagged=sum(bool(r["flags"]) for r in queue),
        unscanned_links=len(unmatched),
        leads=len(leads),
        works_with_leads=len({r["work"] for r in leads}),
        recognized_works=len({r["work"] for r in leads if r["recognized"]}),
        reviewed=sum(r["review"] is not None for r in queue),
        lanes=dict(Counter(str(r["lane"]) for r in queue)),
    )
    out = dict(
        schema=1,
        question=question,
        task=task,
        summary=summary,
        works=focus,
        queue=queue,
        unscanned=unmatched,
        inputs=dict(
            papers=digest(papers),
            traces=sorted(digest(t) for t in reports),
            decisions=digest(decisions) if decisions is not None else None,
        ),
    )
    return {**out, "pin": digest(out)}


def verify(result, papers, reports, *, pin, decisions=None):
    actual = build(papers, reports, decisions=decisions, question=result["question"])
    if actual["pin"] != pin or digest(result) != digest(actual):
        raise ValueError("Queue or evidence has changed")
    return actual


def export(result, target: Path, lang="en"):
    if target.exists() and any(target.iterdir()):
        raise ValueError("Use a fresh code triage directory")
    zh = lang == "zh"

    def tr(a, b):
        return a if zh else b

    title = tr("哪些代码值得先读？", "Which implementations deserve closer reading?")
    stats = result["summary"]
    cards = [
        (tr("范围内论文", "Papers"), stats["papers"]),
        (tr("有实现线索", "Papers with leads"), stats["works_with_leads"]),
        (tr("可识别许可标识", "With license labels"), stats["recognized_works"]),
        (tr("已有评语", "Reviewed pairs"), stats["reviewed"]),
    ]
    scope = result["task"] or tr("尚未给出任务评语", "No task reviews supplied")
    if result["question"] is not None:
        scope += f" · Q{result['question']}"
    if stats["incomplete_traces"]:
        scope += tr(" · 含未完成的检查", " · Incomplete trace")
    head = tr(
        ["阅读次序", "论文", "匹配", "项目与提交", "许可标识", "任务评语", "证据", "需复查"],
        ["Read", "Paper", "Signal", "Project and commit", "License label", "Review", "Evidence", "Flags"],
    )
    label = tr(
        ["直接相关", "可迁移", "先看源码", "核对来源", "弱线索", "低优先"],
        ["Direct", "Transfer", "Read code", "Check origin", "Weak", "Low"],
    )
    kinds = tr(["实现线索", "提及", "仅名称", "未命中"], ["Lead", "Mention", "Name", "Unmatched"])
    rows = []
    for r in result["queue"]:
        w = result["works"][r["work"]]
        root = "https://github.com/" + r["project"]
        sha = r["revision"]
        note = r["review"]
        if note:
            url = (
                f"{root}/blob/{sha}/" + quote(note["file"], safe="/") + f"#L{note['first']}-L{note['last']}"
            )
            decision = link(url, note["scope"] + " · " + note["reason"])
        else:
            decision = "—"
        evidence = " · ".join(r["signals"] + r["relations"])
        if len(r["aliases"]) > 1:
            evidence += " · " + " / ".join(r["aliases"])
        rows.append(
            [
                cell(label[r["lane"]], "", r["lane"]),
                cell(link(w["link"], w["title"]), safe=True),
                cell(kinds[KINDS.index(r["kind"])]),
                cell(link(root + "/tree/" + sha, r["project"] + " · " + sha[:9]), safe=True),
                cell(r["spdx"] or "—"),
                cell(decision, safe=True),
                cell(evidence),
                cell(" · ".join(r["flags"]) or "—"),
            ]
        )
    for item in result["unscanned"]:
        w = result["works"][item["work"]]
        rows.append(
            [
                cell(tr("未扫描", "Unscanned"), "", 6),
                cell(link(w["link"], w["title"]), safe=True),
                cell("—"),
                cell(item["repo"]),
                cell("—"),
                cell("—"),
                cell(" · ".join(item["relations"])),
                cell(" · ".join(item["reasons"])),
            ]
        )
    note = tr(
        "按论文、标准仓库地址与提交号去重。评语来自本地审阅，行号需要人工核实。顺序只用于阅读。不会自动授权、导入或运行代码。",
        "Deduplicated by work, canonical project and commit. Notes are supplied locally. Check cited lines manually. Only prioritizes reading. Never authorizes, imports or runs code.",
    )
    html = table_page(title, scope, cards, head, rows, lang=lang, footer=note)
    save_json(target / "triage.json", result)
    (target / "triage.html").write_text(html, encoding="utf8")
