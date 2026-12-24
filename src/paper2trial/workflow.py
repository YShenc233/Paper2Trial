"""One finite run over a local index, with optional live code metadata checks."""

from __future__ import annotations

import json
import time
import tomllib
from pathlib import Path

from .coverage import coverage
from .fetch import save_json
from .rank import Task, rank
from .reviewer import packet
from .trials import digest
from .views import export_coverage, export_search


def scout(
    db,
    home: Path,
    config: Path,
    target: Path,
    *,
    lang="en",
    semantic=False,
    online=False,
    token=None,
    catalog=None,
    previous=None,
):
    if target.exists() and any(target.iterdir()):
        raise ValueError("Use a fresh report directory. Existing review decisions are preserved.")
    raw = tomllib.loads(config.read_text(encoding="utf8"))
    base = config.resolve().parent
    taskfile = (base / raw["task"]).resolve()
    if base not in taskfile.parents:
        raise ValueError("Task profile must live within the scout profile directory")
    task = Task.read(taskfile)
    years = raw["years"]
    n = raw.get("limit", 100)
    if not years or not all(type(y) is int and 1900 <= y <= 2100 for y in years):
        raise ValueError("List each year in the scout profile")
    if not 1 <= n <= 2000 or not 1 <= raw.get("audit_limit", 10) <= 100:
        raise ValueError("Set a bounded search and audit budget")
    if not db.execute("SELECT 1 FROM works LIMIT 1").fetchone():
        raise ValueError("Index a bibliography before scouting")
    manifest = {
        "settings": raw,
        "semantic": semantic,
        "live_audit": online,
        "started": int(time.time()),
        "task_sha256": digest(taskfile.read_text(encoding="utf8")),
        "partitions": dict(db.execute("SELECT part,digest FROM inputs")),
    }
    direct = rank(db, task, lane="direct", years=years, limit=n)

    def leads(code):
        if semantic:
            from .semantic import hybrid

            return hybrid(
                db,
                home,
                task,
                raw["questions"],
                code=code,
                limit=n,
                years=years,
                per_question=raw.get("per_question", 0),
                pool=raw.get("pool", 250),
            )
        return rank(db, task, code=code, limit=n, years=years)

    candidates = leads("linked")
    if online:
        from .repositories import audit, github

        repos = [r["repo"] for item in candidates["items"] for r in item["repositories"][:2]]
        checked = audit(db, repos, session=github(token), max_repos=raw.get("audit_limit", 10))
        save_json(target / "audit.json", checked)
        manifest["audit_failures"] = len(checked["failed"])
        candidates = leads("linked")
        direct = rank(db, task, lane="direct", years=years, limit=n)
    licensed = leads("licensed")
    result = coverage(db, years=years, catalog=catalog)
    export_coverage(result, target, lang=lang)
    for label, report in (("direct", direct), ("candidates", candidates), ("licensed", licensed)):
        export_search(report, target / label, lang=lang)
        manifest[label] = len(report["items"])
    selected = []
    seen = set()
    streams = [direct["items"], licensed["items"], candidates["items"]]
    for i in range(max(map(len, streams), default=0)):
        for group in streams:
            if i >= len(group):
                continue
            paper = group[i]
            if paper["work"] not in seen and paper["doi_count"] <= 1:
                seen.add(paper["work"])
                selected.append(paper)
    manifest["packet"] = packet(
        db, task, {"items": selected}, target / "review", raw.get("review_count", 15)
    )
    if previous:
        before = json.loads((previous / "candidates" / "papers.json").read_text(encoding="utf8"))
        old = {x["work"] for x in before["items"]}
        current = {x["work"] for x in candidates["items"]}
        save_json(
            target / "changes.json",
            {
                "entered_shortlist": sorted(current - old),
                "left_shortlist": sorted(old - current),
                "retained": len(old & current),
                "scope": "Ranked shortlist changes, not publication counts",
            },
        )
    manifest["finished"] = int(time.time())
    save_json(target / "run.json", manifest)
    return {
        "direct": manifest["direct"],
        "linked": manifest["candidates"],
        "licensed": manifest["licensed"],
        "review": manifest["packet"]["selected"],
        "errors": manifest.get("audit_failures", 0),
    }
