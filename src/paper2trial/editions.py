"""Compare public works and repository evidence across two local index snapshots."""

from __future__ import annotations

from collections import Counter
import sqlite3

from .fetch import save_json
from .trials import digest
from .views import cell, table_page

PUBLIC = "status IN ('accepted','indexed','journal')"
WORK = "work,normalized,venue,year,title,status,doi"
EDGE = "part,work,repo,relation,evidence_url"


def _diff(db, a, b):
    query = f"""select {EDGE} from {a}.links
              except select {EDGE} from {b}.links
              order by part,work,repo,relation,evidence_url"""
    return db.execute(query)


def _works(db, schema, title):
    return [
        dict(r)
        for r in db.execute(
            f"select {WORK} from {schema}.works where normalized=? and {PUBLIC} order by year,venue,work",
            (title,),
        )
    ]


def compare(db):
    """Use exact normalized titles only. No reassignment of a retired code link."""
    counts = {}
    snapshots = {}
    for schema in ("prior", "main"):
        snapshots[schema] = digest(
            [list(r) for r in db.execute(f"select part,digest,rows from {schema}.inputs order by part")]
        )
        counts[schema] = dict(
            public=db.execute(f"select count(*)from {schema}.works where {PUBLIC}").fetchone()[0],
            links=db.execute(f"select count(*)from {schema}.links").fetchone()[0],
        )
    # Include every new public identity even if a secondary version already existed.
    additions = [
        dict(r)
        for r in db.execute(f"""select {WORK} from main.works a
        where {PUBLIC} and not exists
        (select 1 from prior.works b where b.work=a.work and {PUBLIC}) order by normalized,work""")
    ]
    removed = counts["prior"]["public"] - counts["main"]["public"] + len(additions)
    groups = {}
    by_venue = Counter()
    for item in additions:
        by_venue[item["venue"]] += 1
        key = item["normalized"]
        if key in groups:
            continue
        now = _works(db, "main", key)
        before = _works(db, "prior", key)
        if len(now) > 1 or before:
            groups[key] = dict(previous=before, current=now, new=[])
    for item in additions:
        if item["normalized"] in groups:
            groups[item["normalized"]]["new"].append(item["work"])
    reasons = Counter()
    retired = []
    for row in _diff(db, "prior", "main"):
        old = db.execute(f"select {WORK} from prior.works where work=?", (row["work"],)).fetchone()
        if old is None:
            raise ValueError("Orphan repository evidence in earlier index")
        matches = _works(db, "main", old["normalized"])
        retained = db.execute(
            "select 1 from main.links where work=? and repo=?", (row["work"], row["repo"])
        ).fetchone()
        if retained:
            reason = "alternative_evidence"
        elif old["status"] not in {"accepted", "indexed", "journal"}:
            reason = "review"
        elif all(v["work"] != old["work"] for v in matches):
            reason = "outside_public_index"
        elif (
            row["part"] in {"codegraph", "pwc"}
            and len(matches) > 1
            and len(_works(db, "prior", old["normalized"])) == 1
        ):
            reason = "title_collision"
        else:
            reason = "review"
        reasons[reason] += 1
        retired.append(dict(evidence=dict(row), prior=dict(old), current=matches, reason=reason))
    added_links = sum(1 for _ in _diff(db, "main", "prior"))
    if counts["main"]["links"] - counts["prior"]["links"] != added_links - len(retired):
        raise ValueError("Inconsistent repository evidence counts")
    delta = dict(
        new_public=len(additions),
        no_longer_public=removed,
        new_by_venue=dict(sorted(by_venue.items())),
        titles_for_review=len(groups),
        new_in_review=sum(len(v["new"]) for v in groups.values()),
        added_links=added_links,
        retired_links=len(retired),
        reasons=dict(sorted(reasons.items())),
    )
    report = dict(
        schema=1,
        partitions=snapshots,
        counts=counts,
        delta=delta,
        groups=list(groups.values()),
        retired=retired,
    )
    report["pin"] = digest(report)
    return report


def export(report, folder, lang):
    def tr(c, e):
        return c if lang == "zh" else e

    def editions(rows):
        return " · ".join(f"{r['venue']} {r['year']} / {r['doi'] or '—'}" for r in rows) or "—"

    delta = report["delta"]
    labels = tr(
        ["新增公开记录", "退出公开范围", "待复核题名", "新代码证据", "移出的代码证据"],
        [
            "New public entries",
            "Left public set",
            "Titles to check",
            "New code evidence",
            "Retired code evidence",
        ],
    )
    stats = [
        (name, str(delta[key]))
        for name, key in zip(
            labels, ("new_public", "no_longer_public", "titles_for_review", "added_links", "retired_links")
        )
    ]
    columns = tr(
        ["复核项", "题名", "原有版本", "当前版本", "仓库", "证据类型", "标识"],
        ["Check", "Title", "Prior editions", "Current editions", "Repository", "Evidence", "Identity"],
    )
    text = {
        "title_collision": tr("题名不再唯一", "Title collision"),
        "alternative_evidence": tr("仍有其他证据", "Other evidence remains"),
        "outside_public_index": tr("已退出公开范围", "Outside public scope"),
        "review": tr("需核查", "Check source"),
    }
    rows = []
    for group in report["groups"]:
        now = group["current"]
        rows.append(
            [
                cell(tr("同题名", "Matching title")),
                cell(now[0]["title"]),
                cell(editions(group["previous"])),
                cell(editions(now)),
                cell("—"),
                cell("—"),
                cell(" / ".join(group["new"])),
            ]
        )
    for entry in report["retired"]:
        row = entry["evidence"]
        rows.append(
            [
                cell(text[entry["reason"]]),
                cell(entry["prior"]["title"]),
                cell(editions([entry["prior"]])),
                cell(editions(entry["current"])),
                cell(row["repo"]),
                cell(row["relation"]),
                cell(row["work"]),
            ]
        )
    title = tr("论文版本与代码证据变化", "Publication versions and changes to code evidence")
    subtitle = tr(
        "同一题名可能指向不同论文或同一成果的多种版本。先检查出版方和代码说明。移出一条证据不说明仓库被删除。",
        "An exact normalized title may refer to different publications or multiple versions. Inspect publisher and code evidence. A retired link does not imply the repository disappeared.",
    )
    page = table_page(title, subtitle, stats, columns, rows, lang=lang, footer="SHA-256 " + report["pin"])
    folder.mkdir(parents=True, exist_ok=True)
    if any((folder / f"editions.{ext}").exists() for ext in ("json", "html")):
        raise ValueError("Use a fresh edition report directory")
    save_json(folder / "editions.json", report)
    (folder / "editions.html").write_text(page, encoding="utf8")


def run(database, previous, folder, lang):
    if database.samefile(previous):
        raise ValueError("Compare two distinct snapshots")
    db = sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        db.execute("attach database ? as prior", (previous.resolve().as_uri() + "?mode=ro",))
        db.execute("pragma query_only=on")
        db.execute("begin")
        report = compare(db)
    finally:
        db.close()
    export(report, folder, lang)
    return {k: report[k] for k in ("counts", "delta", "pin")}
