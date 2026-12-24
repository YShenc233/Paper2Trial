"""Optional OpenAlex abstract discovery for already-published DOI records.

Only send DOIs from public feeds. A hit cannot establish a decision, create a
work, displace a primary abstract, or settle a DOI or title disagreement.
"""

from __future__ import annotations

from collections import Counter
import gzip
import hashlib
import json
from pathlib import Path
import re
import time

import requests

from .feeds import _partition
from .fetch import checksum
from .sources import clean, norm, repos

ENDPOINT = "https://api.openalex.org/works"
FIELDS = "id,doi,title,publication_year,abstract_inverted_index"
SAFE_DOI = re.compile(r"10\.[0-9]{4,9}/[a-z0-9._/():;-]{1,130}", re.I)
OPENALEX = re.compile(r"https://openalex\.org/W[0-9]+")
PUBLIC_FEEDS = ("crossref", "dblp", "openreview", "copilot", "kdd")


def text_from_index(inverted):
    """Reassemble only complete, unambiguous token positions. Reject sparse indices."""
    if not inverted or not isinstance(inverted, dict):
        return ""
    words = {}
    for token, positions in inverted.items():
        if not isinstance(token, str) or not isinstance(positions, list):
            return ""
        for pos in positions:
            if type(pos) is not int or not 0 <= pos < 8192 or pos in words:
                return ""
            words[pos] = token
    if not words or max(words) + 1 != len(words):
        return ""
    return clean(" ".join(words[i] for i in range(len(words))))


def snapshots(folder: Path):
    """A request receipt covers all requested DOIs, including negative results."""
    for path in sorted((folder / "openalex").glob("*.jsonl.gz")):
        meta = json.loads(path.with_name(path.name + ".receipt.json").read_text(encoding="utf8"))
        if meta["query"]["url"] != ENDPOINT or checksum(path) != meta["sha256"]:
            raise ValueError("Invalid OpenAlex receipt")
        yield path, meta


def candidates(db, years, venues=(), *, works=()):
    if not years or not (venues or works):
        raise ValueError("Specify years plus venues or a ranked shortlist")
    sql = """SELECT w.work,w.doi,w.venue FROM works w
           WHERE w.doi_count=1 AND w.status IN ('journal','accepted','indexed')
             AND COALESCE(w.abstract,'')=''"""
    params = []
    for field, values in [("year", years), ("venue", venues)]:
        if values:
            sql += f" AND w.{field} IN (" + ",".join("?" for _ in values) + ")"
            params.extend(values)
    params.extend(PUBLIC_FEEDS)
    sql += (
        """ AND EXISTS(SELECT 1 FROM evidence e WHERE e.work=w.work AND e.doi=w.doi
                        AND e.source IN ("""
        + ",".join("?" for _ in PUBLIC_FEEDS)
        + "))"
    )
    sql += " ORDER BY w.year DESC,w.venue,w.work"
    keep = set(works)
    for row in db.execute(sql, params):
        if keep and row["work"] not in keep:
            continue
        doi = row["doi"].casefold()
        if SAFE_DOI.fullmatch(doi):
            yield doi


def _query(session, dois):
    if not 1 <= len(dois) <= 100 or not all(SAFE_DOI.fullmatch(d) for d in dois):
        raise ValueError("Invalid DOI batch")
    r = session.get(
        ENDPOINT,
        params={"filter": "doi:" + "|".join(dois), "per_page": 100, "select": FIELDS},
        headers={"User-Agent": "Paper2Trial (public DOI abstract lookup)"},
        timeout=(8, 60),
        allow_redirects=False,
    )
    if r.status_code != 200:
        raise ValueError(f"OpenAlex HTTP {r.status_code}. Completed batches remain reusable.")
    body = r.json()
    if int(body["meta"]["count"]) != len(body["results"]):
        raise ValueError("Truncated OpenAlex response")
    by_id = {}
    unexpected = False
    for work in body["results"]:
        doi = str(work.get("doi") or "").casefold().removeprefix("https://doi.org/")
        if doi not in dois:
            # Upstream aliases may return another edition or even a different year.
            # Never attach that text. Retain "unresolved" on unmatched requests.
            unexpected = True
            continue
        if not OPENALEX.fullmatch(work.get("id") or ""):
            raise ValueError("Source returned an invalid work identifier")
        if doi in by_id:
            by_id[doi] = {"DOI": doi, "state": "ambiguous"}
            continue
        abstract = text_from_index(work.get("abstract_inverted_index"))
        by_id[doi] = dict(
            DOI=doi,
            state="found" if abstract else "no_abstract",
            id=work["id"],
            title=clean(work.get("title") or ""),
            source_year=work.get("publication_year"),
            abstract=abstract,
        )
    missing = "unresolved" if unexpected else "not_found"
    rows = [by_id.get(doi, {"DOI": doi, "state": missing}) for doi in dois]
    # Keyless quotas are shared. Do not retry a quota error or spend a reserve.
    remaining = r.headers.get("X-RateLimit-Remaining")
    limit = r.headers.get("X-RateLimit-Limit")
    stop = bool(remaining and limit and int(remaining) <= max(5, 0.20 * int(limit)))
    return rows, stop


def enrich(
    db, folder: Path, *, years, venues=(), works=(), limit=500, session=None, delay=1.3, progress=None
):
    """Download only a bounded number of public metadata records, offline indexing is separate."""
    if type(limit) is not int or not 1 <= limit <= 50000:
        raise ValueError("Set a limit of 1 to 50000 DOIs")
    existing = {d for _, info in snapshots(folder) for d in info["query"]["dois"]}
    wanted = []
    for d in candidates(db, years, venues, works=works):
        if d not in existing:
            wanted.append(d)
            existing.add(d)
        if len(wanted) >= limit:
            break
    session = session or requests.Session()
    counts = Counter()
    done = 0
    stop = False
    for i in range(0, len(wanted), 100):
        batch = sorted(wanted[i : i + 100])
        query = {"url": ENDPOINT, "version": 1, "dois": batch, "select": FIELDS}
        key = hashlib.sha256("\n".join(batch).encode()).hexdigest()
        if i and delay:
            time.sleep(delay)
        rows, stop = _query(session, batch)
        _partition(folder / "openalex" / (key + ".jsonl.gz"), query, [(len(rows), rows)])
        counts.update(r["state"] for r in rows)
        done += len(rows)
        if progress:
            progress(done, dict(counts))
        if stop:
            break
    return dict(
        requested=done,
        states=dict(counts),
        stopped_for_reserve=stop,
        pending=len(wanted) - done,
        errors=int(stop and done < len(wanted)),
    )


def merge(db, files):
    """Apply only exact DOI and normalized-title matches to otherwise blank entries."""
    stats = Counter()
    db.execute("DELETE FROM supplements")
    db.execute("DELETE FROM links WHERE part='openalex'")
    if not files:
        return dict(stats)
    for path, meta in files:
        expected = set(meta["query"]["dois"])
        with gzip.open(path, "rt", encoding="utf8") as fh:
            for line in fh:
                data = json.loads(line)
                doi = data["DOI"]
                if doi not in expected:
                    raise ValueError("Unexpected or repeated DOI in cached batch")
                expected.remove(doi)
                if data["state"] != "found":
                    stats[data["state"]] += 1
                    continue
                rows = db.execute(
                    """SELECT work,normalized,abstract FROM works WHERE doi=? COLLATE NOCASE
                                   AND doi_count=1 AND status IN ('indexed','accepted','journal')""",
                    (doi,),
                ).fetchall()
                if not rows:
                    stats["out_of_scope"] += 1
                    continue
                if (
                    len(rows) != 1
                    or not rows[0]["normalized"]
                    or rows[0]["normalized"] != norm(data["title"])
                ):
                    stats["conflict"] += 1
                    continue
                row = rows[0]
                if row["abstract"]:
                    stats["already_present"] += 1
                    continue
                if not OPENALEX.fullmatch(data["id"]) or not data["abstract"]:
                    raise ValueError("Invalid OpenAlex match")
                key = row["work"]
                db.execute("UPDATE works SET abstract=? WHERE work=?", (data["abstract"], key))
                db.execute(
                    "INSERT INTO supplements VALUES(?,?,?,?,?,?)",
                    (key, "openalex", data["id"], doi, meta["sha256"], meta["retrieved"]),
                )
                for repo in repos(data["abstract"]):
                    db.execute(
                        "INSERT OR IGNORE INTO links VALUES(?,?,?,?,?)",
                        ("openalex", key, repo, "mentioned", data["id"]),
                    )
                stats["attached"] += 1
        if expected:
            raise ValueError("Missing DOI in cached batch")
    return dict(stats)
