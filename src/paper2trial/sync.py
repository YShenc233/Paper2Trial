"""An explicit finite refresh, with a manifest of successes, gaps and failures."""

from __future__ import annotations

from pathlib import Path
import re
import time

from . import annual, feeds, fetch, pmlr
from . import proceedings as society
from .streams import scope


def paperlists_index(session):
    url = "https://api.github.com/repos/papercopilot/paperlists/git/trees/main"
    r = session.get(url, params={"recursive": 1}, timeout=(15, 60))
    r.raise_for_status()
    data = r.json()
    if data.get("truncated") or not re.fullmatch("[a-f0-9]{40}", data["sha"]):
        raise ValueError("Cannot pin a complete Paper Copilot listing")
    available = {}
    for item in data["tree"]:
        m = re.fullmatch(r"([a-z0-9_]+)/\1(20\d\d)\.json", item["path"])
        if m:
            available[m[1], int(m[2])] = item["path"]
    return data["sha"], available


def sync(
    root: Path,
    years,
    *,
    release="",
    catalog=None,
    journals=False,
    proceedings=False,
    anthology="",
    robotics=False,
    programs=False,
    lists=False,
    archive=False,
    graph=False,
    venue_ids=(),
    names=(),
    refresh=False,
):
    """Caller controls when to update. No daemon, credentials or background scheduler."""
    data = root / "snapshots"
    catalog = catalog or scope()
    if not years or any(not 1900 <= y <= 2100 for y in years):
        raise ValueError("Supply a non-empty range of publication years")
    if not any(
        (release, journals, lists, archive, graph, venue_ids, proceedings, anthology, robotics, programs)
    ):
        raise ValueError("Choose one or more sources")
    items = []
    report = {"started": int(time.time()), "years": sorted(years), "results": items}
    manifest = root / "latest-sync.json"

    def record(tag, action):
        try:
            paths = action()
            files = [paths] if isinstance(paths, Path) else list(paths)
            items.append(
                {"part": tag, "state": "ready", "paths": [p.relative_to(root).as_posix() for p in files]}
            )
        except Exception as error:
            # No full exception text. Some client errors contain signed URLs.
            response = getattr(error, "response", None)
            items.append(
                {
                    "part": tag,
                    "state": "failed",
                    "error": type(error).__name__,
                    "http": getattr(response, "status_code", None),
                    "detail": str(error)[:180] if type(error) is ValueError else "",
                }
            )
        fetch.save_json(manifest, report)

    if release:
        record("dblp/" + release, lambda: fetch.dblp_snapshot(data, release))
    if archive:
        record("pwc", lambda: fetch.pwc_snapshot(data))
    if graph:
        record("codegraph", lambda: fetch.graph_snapshot(data))
    if lists:
        try:
            sha, index = paperlists_index(fetch.client())
        except Exception as error:
            items.append({"part": "copilot-index", "state": "failed", "error": type(error).__name__})
        else:
            report["paperlists_revision"] = sha
            for slug, label in catalog["copilot"].items():
                if names and label not in names:
                    continue
                for year in sorted(years, reverse=True):
                    tag = f"copilot/{slug}{year}"
                    if (slug, year) not in index:
                        items.append({"part": tag, "state": "not-listed"})
                        continue
                    record(tag, lambda: fetch.copilot_snapshot(data, slug, year, sha, refresh))
                    time.sleep(1)
    for venue_id in venue_ids:
        record("openreview/" + venue_id, lambda: feeds.openreview(data, venue_id, refresh=refresh))
    if proceedings:
        session = fetch.client()
        venues = catalog.get("pmlr", {})
        try:
            volumes = pmlr.catalog(venues, session)
        except Exception as error:
            items.append({"part": "pmlr-index", "state": "failed", "error": type(error).__name__})
        else:
            for slug, label in venues.items():
                if names and label not in names:
                    continue
                for year in sorted(years, reverse=True):
                    tag = f"pmlr/{slug}/{year}"
                    v = volumes.get((slug, year))
                    if not v:
                        items.append({"part": tag, "state": "not-listed"})
                        continue
                    record(
                        tag, lambda: pmlr.snapshot(data, slug, year, v, session=session, refresh=refresh)
                    )
                    time.sleep(1)
    if programs:
        session = fetch.client()
        conf = catalog.get("conf", {})
        for slug in sorted({key for key, _ in annual.PROGRAMS} & set(conf)):
            if names and conf[slug] not in names:
                continue
            for year in sorted(years, reverse=True):
                tag = f"programs/{slug}/{year}"
                if (slug, year) not in annual.PROGRAMS:
                    items.append({"part": tag, "state": "not-listed"})
                    continue
                record(tag, lambda: annual.snapshot(data, slug, year, session=session, refresh=refresh))
    if anthology or robotics:
        session = fetch.client()
        conf = catalog.get("conf", {})
        selected = {k for k, v in conf.items() if not names or v in names}
        if robotics and "rss" in selected:
            for year in sorted(years, reverse=True):
                tag = f"proceedings/rss/{year}"
                if year not in society.RSS_VOLUMES:
                    items.append({"part": tag, "state": "not-listed"})
                    continue
                record(tag, lambda: society.snapshot(data, "rss", year, session=session, refresh=refresh))
                time.sleep(1)
        targets = selected & society.ANTHOLOGY
        if anthology and targets:
            try:
                revision, available = society.catalog(anthology, session)
            except Exception as error:
                items.append({"part": "anthology-index", "state": "failed", "error": type(error).__name__})
            else:
                report["anthology_revision"] = revision
                for slug in sorted(targets):
                    for year in sorted(years, reverse=True):
                        tag = f"proceedings/{slug}/{year}"
                        series = society.SPECIAL.get((year, slug), slug)
                        if slug == "lrec" and year == 2024:
                            items.append({"part": tag, "state": "joint", "under": "COLING"})
                            continue
                        if year < 2022 or (available is not None and (series, year) not in available):
                            items.append({"part": tag, "state": "not-listed"})
                            continue
                        record(
                            tag,
                            lambda: society.snapshot(
                                data, slug, year, session=session, revision=revision, refresh=refresh
                            ),
                        )
                        time.sleep(1)
    if journals:
        s = fetch.client()
        for year in sorted(years, reverse=True):
            for issn, name in catalog["issn"].items():
                if names and name not in names:
                    continue
                record(
                    f"crossref/{issn}/{year}",
                    lambda: feeds.crossref(data, issn, year, rows=1000, refresh=refresh, session=s),
                )
    report["finished"] = int(time.time())
    report["errors"] = sum(x["state"] == "failed" for x in items)
    fetch.save_json(manifest, report)
    return report
