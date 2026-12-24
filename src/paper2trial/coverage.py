"""Expose holes in collection, denominators, decision types and code availability."""

from __future__ import annotations

from collections import Counter
import time

from .rank import RECOGNIZED, STALE_SECONDS


def coverage(db, *, years=(), catalog=None):
    args = [int(time.time() - STALE_SECONDS), *sorted(RECOGNIZED)]
    known = ",".join("?" * len(RECOGNIZED))
    where = ""
    if years:
        where = "WHERE w.year IN (" + ",".join("?" * len(years)) + ")"
        args.extend(years)
    query = f"""
        WITH codes AS (
            SELECT l.work, max(r.state='available' AND r.checked>=?) AS live,
                max(r.state='available' AND length(r.revision)>=40 AND r.checked>=?
                    AND r.spdx IN ({known})) AS licensed
            FROM links l LEFT JOIN repos r USING(repo) GROUP BY l.work
        )
        SELECT w.venue,w.year,w.status,count(*) AS n, sum(length(w.abstract)>0) AS abstracts,
               sum(w.doi_count>1) AS ambiguous, count(c.work) AS linked,
               coalesce(sum(c.live),0) AS live, coalesce(sum(c.licensed),0) AS licensed
        FROM works w LEFT JOIN codes c ON w.work=c.work {where}
        GROUP BY w.venue,w.year,w.status
    """
    records = [dict(row) for row in db.execute(query, [args[0], *args])]
    cells = {}
    total = Counter()
    all_fields = (
        "public",
        "accepted",
        "journal",
        "indexed",
        "abstracts",
        "linked",
        "live",
        "licensed",
        "ambiguous",
        "secondary",
        "unverified",
        "preprint",
        "rejected",
        "withdrawn",
    )
    for item in records:
        key = (item["venue"], item["year"])
        count = cells.setdefault(key, Counter())
        stats = Counter({item["status"]: item["n"]})
        if item["status"] in ("accepted", "indexed", "journal"):
            stats["public"] = item["n"]
            stats.update({k: item[k] for k in ("abstracts", "ambiguous", "linked", "live", "licensed")})
        count.update(stats)
        total.update(stats)
    requested = set()
    if catalog:
        requested = {v for g in catalog.values() for v in g.values()}
        for venue in requested:
            for y in years:
                cells.setdefault((venue, y), Counter())
    rows = [
        dict(venue=venue, year=year, **{k: tally[k] for k in all_fields})
        for (venue, year), tally in sorted(cells.items())
    ]
    return {
        "totals": {k: total[k] for k in all_fields},
        "with_public": len({r["venue"] for r in rows if r["public"]}),
        "requested": len(requested),
        "empty_cells": sum(not r["public"] for r in rows),
        "cells": rows,
        "partitions": [dict(r) for r in db.execute("SELECT * FROM inputs ORDER BY part")],
        "note": "Venue-year-title groups, not counts of accepted main-track manuscripts. "
        "Cells without public records need inspection. Archives are not live license checks.",
    }
