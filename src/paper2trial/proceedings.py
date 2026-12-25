"""Official conference proceedings. Never follow links from a downloaded document."""

from __future__ import annotations
import gzip
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
from xml.etree import ElementTree

from .feeds import _partition
from .sources import NON_ARTICLE, Record, clean, norm

ANTHOLOGY = {"acl", "emnlp", "naacl", "eacl", "coling", "lrec"}
SPECIAL = {(2024, "coling"): "lrec"}
RSS_VOLUMES = {2022: "XVIII", 2023: "XIX", 2024: "XX", 2025: "XXI", 2026: "XXII"}
COMMIT = re.compile("[a-f0-9]{40}")
CACHE = re.compile(r"([a-z]+)_(20\d\d)\.jsonl\.gz")
RSS_ENTRY = re.compile(r'<a\s+href="(p\d{3,4}\.html)"[^>]*>(.*?)</a>', re.S | re.I)


def catalog(revision, session):
    """Resolve master once. A full commit can also be used offline with cached volumes."""
    if COMMIT.fullmatch(revision):
        return revision, None
    if revision != "master":
        raise ValueError("Use a 40-character lower-case commit SHA or master")
    api = "https://api.github.com/repos/acl-org/acl-anthology/"
    r = session.get(api + "commits/master", timeout=(15, 60))
    r.raise_for_status()
    doc = r.json()
    pin = doc["sha"]
    tree = doc["commit"]["tree"]["sha"]
    if not COMMIT.fullmatch(pin) or not COMMIT.fullmatch(tree):
        raise ValueError("Cannot identify collection revision")
    r = session.get(api + "git/trees/" + tree, params={"recursive": 1}, timeout=(15, 60))
    r.raise_for_status()
    listing = r.json()
    if listing.get("truncated") is not False or listing["sha"] != tree:
        raise ValueError("Incomplete or changed collection listing")
    available = set()
    for item in listing["tree"]:
        m = re.fullmatch(r"data/xml/(20\d\d)\.([a-z]+)\.xml", item["path"])
        if m and item.get("type") == "blob":
            available.add((m[2], int(m[1])))
    if not available:
        raise ValueError("Collection layout unknown")
    return pin, available


def _text(elem):
    if elem is None:
        return ""
    return " ".join("".join(elem.itertext()).split())


def anthology(data, slug, year):
    """Admit main proceedings only, including nested fixed-case markup."""
    if slug not in ANTHOLOGY:
        raise ValueError("Unsupported anthology stream")
    if slug == "lrec" and year == 2024:
        raise ValueError("Use the joint 2024 collection under COLING")
    name = f"{year}.{SPECIAL.get((year, slug), slug)}"
    try:
        xml = data.decode("utf-8-sig")
        if re.search(r"<!DOCTYPE|<!ENTITY", xml, re.I) or "\x00" in xml:
            raise ValueError("External declarations are not accepted")
        root = ElementTree.fromstring(xml)
    except (UnicodeError, ElementTree.ParseError) as exc:
        raise ValueError("Malformed collection") from exc
    if root.tag != "collection" or root.get("id") != name:
        raise ValueError("Collection identity mismatch")
    seen = set()
    for volume in root.findall("volume"):
        key = volume.get("id")
        if key not in {"long", "short", "main"} and not (
            key == "1" and (slug == "lrec" or (slug == "coling" and year == 2022))
        ):
            continue
        if volume.findtext("meta/year") != str(year):
            raise ValueError("Unexpected proceedings year")
        book = _text(volume.find("meta/booktitle"))
        if not book or re.search(
            r"\b(industry|workshop|workshops|demonstrations|tutorials|findings)\b", book, re.I
        ):
            raise ValueError("Review anthology track manually")
        for paper in volume.findall("paper"):
            pid = paper.get("id", "")
            if pid == "0" or paper.get("type") == "frontmatter":
                continue
            if not re.fullmatch(r"[1-9]\d*", pid):
                raise ValueError("Invalid paper identifier")
            ref = f"{name}-{key}.{pid}"
            title = _text(paper.find("title"))
            if not norm(title) or ref in seen:
                raise ValueError("Missing title or duplicate ID")
            seen.add(ref)
            status = "indexed"
            if NON_ARTICLE.search(title) or paper.get("type", "") not in {"", "paper"}:
                status = "secondary"
            if (
                paper.find("retraction") is not None
                or paper.find("withdrawal") is not None
                or re.search(r"\b(withdrawn|retracted)\b", title, re.I)
            ):
                status = "withdrawn"
            yield dict(
                id=ref,
                title=title,
                abstract=_text(paper.find("abstract")),
                doi=_text(paper.find("doi")),
                status=status,
                detail=book,
                link=f"https://aclanthology.org/{ref}/",
            )
    if not seen:
        raise ValueError("No known main volume found")


def rss(data, year):
    """Read the Robotics: Science and Systems online proceedings book."""
    title = "Robotics: Science and Systems " + RSS_VOLUMES[year]
    html = data.decode("utf-8-sig")
    match = re.search(r"<h1[^>]*>(.*?)</h1>", html, re.I | re.S)
    if not match or clean(match[1]) != title or "</html>" not in html.lower():
        raise ValueError("Unexpected or incomplete RSS volume")
    seen = set()
    volume = year - 2004
    for file, label in RSS_ENTRY.findall(html):
        if file in seen or not norm(clean(label)):
            raise ValueError("Duplicate RSS entry or empty title")
        seen.add(file)
        yield dict(
            id=f"rss{volume}/{file}",
            title=clean(label),
            abstract="",
            doi="",
            status="indexed",
            detail=title,
            link=f"https://roboticsproceedings.org/rss{volume}/{file}",
        )
    if not seen:
        raise ValueError("Missing RSS papers")


def snapshot(folder, slug, year, *, session, revision="", refresh=False):
    """Keep normalized metadata and the URL of the pinned XML or online index."""
    if slug == "rss" and year in RSS_VOLUMES:
        url = f"https://roboticsproceedings.org/rss{year - 2004}/"
    elif slug in ANTHOLOGY and COMMIT.fullmatch(revision) and 2022 <= year <= 2099:
        if slug == "lrec" and year == 2024:
            raise ValueError("Joint LREC/COLING is indexed under COLING")
        collection = SPECIAL.get((year, slug), slug)
        url = f"https://raw.githubusercontent.com/acl-org/acl-anthology/{revision}/data/xml/{year}.{collection}.xml"
    else:
        raise ValueError("Unknown volume or unpinned anthology revision")

    def page():
        with session.get(url, stream=True, timeout=(15, 100)) as resp:
            resp.raise_for_status()
            if resp.status_code != 200 or urlsplit(resp.url).scheme != "https":
                raise ValueError("Unexpected response to volume request")
            cap = 50000000
            buf = bytearray()
            for chunk in resp.iter_content(65536):
                if len(buf) + len(chunk) > cap:
                    raise ValueError("Proceedings volume too large")
                buf.extend(chunk)
            if not buf or (
                not resp.headers.get("Content-Encoding")
                and "Content-Length" in resp.headers
                and len(buf) != int(resp.headers["Content-Length"])
            ):
                raise ValueError("Incomplete proceedings response")
        items = list(rss(buf, year) if slug == "rss" else anthology(buf, slug, year))
        yield len(items), items

    return _partition(
        folder / "proceedings" / f"{slug}_{year}.jsonl.gz", dict(url=url, schema=1), page(), refresh=refresh
    )


def records(path, slug, venue, year):
    source = "rss" if slug == "rss" else "anthology"
    with gzip.open(path, "rt", encoding="utf8") as inp:
        for line in inp:
            item = json.loads(line)
            if source == "rss":
                expected = f"https://roboticsproceedings.org/{item['id']}"
                tag = rf"rss{year - 2004}/p\d{{3,4}}\.html"
            else:
                expected = f"https://aclanthology.org/{item['id']}/"
                tag = rf"{year}\.{SPECIAL.get((year, slug), slug)}-(?:main|long|short|1)\.[1-9]\d*"
            if item["link"] != expected or not re.fullmatch(tag, item["id"]):
                raise ValueError("Misplaced proceeding")
            yield Record(
                source,
                item["id"],
                venue,
                year,
                item["title"],
                item["status"],
                expected,
                abstract=item["abstract"],
                doi=item["doi"],
                detail=item["detail"],
            )


def partitions(folder: Path, years, conf):
    for path in sorted((folder / "proceedings").glob("*.jsonl.gz")):
        hit = CACHE.fullmatch(path.name)
        if not hit or hit[1] not in conf or int(hit[2]) not in years:
            continue
        slug, year = hit[1], int(hit[2])
        if slug not in ANTHOLOGY | {"rss"} or (slug == "lrec" and year == 2024):
            continue
        yield f"proceedings/{slug}/{year}", path, records(path, slug, conf[slug], year)
