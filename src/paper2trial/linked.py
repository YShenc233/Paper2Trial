"""Plan deltas for code checks on indexed project links. Never execute retrieved code."""

from __future__ import annotations

from collections import defaultdict
from copy import deepcopy

from . import trace
from .repositories import _slug
from .trials import digest
from .triage import _revision


def plan(rows, previous):
    """Reuse an old project only for identical paper identities in its prior scope.

    A new paper linked to a familiar project forces a fresh check of the
    entire project. A changed or newly ambiguous project key does too.
    Unscanned and incomplete roots with no pinned evidence are never inherited.
    """
    papers = trace.prepare(rows)
    current = {p["work"]: p for p in papers}
    names = {}
    targets = defaultdict(set)
    for row in rows:
        work = row["work"]
        if work not in current:
            continue
        for link in row.get("repositories", []):
            name = _slug(link["repo"])
            key = name.casefold()
            targets[key].add(work)
            names.setdefault(key, name)
    selected = {}
    history = []
    attempted = set()
    for report in previous:
        source = digest(report)
        history.append(source)
        if report.get("complete") or not report.get("errors"):
            attempted.update(
                _slug(item["repo"]).casefold() for item in report["checked"] if item.get("repo")
            )
        old = {p["work"]: p for p in report["papers"]}
        if len(old) != len(report["papers"]):
            raise ValueError("Repeated prior paper")
        same = {w for w, p in old.items() if current.get(w) == p}
        for row in report["checked"]:
            if row["state"] != "scanned":
                continue
            key = _slug(row["repo"]).casefold()
            if key not in targets or not targets[key].issubset(same):
                continue
            if "inherited_from" in row and not targets[key].issubset(row.get("verified_targets", [])):
                continue
            _revision(row["revision"])
            _slug(row["project"])
            if type(row["checked"]) is not int or row["checked"] <= 0:
                raise ValueError("Missing check date")
            hits = [h["work"] for h in row["hits"]]
            if len(set(hits)) != len(hits) or not set(hits) <= old.keys():
                raise ValueError("Prior hits do not belong to the source report")
            if key in selected and selected[key]["checked"] >= row["checked"]:
                continue
            copied = deepcopy(row)
            copied["hits"] = [h for h in copied["hits"] if h["work"] in same]
            copied["inherited_from"] = source
            copied["verified_targets"] = sorted(targets[key])
            selected[key] = copied
    # Do not let a prefix of unavailable projects starve the next page.
    fresh = [names[k] for k in sorted(names.keys() - selected.keys(), key=lambda k: (k in attempted, k))]
    inherited = [selected[k] for k in sorted(selected)]
    totals = dict(linked=len(names), pinned=len(inherited), pending=len(fresh))
    assert totals["linked"] == totals["pinned"] + totals["pending"]
    return dict(papers=papers, history=history, inherited=inherited, pending=fresh, totals=totals)


def collect(rows, previous, *, limit, session, progress=None, delay=1.05):
    """The limit applies only to new public repository roots."""
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("Use a limit of 1 to 500 new roots")
    todo = plan(rows, previous)
    fresh = todo["pending"]
    totals = todo["totals"]
    if not totals["linked"]:
        raise ValueError("No indexed project links in this scope")

    def combine(latest):
        checked = todo["inherited"] + latest["checked"]
        complete = bool(latest["complete"] and len(checked) == totals["linked"])
        return dict(
            queries=[],
            limit=limit,
            found=totals["linked"],
            planned=totals["linked"],
            papers=todo["papers"],
            checked=checked,
            errors=latest["errors"],
            complete=complete,
            reuse=dict(
                **totals,
                source_reports=todo["history"],
                requested=min(len(fresh), limit),
                attempted_scope=fresh[:limit],
                deferred=fresh[limit:],
            ),
        )

    if not fresh:
        return combine(dict(checked=[], errors=[], complete=True))

    def update(report):
        if progress:
            progress(combine(report))

    result = trace.trace(
        rows, repos=fresh[:limit], limit=limit, session=session, progress=update, delay=delay
    )
    return combine(result)
