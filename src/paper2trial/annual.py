"""Audited annual programs for recent years not covered by the bulk feeds.

Use only the reviewed HTML and JSON formats. Check the venue, identifiers and
track sizes before committing. Never request a URL extracted from the HTML.
"""

from __future__ import annotations

from collections import Counter
import gzip
from html import unescape
import hashlib
import json
import re

from . import program_tracks, program_volumes
from .feeds import _partition
from .sources import Record, norm


PROGRAMS = {
    **{(slug, 2026): program_volumes.API for slug in program_volumes.VOLUMES},
    **{(slug, 2026): url for slug, url in program_tracks.PAGES.items()},
    ("icassp", 2026): "https://cmsworkshops.com/ICASSP2026/papers/accepted_papers.php",
    ("bmvc", 2026): "https://bmvc2026.bmva.org/proceedings/",
    ("recsys", 2026): "https://recsys.acm.org/recsys26/contributions/",
}
# Expected section sizes are page checks, not estimates of all conference papers.
TRACKS = {
    "icassp": {"accepted list": 4589},
    "bmvc": {"proceedings": 405},
    "recsys": {
        "Long": 65,
        "Short": 29,
        "Past, Present, Future": 13,
        "Reproducibility": 4,
        "Resource": 7,
        "Industry": 83,
        "Research & Practice Notes": 34,
        "Demo": 18,
        "Doctoral Symposium": 10,
    },
}
LABELS = ("RES", "RES", "PPF", "REPR", "RSC", "IND", "RPN", "DEMO", "DS")
DOI = r"10\.1145/3773078\.[0-9]{7}"
BMVA = "https://www.bmva.org/bmvc/2026/proceedings/papers/paper_{:05d}.html"
LIMIT = 8_000_000


def _text(fragment):
    # Tolerate mathematical inequalities. Strip tags before decoding entities.
    return " ".join(unescape(re.sub(r"</?[a-zA-Z][^<>]*>", " ", fragment)).split())


def _table(s, slug):
    if slug == "icassp":
        expected = "IEEE ICASSP 2026"
        header = "Paper Number Paper Title"
    else:
        expected = "British Machine Vision Conference 2026: Proceedings"
        header = "ID Paper"
    titles = re.findall(r"<title>(.*?)</title>", s)
    tables = re.findall(r"<table\b([^>]*)>(.*?)</table>", s)
    if len(titles) != 1 or expected not in titles[0] or len(tables) != 1:
        raise ValueError("Unexpected conference page")
    attrs, body = tables[0]
    if slug == "icassp" and 'id="acceptedPapers"' not in attrs:
        raise ValueError("Missing accepted paper list")
    rows = re.findall(r"<tr>(.*?)</tr>", body)
    if not rows or _text(rows[0]) != header or body.count("<tr") != len(rows):
        raise ValueError("Unexpected program table")
    for row in rows[1:]:
        pair = re.fullmatch(r"\s*<td>([1-9][0-9]{0,6})</td>\s*<td>(.*?)</td>\s*", row)
        if not pair or row.count("<td>") != 2:
            raise ValueError("Expected a paper number and title")
        number, text = pair.groups()
        if slug == "bmvc":
            titles = re.findall(r"<strong>(.*?)</strong>", text)
            links = re.findall(r'href="([^"]*)"', text)
            if len(titles) != 1 or links != [BMVA.format(int(number))]:
                raise ValueError("Unexpected BMVC page or number")
            text = titles[0]
        yield dict(id=number, doi="", title=_text(text), track=next(iter(TRACKS[slug])), abstract="")


def _recsys(s):
    blocks = re.findall(
        r"<p>List of all ([^<>]+?) papers accepted for RecSys 2026 \(in alphabetical order\)\.</p> "
        r'<ul class="accordion fixed" id="accordion-([0-9]+)">(.*?)</ul>',
        s,
    )
    if len(blocks) != len(TRACKS["recsys"]) or len(blocks) != s.count('<ul class="accordion fixed"'):
        raise ValueError("Missing RecSys tracks")
    slide = 0
    for i, (heading, section, block) in enumerate(blocks, 1):
        track = _text(heading)
        if track != tuple(TRACKS["recsys"])[i - 1] or section != str(i):
            raise ValueError("Unexpected RecSys track order")
        rows = re.findall(r"<li>(.*?)</li>", block)
        if block.count("<li") != len(rows):
            raise ValueError("Incomplete RecSys list")
        for row in rows:
            slide += 1
            match = re.fullmatch(
                rf'\s*<a rel="#accordion-{i}-slide-{slide}">'
                rf"<span class=paper-type title='[^<>]*'>{LABELS[i - 1]}</span>(.+?)<br /> "
                r"<em>by .*?</em></a></p> <div [^<>]*> (.*?)"
                rf'<a [^<>]*href="https://doi.org/({DOI})" [^<>]*>[^<>]+</a> </p> </div>\s*',
                row,
            )
            if not match or row.count('href="https://doi.org/') != 1:
                raise ValueError(f"Review RecSys section {i} slide {slide}")
            title, abstract, doi = match.groups()
            yield dict(id=str(slide), doi=doi, title=_text(title), track=track, abstract=_text(abstract))


def _title(row):
    # Two versions of the same RecSys title share a DOI. Use the publisher's
    # wording for identity, preserving both spellings in the snapshot.
    # https://api.crossref.org/works/10.1145/3773078.3831839
    if row["doi"] == "10.1145/3773078.3831839":
        return row["title"].replace("$sigma$", "σ").replace("Tweedie Likelihood", "Tweedie Objective")
    return row["title"]


def _checked(rows, slug):
    seen = set()
    sizes = Counter()
    digest = None
    by_doi, by_title = {}, {}
    for item in rows:
        number = item["id"]
        pattern = r"[1-9][0-9]{0,6}"
        if number in seen or not re.fullmatch(pattern, number) or not norm(item["title"]):
            raise ValueError("Duplicate or invalid program entry")
        if digest is None:
            digest = item["page_sha256"]
        if not re.fullmatch("[a-f0-9]{64}", digest) or item["page_sha256"] != digest:
            raise ValueError("Inconsistent program provenance")
        if set(item) != {"id", "title", "track", "abstract", "page_sha256", "doi"}:
            raise ValueError("Unexpected fields in program entry")
        doi = item["doi"]
        if slug == "recsys":
            title = norm(_title(item))
            if number != str(len(seen) + 1) or not re.fullmatch(DOI, doi):
                raise ValueError("Invalid RecSys slide or DOI")
            identity = (title, item["track"])
            if by_doi.setdefault(doi, identity) != identity or by_title.setdefault(title, doi) != doi:
                raise ValueError("Review RecSys DOI, title or track conflict")
        elif doi or item["abstract"]:
            raise ValueError("Unexpected program enrichment")
        sizes[item["track"]] += 1
        seen.add(number)
    if sizes != TRACKS[slug]:
        raise ValueError("Changed program size or track. Review the page before updating counts")
    return rows


def venues(catalog):
    """ACML has a PMLR volume key. Honor custom venue selections in both readers."""
    conf = catalog.get("conf", {}).copy()
    if "ACML" in catalog.get("pmlr", {}):
        conf.setdefault("acml", catalog["pmlr"]["ACML"])
    return conf


def parse(buf, slug, year):
    if slug in program_volumes.VOLUMES:
        raise ValueError("Crossref volumes need the complete paginated response")
    if (slug, year) not in PROGRAMS:
        raise ValueError("Unknown annual program")
    if slug in program_tracks.PAGES:
        return program_tracks.parse(buf, slug)
    text = re.sub(r"<!--.*?-->", "", buf.decode("utf-8"), flags=re.S)
    s = re.sub(r"\s+", " ", text)
    if "</html>" not in s.lower():
        raise ValueError("Truncated HTML")
    rows = _recsys(s) if slug == "recsys" else _table(s, slug)
    digest = hashlib.sha256(buf).hexdigest()
    return _checked([dict(r, page_sha256=digest) for r in rows], slug)


def snapshot(folder, slug, year, *, session, refresh=False):
    url = PROGRAMS.get((slug, year))
    if not url:
        raise ValueError("Unknown annual program")

    if slug in program_volumes.VOLUMES:
        return program_volumes.snapshot(folder, slug, session, refresh)

    def page():
        with session.get(url, stream=True, allow_redirects=False, timeout=(15, 60)) as resp:
            resp.raise_for_status()
            if resp.status_code != 200 or resp.url != url:
                raise ValueError("Unexpected program response")
            b = bytearray()
            cap = 16_000_000 if slug == "mm" else LIMIT
            for chunk in resp.iter_content(65536):
                if len(b) + len(chunk) > cap:
                    raise ValueError("Oversized program")
                b.extend(chunk)
            if (
                not resp.headers.get("Content-Encoding")
                and "Content-Length" in resp.headers
                and len(b) != int(resp.headers["Content-Length"])
            ):
                raise ValueError("Short program transfer")
        rows = parse(b, slug, year)
        yield len(rows), rows

    return _partition(
        folder / "programs" / f"{slug}_{year}.jsonl.gz", dict(url=url, schema=1), page(), refresh=refresh
    )


def records(path, slug, venue, year):
    url = PROGRAMS[slug, year]
    with gzip.open(path, "rt", encoding="utf8") as f:
        rows = [json.loads(line) for line in f]
    if slug in program_volumes.VOLUMES:
        yield from program_volumes.records(rows, slug, venue)
        return
    if slug in program_tracks.PAGES:
        yield from program_tracks.records(rows, slug, venue)
        return
    for row in _checked(rows, slug):
        track = row["track"]
        number = row["id"]
        doi = row["doi"]
        link = url
        if doi:
            link = "https://doi.org/" + doi
        if slug == "bmvc":
            link = BMVA.format(int(number))
        status = "secondary" if slug == "recsys" and track not in {"Long", "Short"} else "accepted"
        yield Record(
            "program",
            f"{slug}/{year}/{number}",
            venue,
            year,
            _title(row),
            status,
            link,
            abstract=row["abstract"],
            doi=doi,
            detail=track if _title(row) == row["title"] else track + " | listed as " + row["title"],
        )


def partitions(folder, years, conf):
    for slug, year in sorted(PROGRAMS):
        path = folder / "programs" / f"{slug}_{year}.jsonl.gz"
        if slug in conf and year in years and path.is_file():
            yield f"programs/{slug}/{year}", path, records(path, slug, conf[slug], year)
