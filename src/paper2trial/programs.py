"""Reconcile the official KDD program with the bibliography, keeping disagreements.

Only structured titles, tracks and DOI metadata are retained. Website scripts
are never executed. Separate this public roster from manuscript decisions.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import time

import requests

from .feeds import _partition
from .fetch import checksum, save_json
from .sources import clean, norm
from .trials import digest

SOURCES = {
    2022: {"program": "https://kdd.org/kdd2022/toc.html"},
    2023: {
        "research": "https://kdd.org/kdd2023/research-track-papers/index.html",
        "applied": "https://kdd.org/kdd2023/ads-track-papers/index.html",
    },
    2024: {
        "research": "https://www.kdd.org/kdd2024/research-track-papers/",
        "applied": "https://www.kdd.org/kdd2024/applied-data-science-track-papers/",
    },
    2025: {
        "research": "https://www.kdd.org/kdd2025/research-track-papers-2/",
        "applied": "https://www.kdd.org/kdd2025/applied-data-science-ads-track-papers-2/",
        "datasets": "https://www.kdd.org/kdd2025/datasets-and-benchmarks-track-papers-2/",
    },
    2026: {"program": "https://kdd2026.kdd.org/papers/"},
}
TRACKS = {"rtp": "research", "ais": "science", "ads": "applied", "dtb": "datasets", "bsi": "blue sky"}
HEADINGS = {
    "Research Track Full Papers": "research",
    "ADS Track Papers": "applied",
    "Health Day Papers": "health",
    "Tutorial Overviews": "tutorial",
    "Workshop Summaries": "workshop",
    "Keynote Talks": "keynote",
}
DOI = re.compile(r"10\.1145/\d+\.\d+", re.I)


def record(year, track, title, link="", cycle=None):
    identifier = DOI.search(link)
    title = clean(title)
    if not title or not track or (link and not identifier):
        raise ValueError("Unrecognized KDD program row")
    return dict(
        venue="KDD",
        year=year,
        track=track,
        title=title,
        doi=identifier[0].casefold() if identifier else "",
        cycle=cycle,
    )


class _Titles(HTMLParser):
    """2022 sections, 2023 headings, 2024–25 alternating table rows."""

    def __init__(self, year, track):
        super().__init__(convert_charrefs=True)
        self.year = year
        self.track = track
        self.active = ""
        self.rows = []
        self.author = False

    def handle_starttag(self, tag, attrs):
        targets = {2022: ("h2", "h3"), 2023: ("h5",), 2024: ("tr",), 2025: ("tr",)}
        if tag in targets[self.year]:
            self.active = tag
            self.parts = []
            self.url = ""
            self.bold = False
        elif self.active == "h3" and tag == "a":
            self.url = dict(attrs).get("href", "")
        elif self.active == "tr" and tag == "strong":
            self.bold = True

    def handle_data(self, data):
        if self.active:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag != self.active:
            return
        text = clean("".join(self.parts))
        self.active = ""
        if tag == "h2":
            self.track = HEADINGS.get(text.removeprefix("SESSION: ").strip())
            return
        if tag == "tr":
            self.author = not self.author
            if not self.author:
                return
            if not self.bold:
                raise ValueError("Title row structure changed")
        if self.year == 2025:
            text, sep, self.url = text.rpartition("DOI:")
            if not sep or not self.url:
                raise ValueError("Expected a DOI after the title")
        if tag == "h3" and not self.url:
            raise ValueError("Missing program DOI")
        self.rows.append(record(self.year, self.track, text, self.url))


def parse(year, track, html):
    if year == 2026:
        rows = []
        cycles = set()
        for item in re.finditer(r"const\s+cycle([12])Papers\s*=\s*\[", html):
            cycle = int(item[1])
            if cycle in cycles:
                raise ValueError("Duplicate program payload")
            cycles.add(cycle)
            content, _ = json.JSONDecoder().raw_decode(html[item.end() - 1 :])
            for each in content:
                if not each["url"]:
                    raise ValueError("Missing program DOI")
                rows.append(record(year, TRACKS[each["track"]], each["title"], each["url"], cycle))
        if cycles != {1, 2}:
            raise ValueError("Expected both KDD cycles")
    else:
        parser = _Titles(year, track)
        parser.feed(html)
        parser.close()
        if parser.active or parser.author:
            raise ValueError("Incomplete program fragment")
        rows = parser.rows
    if not rows:
        raise ValueError("Program missing, inspect provider format")
    return rows


def fetch(folder, year, track, url, session, refresh):
    def page():
        r = session.get(
            url, timeout=(10, 45), headers={"User-Agent": "Paper2Trial (bibliographic metadata)"}
        )
        if r.status_code != 200 or not r.url.startswith("https://") or len(r.content) > 15_000_000:
            raise ValueError(f"Unexpected program response for {year} {track}, HTTP {r.status_code}")
        rows = parse(year, track, r.content.decode("utf-8-sig"))
        if len(rows) < 30:
            raise ValueError("Unexpectedly short program")
        yield len(rows), [dict(item, id=str(i)) for i, item in enumerate(rows)]

    target = folder / "programs" / f"kdd-{year}-{track}.jsonl.gz"
    return _partition(
        target, {"url": url, "year": year, "version": 2 if year == 2025 else 1}, page(), refresh=refresh
    )


def reconcile(db, entries):
    """Exact DOI with title corroboration, or a unique title within the same year."""
    by_doi = defaultdict(list)
    by_name = defaultdict(list)
    grouped = defaultdict(list)
    years = {r["year"] for r in entries}
    for row in db.execute("""SELECT work,year,normalized,doi,doi_count FROM works
                              WHERE venue='KDD' AND status IN ('indexed','accepted')"""):
        if row["year"] in years:
            by_name[(row["year"], row["normalized"])].append(row)
            if row["doi"]:
                by_doi[(row["year"], row["doi"])].append(row)
    for row in entries:
        grouped[(row["year"], row["doi"] or norm(row["title"]))].append(row)
    items = []
    for key, source in sorted(grouped.items()):
        first = source[0]
        title = norm(first["title"])
        status = "matched"
        work = None
        candidates = (by_doi if first["doi"] else by_name).get(key, [])
        if len({(r["track"], norm(r["title"]), r["cycle"]) for r in source}) > 1:
            status = "program conflict"
        elif not candidates:
            status = "missing"
        elif len(candidates) != 1 or candidates[0]["doi_count"] > 1 or not title:
            status = "ambiguous"
        elif candidates[0]["normalized"] != title:
            status = "title conflict"
        else:
            work = candidates[0]["work"]
        items.append({**first, "state": status, "work": work, "rows": len(source)})
    assigned = Counter(v["work"] for v in items if v["work"])
    for row in items:
        if row["work"] and assigned[row["work"]] > 1:
            row.update(state="ambiguous", work=None)
    summary = []
    for year in sorted(years):
        for track in sorted({x["track"] for x in items if x["year"] == year}):
            subset = [v for v in items if v["year"] == year and v["track"] == track]
            summary.append(
                dict(
                    year=year,
                    track=track,
                    rows=sum(v["rows"] for v in subset),
                    unique=len(subset),
                    matched=sum(v["state"] == "matched" for v in subset),
                    issues=dict(Counter(v["state"] for v in subset if v["state"] != "matched")),
                )
            )
    assigned = {r["work"] for r in items if r["work"]}
    unmatched = sorted(
        row["work"] for group in by_name.values() for row in group if row["work"] not in assigned
    )
    return dict(venue="KDD", summary=summary, items=items, unmatched_in_library=unmatched)


def kdd(db, folder: Path, years, target: Path, *, refresh=False, session=None, delay=1.3):
    import gzip

    if target.exists() and any(target.iterdir()):
        raise ValueError("Choose a new program report directory")
    if not set(years) or not set(years) <= SOURCES.keys():
        raise ValueError("KDD parser supports 2022 to 2026")
    session = session or requests.Session()
    entries = []
    sources = []
    for y in years:
        for name, url in SOURCES[y].items():
            if entries and delay:
                time.sleep(delay)
            file = fetch(folder, y, name, url, session, refresh)
            meta = json.loads(file.with_name(file.name + ".receipt.json").read_text(encoding="utf8"))
            if checksum(file) != meta["sha256"]:
                raise ValueError("Program digest failed")
            sources.append(meta)
            with gzip.open(file, "rt", encoding="utf8") as fh:
                for line in fh:
                    row = json.loads(line)
                    row.pop("id")
                    entries.append(dict(row, source=url))
    report = reconcile(db, entries)
    report.update(sources=sources, partitions=dict(db.execute("SELECT part,digest FROM inputs")))
    report["pin"] = digest(report)
    save_json(target / "program.json", report)
    lines = [
        "# KDD program",
        "",
        "Missing entries and conflicting titles are not counted as verified matches.",
        "Coverage is limited to the tracks and source pages listed below.",
        "",
        "|Year|Track|Listed|Unique|Matched|",
        "|--:|---|--:|--:|--:|",
    ]
    for x in report["summary"]:
        lines.append("|{year}|{track}|{rows}|{unique}|{matched}|".format(**x))
    lines += ["", "## Sources", ""] + [
        f"- [{m['query']['year']} program]({m['query']['url']})" for m in sources
    ]
    (target / "program.md").write_text("\n".join(lines) + "\n", encoding="utf8")
    return dict(
        rows=len(entries),
        unique=len(report["items"]),
        matched=sum(v["state"] == "matched" for v in report["items"]),
        pin=report["pin"],
    )


def cohort(db, path: Path, tracks):
    """Limit research questions to reviewed tracks. Missing rows stay outside."""
    raw = json.loads(path.read_text(encoding="utf8"))
    fingerprint = raw.pop("pin")
    if digest(raw) != fingerprint or raw["partitions"] != dict(
        db.execute("SELECT part,digest FROM inputs")
    ):
        raise ValueError(
            "Stale or changed program. Reconcile the cached program against the current index."
        )
    if not tracks or not set(tracks) <= {r["track"] for r in raw["summary"]}:
        raise ValueError("Specify one or more tracks from the program report")
    keep = {r["work"] for r in raw["items"] if r["state"] == "matched" and r["track"] in tracks}
    if not keep:
        raise ValueError("No matching program entries")
    return keep


def restrict(conditions, params, works):
    """Filter before truncation, even for tracks larger than SQLite's variable limit."""
    if works is not None:
        conditions.append("w.work IN (SELECT value FROM json_each(?))")
        params.append(json.dumps(sorted(works)))
