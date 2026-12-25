"""Provenance-preserving index and offline paper-to-repository matching."""

from __future__ import annotations

from collections import Counter
from dataclasses import astuple
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time

from .fetch import checksum
from .sources import PUBLIC, Record, copilot, curated, dblp, journal, norm, repos, review_notes, web_url
from .streams import scope

SCHEMA = """
CREATE TABLE IF NOT EXISTS inputs (
  part TEXT PRIMARY KEY, digest TEXT NOT NULL, rows INTEGER NOT NULL, updated INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS evidence (
  part TEXT NOT NULL, work TEXT NOT NULL, normalized TEXT NOT NULL,
  source TEXT NOT NULL, external TEXT NOT NULL, venue TEXT NOT NULL, year INTEGER NOT NULL,
  title TEXT NOT NULL, status TEXT NOT NULL, link TEXT, abstract TEXT, keywords TEXT,
  doi TEXT, detail TEXT, code TEXT, priority INTEGER NOT NULL,
  PRIMARY KEY (part, external));
CREATE TABLE IF NOT EXISTS links (
  part TEXT NOT NULL, work TEXT NOT NULL, repo TEXT NOT NULL COLLATE NOCASE, relation TEXT NOT NULL,
  evidence_url TEXT NOT NULL, PRIMARY KEY (part, work, repo, relation));
CREATE TABLE IF NOT EXISTS works (
  work TEXT UNIQUE, normalized TEXT, venue TEXT, year INTEGER, title TEXT,
  status TEXT, link TEXT, abstract TEXT, keywords TEXT, doi TEXT, priority INTEGER,
  evidence_count INTEGER, doi_count INTEGER);
CREATE TABLE IF NOT EXISTS supplements (
  work TEXT PRIMARY KEY, source TEXT NOT NULL, external TEXT NOT NULL,
  doi TEXT NOT NULL, digest TEXT NOT NULL, retrieved INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS repos (
  repo TEXT PRIMARY KEY COLLATE NOCASE, checked INTEGER, state TEXT,
  spdx TEXT, revision TEXT, info TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(
  title,keywords,abstract,content='works',content_rowid='rowid', tokenize='unicode61 remove_diacritics 2');
CREATE INDEX IF NOT EXISTS source_work ON evidence(work);
CREATE INDEX IF NOT EXISTS title_lookup ON works(normalized);
CREATE INDEX IF NOT EXISTS venue_year ON works(venue,year);
CREATE INDEX IF NOT EXISTS linked ON links(work);
CREATE INDEX IF NOT EXISTS doi_lookup ON works(doi COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS repo_lookup ON links(repo);
"""
PRIORITY = {
    "anthology": 43,
    "rss": 36,
    "program": 39,
    "curated": 50,
    "openreview": 45,
    "crossref": 40,
    "pmlr": 42,
    "copilot": 35,
    "dblp": 20,
}
VERSION = "4"


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=60)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA busy_timeout = 60000")
    db.execute("PRAGMA cache_size = -131072")
    db.execute("PRAGMA temp_store = MEMORY")
    db.executescript(SCHEMA)
    return db


def identity(rec: Record) -> str:
    """A work groups title variants within one venue, year and decision class."""
    lane = "public" if rec.status in PUBLIC else rec.status
    key = "\n".join((lane, rec.venue, str(rec.year), norm(rec.title)))
    return hashlib.sha256(key.encode()).hexdigest()[:32]


def _upsert(db, part, digest, records) -> int:
    db.execute("DELETE FROM evidence WHERE part=?", (part,))
    db.execute("DELETE FROM links WHERE part=?", (part,))
    count = 0
    for item in records:
        work = identity(item)
        rank = PRIORITY[item.source] + 50 * int(bool(item.abstract))
        db.execute(
            "INSERT INTO evidence VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (part, work, norm(item.title), *astuple(item), rank),
        )
        for repo, relation in item.links():
            db.execute(
                "INSERT OR IGNORE INTO links VALUES(?,?,?,?,?)",
                (part, work, repo, relation, web_url(item.link)),
            )
        count += 1
    db.execute("INSERT OR REPLACE INTO inputs VALUES(?,?,?,?)", (part, digest, count, int(time.time())))
    return count


def materialize(db, overlays=()):
    """Make associations explicit. Preserve conflicting evidence for review."""
    db.execute("DELETE FROM works")
    db.execute("""
      WITH grouped AS (
          SELECT work, max(status='accepted') AS accepted, max(link) AS any_link,
            max(NULLIF(link,'')) FILTER(WHERE source IN ('curated','openreview')) AS primary_link,
            max(keywords) AS any_keywords, max(doi) AS any_doi, count(*) AS n,
            count(DISTINCT NULLIF(doi,'')) AS doi_count
          FROM evidence GROUP BY work
      )
      INSERT INTO works
      SELECT e.work, e.normalized, e.venue, e.year, e.title,
        CASE WHEN g.accepted THEN 'accepted' ELSE e.status END,
        COALESCE(g.primary_link, NULLIF(e.link,''),g.any_link,''),
        e.abstract, COALESCE(NULLIF(e.keywords,''),g.any_keywords,''),
        COALESCE(NULLIF(e.doi,''),g.any_doi,''), e.priority, g.n, g.doi_count
      FROM grouped g JOIN evidence e ON e.rowid=(
        SELECT rowid FROM evidence WHERE work=g.work
        ORDER BY priority DESC, external ASC, part ASC LIMIT 1
      )
    """)
    from .enrichment import merge

    attached = merge(db, overlays)
    db.execute("INSERT INTO search(search) VALUES('rebuild')")
    return attached


def _import_pwc(db, path: Path) -> dict:
    import pyarrow.parquet as pq

    db.execute("DELETE FROM links WHERE part='pwc'")
    unambiguous = {}
    # Only titles unique within the imported public corpus. This remains a
    # candidate link, never proof that a repository implements this work.
    eligible = db.execute("""
       SELECT normalized, min(work) FROM works
       WHERE status IN ('accepted','indexed','journal')
       GROUP BY normalized HAVING count(*)=1 AND max(doi_count)<=1 AND length(normalized)>=24
    """)
    for key, work in eligible:
        unambiguous[key] = work
    counters = Counter()
    fields = ["paper_title", "paper_url", "repo_url", "is_official"]
    for batch in pq.ParquetFile(path).iter_batches(batch_size=4096, columns=fields):
        for row in batch.to_pylist():
            counters["seen"] += 1
            key = norm(row["paper_title"] or "")
            if key not in unambiguous:
                continue
            for slug in repos(row["repo_url"] or ""):
                relation = "archive-author" if row["is_official"] is True else "archive-other"
                cur = db.execute(
                    "INSERT OR IGNORE INTO links VALUES(?,?,?,?,?)",
                    ("pwc", unambiguous[key], slug, relation, web_url(row["paper_url"])),
                )
                counters[relation] += cur.rowcount
    return dict(counters)


def partitions(folder: Path, years: set[int], catalog: dict, additions=()):
    from . import annual, pmlr, proceedings

    yield from annual.partitions(folder, years, catalog.get("conf", {}))

    yield from proceedings.partitions(folder, years, catalog.get("conf", {}))

    yield from pmlr.partitions(folder, years, catalog.get("pmlr", {}))
    for path in sorted((folder / "paperlists").glob("*.json")):
        match = re.fullmatch(r"([a-z0-9_]+?)(20\d\d)\.json", path.name)
        if match and int(match[2]) in years and match[1] in catalog["copilot"]:
            y = int(match[2])
            yield "copilot/" + path.stem, path, copilot(path, catalog["copilot"][match[1]], y)
    for path in sorted((folder / "crossref").glob("*.jsonl.gz")):
        issn, year = path.name.split(".")[0].split("_")
        if int(year) in years and issn in catalog["issn"]:
            yield f"crossref/{issn}/{year}", path, journal(path, catalog["issn"][issn], int(year))
    for path in sorted((folder / "openreview").glob("*.jsonl.gz")):
        yield "openreview/" + path.name, path, (it for it in review_notes(path) if it.year in years)
    for path in sorted(folder.glob("dblp-????-??-01.xml.gz"), reverse=True)[:1]:
        yield "dblp", path, dblp(path, catalog, years)
    for path in additions:
        yield "curated/" + path.name, path, (it for it in curated(path) if it.year in years)


def build(db, folder: Path, years: set[int], *, catalog=None, additions=(), archive=True) -> dict:
    """Refresh changed inputs. Omitted partitions are removed in one transaction."""
    catalog = catalog or scope()
    settings = json.dumps([VERSION, sorted(years), catalog], sort_keys=True)
    changes, expected = {}, set()
    from .enrichment import snapshots

    overlays = list(snapshots(folder))
    before = dict(db.execute("SELECT part,digest FROM inputs"))
    signature_overlay = hashlib.sha256(
        json.dumps([info["sha256"] for _, info in overlays], sort_keys=True).encode()
    ).hexdigest()
    with db:
        for part, path, records in partitions(folder, years, catalog, additions):
            if part in expected:
                raise ValueError(f"Duplicate partition {part}")
            expected.add(part)
            content = checksum(path)
            receipt = path.with_name(path.name + ".receipt.json")
            if receipt.exists() and json.loads(receipt.read_text(encoding="utf8"))["sha256"] != content:
                raise ValueError(f"Checksum mismatch for {path.name}")
            signature = hashlib.sha256((content + settings).encode()).hexdigest()
            if before.get(part) != signature:
                changes[part] = _upsert(db, part, signature, records)
        if not expected:
            raise ValueError("No usable sources found. Fetch snapshots or provide curated input")
        if overlays:
            expected.add("openalex")
            if before.get("openalex") != signature_overlay:
                changes["openalex"] = "pending"
        for stale in sorted(before.keys() - expected - {"pwc", "codegraph"}):
            for table in ("inputs", "links", "evidence"):
                db.execute(f"DELETE FROM {table} WHERE part=?", (stale,))
            changes[stale] = "removed"
        if changes:
            result = materialize(db, overlays)
            if overlays:
                changes["openalex"] = result
                db.execute(
                    "INSERT OR REPLACE INTO inputs VALUES(?,?,?,?)",
                    ("openalex", signature_overlay, result.get("attached", 0), int(time.time())),
                )
        pwc = folder / "pwc-links-2025.parquet"
        if archive and pwc.exists():
            sha = checksum(pwc)
            receipt = pwc.with_name(pwc.name + ".receipt.json")
            if receipt.exists() and json.loads(receipt.read_text(encoding="utf8"))["sha256"] != sha:
                raise ValueError("Papers with Code archive checksum mismatch")
            if changes or before.get("pwc") != sha:
                stats = _import_pwc(db, pwc)
                db.execute(
                    "INSERT OR REPLACE INTO inputs VALUES(?,?,?,?)",
                    ("pwc", sha, stats["seen"], int(time.time())),
                )
                changes["pwc"] = stats
        elif "pwc" in before:
            db.execute("DELETE FROM links WHERE part='pwc'")
            db.execute("DELETE FROM inputs WHERE part='pwc'")
            changes["pwc"] = "removed"
        from .fetch import GRAPH_FILES, GRAPH_REVISION

        graph = folder / "codegraph"
        if archive and graph.exists():
            for name, expected_hash in GRAPH_FILES.items():
                if checksum(graph / name) != expected_hash:
                    raise ValueError(f"Code graph checksum mismatch for {name}")
            if changes or before.get("codegraph") != GRAPH_REVISION:
                graph_stats = _import_graph(db, graph)
                db.execute(
                    "INSERT OR REPLACE INTO inputs VALUES(?,?,?,?)",
                    ("codegraph", GRAPH_REVISION, graph_stats["seen"], int(time.time())),
                )
                changes["codegraph"] = graph_stats
        elif "codegraph" in before:
            db.execute("DELETE FROM links WHERE part='codegraph'")
            db.execute("DELETE FROM inputs WHERE part='codegraph'")
            changes["codegraph"] = "removed"
        if changes:
            db.execute("DELETE FROM links WHERE part='discovery' AND work NOT IN (SELECT work FROM works)")
    return changes


def _import_graph(db, folder):
    """Conservative title join. Never merge graph preprints into accepted records."""
    import pyarrow.parquet as pq

    db.execute("DELETE FROM links WHERE part='codegraph'")

    def scan(name, fields):
        parquet = pq.ParquetFile(folder / (name + ".parquet"))
        for batch in parquet.iter_batches(batch_size=8192, columns=fields):
            yield from batch.to_pylist()

    by_title = dict(
        db.execute("""
       SELECT normalized, min(work) FROM works WHERE status IN ('accepted','indexed','journal')
       GROUP BY normalized HAVING count(*)=1 AND max(doi_count)<=1 AND length(normalized)>=24
    """)
    )
    by_paper = {}
    for paper in scan("papers", ["id", "title", "url"]):
        match = by_title.get(norm(paper["title"] or ""))
        if match:
            by_paper[paper["id"]] = (match, web_url(paper["url"]))
    by_repo = {row["id"]: row["full_name"] for row in scan("repositories", ["id", "full_name"])}
    result = Counter()
    for edge in scan("paper_repositories", ["paper_id", "repository_id", "is_official"]):
        result["seen"] += 1
        matched = by_paper.get(edge["paper_id"])
        slug = by_repo.get(edge["repository_id"])
        if not matched or not slug or repos("https://github.com/" + slug) != [slug]:
            continue
        relation = "graph-author" if edge["is_official"] is True else "graph-community"
        cur = db.execute(
            "INSERT OR IGNORE INTO links VALUES(?,?,?,?,?)",
            ("codegraph", matched[0], slug, relation, matched[1]),
        )
        result[relation] += cur.rowcount
    return dict(result)
