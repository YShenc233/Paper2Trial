"""Interpretable retrieval. Scores are screening heuristics, never acceptance odds."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
import time
import tomllib

from .sources import norm, web_url
from .programs import restrict

RELATION = {
    "listed": 7,
    "archive-author": 6,
    "mentioned": 2,
    "archive-other": 1,
    "graph-author": 6,
    "graph-community": 1,
    "search": 0,
}
# This is a review queue for a particular set of known licenses, not a legal
# determination. A new project may support additional licenses after review.
RECOGNIZED = {
    "MIT",
    "BSD-2-Clause",
    "BSD-3-Clause",
    "Apache-2.0",
    "ISC",
    "MPL-2.0",
    "GPL-2.0",
    "GPL-3.0",
    "LGPL-2.1",
    "LGPL-3.0",
    "AGPL-3.0",
    "Unlicense",
    "CC0-1.0",
    "BSD-3-Clause-Clear",
    "EPL-2.0",
    "GPL-3.0-only",
    "GPL-3.0-or-later",
}
STALE_SECONDS = 30 * 86400


@dataclass
class Task:
    title: str
    anchors: list[str]
    signals: list[str] = field(default_factory=list)
    methods: dict[str, list[str]] = field(default_factory=dict)
    penalties: list[str] = field(default_factory=list)
    block: list[str] = field(default_factory=list)
    input: str = ""
    target: str = ""
    unavailable: list[str] = field(default_factory=list)
    outcomes: list[str] = field(default_factory=list)
    context: str = ""
    language: str = "en"

    def __post_init__(self):
        for values in (self.anchors, self.signals, self.penalties, self.block, *self.methods.values()):
            if not isinstance(values, list) or not all(isinstance(x, str) and norm(x) for x in values):
                raise ValueError("Supply lists of non-empty strings")
        if not self.anchors or not self.title:
            raise ValueError("At least one task anchor and a title are required")
        if len(self.anchors) + len(self.signals) + sum(map(len, self.methods.values())) > 250:
            raise ValueError("Use at most 250 retrieval terms per task")

    @classmethod
    def read(cls, path: Path):
        with path.open("rb") as src:
            return cls(**tomllib.load(src))


@lru_cache(maxsize=2048)
def _term(t):
    return " " + norm(t) + " "


def _hits(text, keys):
    return [t for t in keys if _term(t) in text]


def _query(terms):
    tokens = sorted(set(norm(x) for x in terms if norm(x)))
    if not tokens:
        raise ValueError("Missing search terms")
    return "(" + " OR ".join('"' + t + '"' for t in tokens) + ")"


def match_query(task: Task):
    base = _query(task.anchors)
    candidates = [m for values in task.methods.values() for m in values]
    if task.signals and candidates:
        base = f"({base} OR ({_query(task.signals)} AND {_query(candidates)}))"
    return base


def candidates(db, task: Task, *, venues=(), years=(), include_secondary=False, limit=20000, works=None):
    if not 1 <= limit <= 1000000:
        raise ValueError("Candidate limit out of range")
    conditions = ["search MATCH ?"]
    args = [match_query(task)]
    statuses = ["accepted", "indexed", "journal"]
    if include_secondary:
        statuses.append("secondary")
    for name, values in (("status", statuses), ("venue", venues), ("year", years)):
        if values:
            conditions.append(name + " IN (" + ",".join("?" * len(values)) + ")")
            args.extend(values)
    restrict(conditions, args, works)
    args.append(limit)
    query = """SELECT w.*, bm25(search,6,2,1) AS distance FROM search
        JOIN works w ON search.rowid=w.rowid WHERE """ + " AND ".join(conditions)
    query += " ORDER BY distance, w.work LIMIT ?"
    return db.execute(query, args)


def classify(row, task):
    title = " " + row["normalized"] + " "
    context = " " + norm(row["keywords"] + " " + row["abstract"]) + " "
    text = title + context
    if _hits(text, task.block):
        return None
    anchors = _hits(text, task.anchors)
    signals = _hits(text, task.signals)
    methods = {k: hit for k, keys in task.methods.items() if (hit := _hits(text, keys))}
    if not anchors and not (signals and methods):
        return None
    direct = bool(anchors)
    excluded = _hits(text, task.penalties)
    # Explicit and bounded so a term list or popularity cannot dominate.
    base = 45 if _hits(title, task.anchors) else 32 if direct else 12
    signal = min(12, len(signals) * 4) + 4 * int(bool(_hits(title, task.signals)))
    named = any(_hits(title, terms) for terms in methods.values())
    method = min(15, 5 * len(methods)) + 4 * int(named)
    penalty = -min(36, 12 * len(excluded))
    parts = dict(problem=base, evidence=signal, technique=method, mismatch=penalty)
    return dict(
        lane="direct" if direct else "transfer",
        components=parts,
        anchors=anchors,
        signals=signals,
        methods=methods,
        penalties=excluded,
    )


def code_options(db, work, *, now=None):
    now = time.time() if now is None else now
    options = {}
    for link in db.execute(
        """
       SELECT l.repo,l.relation,l.evidence_url,r.checked,r.state,r.spdx,r.revision
       FROM links l LEFT JOIN repos r USING(repo) WHERE l.work=?
       ORDER BY l.repo, l.relation
    """,
        (work,),
    ):
        item = dict(link)
        item["evidence_url"] = web_url(item["evidence_url"])
        item["state"] = item["state"] or "unchecked"
        if item["checked"] and now - item["checked"] > STALE_SECONDS:
            item["state"] = "stale"
        item["recognized"] = bool(
            item["state"] == "available" and item["spdx"] in RECOGNIZED and item["revision"]
        )
        item["url"] = "https://github.com/" + item["repo"]
        item["points"] = RELATION[item["relation"]] + 9 * int(item["recognized"])
        if item["state"] in {"missing", "private", "empty", "archived", "redirect"}:
            item["points"] -= 25
        key = item["repo"].casefold()
        if key not in options or item["points"] > options[key]["points"]:
            options[key] = item
    return sorted(options.values(), key=lambda v: (-v["points"], v["repo"].casefold()))


def rank(
    db,
    task: Task,
    *,
    code="any",
    lane="both",
    limit=100,
    pool=20000,
    venues=(),
    years=(),
    include_secondary=False,
    per_method=0,
    works=None,
):
    if code not in {"any", "linked", "checked", "licensed"} or lane not in {"direct", "transfer", "both"}:
        raise ValueError("Unknown retrieval mode")
    if limit < 1 or per_method < 0:
        raise ValueError("Invalid limit")
    found = []
    examined = 0
    stream = candidates(
        db, task, venues=venues, years=years, limit=pool, include_secondary=include_secondary, works=works
    )
    for item in stream:
        examined += 1
        result = classify(item, task)
        if not result or (lane != "both" and result["lane"] != lane):
            continue
        options = code_options(db, item["work"])
        if code == "licensed":
            options = [x for x in options if x["recognized"]]
        elif code == "checked":
            options = [x for x in options if x["state"] == "available"]
        if code != "any" and (not options or item["doi_count"] > 1):
            continue
        best = options[0] if options else None
        result["components"]["code"] = max(0, best["points"]) if best else 0
        result["components"]["ambiguous"] = -25 if item["doi_count"] > 1 else 0
        result["score"] = sum(result["components"].values())
        result.update(
            {
                k: item[k]
                for k in ("work", "title", "venue", "year", "status", "doi", "evidence_count", "doi_count")
            }
        )
        result["link"] = web_url(item["link"]) or web_url(
            "https://doi.org/" + item["doi"] if item["doi"] else ""
        )
        result["abstract_available"] = bool(item["abstract"])
        result["repositories"] = options
        result["primary_method"] = max(
            result["methods"], key=lambda k: len(result["methods"][k]), default="context"
        )
        found.append(result)
    found.sort(key=lambda x: (-x["score"], -x["year"], x["work"]))
    counts, top = Counter(), []
    for rec in found:
        key = rec["primary_method"]
        if per_method and counts[key] >= per_method:
            continue
        counts[key] += 1
        top.append(rec)
        if len(top) >= limit:
            break
    return {
        "task": task.title,
        "params": {
            "code": code,
            "lane": lane,
            "pool": pool,
            "limit": limit,
            "venues": list(venues),
            "years": list(years),
            "per_method": per_method,
            "include_secondary": include_secondary,
        },
        "examined": examined,
        "pool_limit_reached": examined == pool,
        "eligible": len(found),
        "returned": len(top),
        "items": top,
    }
