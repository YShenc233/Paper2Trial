"""Check a ranked list or an entire local corpus for publication notices.

Never guess links by author, year or fuzzy title. Distinguish an update
notice from the original paper. A missed match says nothing about validity.
"""

from __future__ import annotations

from collections import Counter, defaultdict
import csv
from dataclasses import dataclass
import hashlib
import io
from pathlib import Path
import re
import sqlite3
import unicodedata

from .fetch import save_json
from .trials import digest
from .views import cell, table_page

REFERENCE = "https://www.crossref.org/documentation/retrieve-metadata/retraction-watch/"
COLUMNS = {"Record ID", "OriginalPaperDOI", "RetractionDOI", "RetractionNature", "RetractionDate"}
NATURE = {
    "retraction": "retraction",
    "correction": "correction",
    "expression of concern": "concern",
    "reinstatement": "reinstatement",
}
EXPLICIT = re.compile(
    r"^(retracted|withdrawn)(?:\s+(?:article|paper|preprint))?\s*[:\-–—]|\s*[\[(](retracted|withdrawn)(?:\s+(?:article|paper|preprint))?[\])]\s*$"
)
NOTICE = re.compile(
    r"^(retraction(?: note)?|withdrawal(?: notice)?|publisher correction|author correction|correction|corrigendum|erratum|editorial expression of concern|expression of concern|reinstatement)(?:\s+(?:of|to|for)\b|\s*[:\-–—])"
)
ID = re.compile(r"10\.[0-9]{4,9}/[^\s\x00-\x1f\x7f]+", re.ASCII)


def canon(value):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("Expected a DOI string")
    clean = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", value.strip().lower())
    if not ID.fullmatch(clean) or any(ch.isspace() for ch in clean):
        return ""
    return clean


def title_signal(title):
    if not isinstance(title, str) or not title.strip():
        raise ValueError("Expected a paper title")
    clean = " ".join(unicodedata.normalize("NFKC", title).casefold().split())
    hit = EXPLICIT.search(clean) or re.match(r"^\[(retracted|withdrawn)\](?:\s|$)", clean)
    if hit:
        return "title_" + next(s for s in hit.groups() if s)
    return "notice_title" if NOTICE.match(clean) else ""


@dataclass(frozen=True)
class Register:
    metadata: dict
    originals: dict
    updates: set


def read_register(path: Path):
    """Hash and parse the same bytes, keeping only notice identifiers and dates."""
    raw = path.read_bytes()
    key = hashlib.sha256(raw).hexdigest()
    data = io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8-sig", newline="")
    originals = defaultdict(list)
    updates = set()
    seen = set()
    types = Counter()
    unlinked = 0
    try:
        rows = csv.DictReader(data, strict=True)
        fields = rows.fieldnames or []
        if not COLUMNS.issubset(fields) or len(fields) != len(set(fields)):
            raise ValueError("Invalid Retraction Watch columns")
        for row in rows:
            if None in row or any(row[k] is None for k in COLUMNS):
                raise ValueError("Incomplete notice row")
            number = row["Record ID"].strip()
            if not number or number in seen:
                raise ValueError("Missing or repeated record ID")
            seen.add(number)
            kind = NATURE.get(row["RetractionNature"].strip().casefold(), "unknown")
            types[kind] += 1
            orig = canon(row["OriginalPaperDOI"])
            changed = canon(row["RetractionDOI"])
            if changed and changed != orig:
                updates.add(changed)
            if not orig:
                unlinked += 1
                continue
            originals[orig].append(
                dict(id=number, kind=kind, date=row["RetractionDate"].strip(), notice_doi=changed)
            )
    except csv.Error as exc:
        raise ValueError("Cannot parse notice CSV") from exc
    if not seen or not originals:
        raise ValueError("No original DOI in the notice file")
    return Register(
        dict(source=REFERENCE, sha256=key, records=len(seen), types=dict(types), unlinked=unlinked),
        dict(originals),
        updates,
    )


def classify(title, doi, register, multiple=False):
    sig = title_signal(title)
    norm = canon(doi)
    flags = {sig} if sig else set()
    notes = register.originals.get(norm, [])
    flags.update(t["kind"] for t in notes)
    if norm in register.updates:
        flags.add("notice_doi")
    if multiple:
        flags.add("multiple_dois")
    # A reinstatement calls for source review. Date order alone is insufficient.
    if flags & {"title_withdrawn", "title_retracted", "retraction"} and "reinstatement" not in flags:
        group = "hold"
    elif flags:
        group = "review"
    else:
        group = "no_match" if norm else "no_doi"
    return group, sorted(flags), notes


def select(db, ranked=None):
    fields = "work,title,doi,doi_count,status,year,venue"
    if ranked is None:
        yield from db.execute(
            f"SELECT {fields} FROM works WHERE status IN ('indexed','journal','accepted') ORDER BY work"
        )
        return
    if not isinstance(ranked, dict) or not isinstance(ranked.get("items"), list):
        raise ValueError("Provide a search result with an items list")
    visited = set()
    for item in ranked["items"]:
        if not isinstance(item, dict) or not isinstance(item.get("work"), str) or item["work"] in visited:
            raise ValueError("Invalid or duplicate paper in shortlist")
        visited.add(item["work"])
        row = db.execute(f"SELECT {fields} FROM works WHERE work=?", (item["work"],)).fetchone()
        if (
            row is None
            or row["title"] != item.get("title")
            or row["status"] not in ("indexed", "journal", "accepted")
        ):
            raise ValueError("Shortlist is stale or has unresolved publication status")
        if "doi" in item and canon(item["doi"]) != canon(row["doi"]):
            raise ValueError("Shortlist DOI changed")
        yield row


def audit(db, register, ranked=None):
    fingerprint = hashlib.sha256()
    totals = Counter()
    signals = Counter()
    flagged = []
    for item in select(db, ranked):
        row = dict(item)
        group, reasons, events = classify(row["title"], row["doi"], register, row["doi_count"] > 1)
        totals[group] += 1
        signals.update(reasons)
        fingerprint.update(bytes.fromhex(digest(row)))
        if reasons:
            flagged.append(dict(**row, group=group, reasons=reasons, events=events))
    if not totals:
        raise ValueError("No eligible literature records")
    report = dict(
        schema=1,
        register=register.metadata,
        scope="catalog" if ranked is None else "shortlist",
        snapshot=fingerprint.hexdigest(),
        examined=sum(totals.values()),
        counts=dict(totals),
        signals=dict(signals),
        flagged=flagged,
    )
    report["pin"] = digest(report)
    return report


NAMES = {
    "title_retracted": "题名标撤稿",
    "title_withdrawn": "题名标撤回",
    "notice_title": "更新通知标题",
    "notice_doi": "更新通知 DOI",
    "correction": "勘误",
    "concern": "关注声明",
    "reinstatement": "恢复发表",
    "multiple_dois": "关联多个 DOI",
    "retraction": "撤稿记录",
    "unknown": "其他更新",
    "hold": "暂停采用",
    "review": "待核对",
}


def export(report, folder, ranked=None, lang="en"):
    zh = lang == "zh"

    def tr(c, e):
        return c if zh else e

    def label(k):
        return NAMES[k] if zh else k.replace("_", " ")

    groups = ("hold", "review", "no_match", "no_doi")
    names = tr(
        ["暂停采用", "待核对", "DOI 未命中", "无可用 DOI"],
        ["On hold", "Check source", "No match by DOI", "No usable DOI"],
    )
    stats = [(tr("检查篇数", "Checked"), str(report["examined"]))] + [
        (k, str(report["counts"].get(v, 0))) for k, v in zip(names, groups)
    ]
    titles = tr(
        ["处理", "信号", "题名", "来源", "年", "论文编号", "原始 DOI 字段", "记录 ID", "更新日期"],
        [
            "Disposition",
            "Signals",
            "Title",
            "Venue",
            "Year",
            "Work",
            "DOI as indexed",
            "Record ID",
            "Update dates",
        ],
    )
    body = []
    for v in report["flagged"]:
        body.append(
            [
                cell(label(v["group"])),
                cell(" / ".join(map(label, v["reasons"]))),
                cell(v["title"]),
                cell(v["venue"]),
                cell(v["year"]),
                cell(v["work"]),
                cell(v["doi"] or "—"),
                cell(", ".join(t["id"] for t in v["events"]) or "—"),
                cell(", ".join(t["date"] for t in v["events"]) or "—"),
            ]
        )
    title = tr("论文更新核对", "Publication notices")
    intro = tr(
        "下表仅列出触发信号的记录。更正、关注声明和恢复发表均需核对出版方。未命中不能证明论文有效。",
        "Only flagged entries appear below. Check corrections, concerns and reinstatements with the publisher. A missed match establishes no clearance.",
    )
    details = report["register"]
    foot = (
        tr(
            "数据源为 Crossref 提供的 Retraction Watch 文件。未提供有效原文 DOI 的更新共 ",
            "Retraction Watch via Crossref. Updates lacking usable original DOIs ",
        )
        + str(details["unlinked"])
        + " / "
        + str(details["records"])
        + " · SHA-256 "
        + details["sha256"]
    )
    page = table_page(title, intro, stats, titles, body, lang=lang, footer=foot)
    folder.mkdir(parents=True, exist_ok=True)
    if any((folder / name).exists() for name in ("notices.json", "notices.html", "screened.json")):
        raise ValueError("Use a fresh notice report directory")
    if ranked is not None:
        blocked = {v["work"] for v in report["flagged"]}
        kept = [v for v in ranked["items"] if v["work"] not in blocked]
        save_json(
            folder / "screened.json",
            dict(notices_pin=report["pin"], no_doi=report["counts"].get("no_doi", 0), items=kept),
        )
    save_json(folder / "notices.json", report)
    (folder / "notices.html").write_text(page, encoding="utf8")


def run(database, register_path, ranked, folder, lang):
    register = read_register(register_path)
    db = sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        report = audit(db, register, ranked)
    finally:
        db.close()
    export(report, folder, ranked, lang)
    return {k: report[k] for k in ("pin", "examined", "counts", "scope")}
