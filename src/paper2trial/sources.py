"""Normalize evidence without equating a mention, publication or license."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import gzip
from html import unescape
import json
from pathlib import Path
import re
from typing import Iterable
import unicodedata
from urllib.parse import urlsplit


PUBLIC = {"accepted", "indexed", "journal"}
OTHER = {"secondary", "withdrawn", "rejected", "unverified", "preprint"}
GITHUB = re.compile(
    r"(?<![\w@./-])(?:https?://)?(?:www\.)?github\.com/([a-zA-Z0-9-]{1,39})/([a-zA-Z0-9_.-]{1,100})(?![\w.-])",
    re.I,
)
NOT_REPOS = {
    "orgs",
    "topics",
    "search",
    "settings",
    "features",
    "pages",
    "events",
    "sponsors",
    "marketplace",
    "users",
    "login",
    "about",
    "site",
}
WHITESPACE = re.compile(r"\s+")
TAG = re.compile(r"<[^>]*>")
SECONDARY = re.compile(
    r"\b(workshops?|demos?|tutorials?|companion|symposia|findings|posters? track|doctoral|industry track|student abstract|industry abstracts?|system demonstrations?)\b",
    re.I,
)
NON_ARTICLE = re.compile(
    r"^(editorial|foreword|front matter|preface|corrections?\b|erratum\b|retraction\b|guest editors?|message from the chairs|table of contents|index of authors|cover image)\b",
    re.I,
)


def clean(value) -> str:
    if isinstance(value, list):
        value = " ".join(str(v) for v in value)
    return WHITESPACE.sub(" ", unescape(TAG.sub(" ", str(value or "")))).strip()


def norm(title: str) -> str:
    # Preserve word boundaries, digits and non-Latin scripts. Short-title matches
    # need extra evidence and are never linked to repositories by title alone.
    title = unicodedata.normalize("NFKC", title).casefold()
    return " ".join(re.findall(r"[^\W_]+", title))


def web_url(value) -> str:
    if not isinstance(value, str) or len(value) > 2048 or re.search(r"[\s\\<>]", value):
        return ""
    try:
        url = urlsplit(value)
        if url.scheme in {"https", "http"} and url.hostname and not url.username:
            return value
    except ValueError:
        pass
    return ""


def repos(text: str) -> list[str]:
    found = {}
    for match in GITHUB.finditer(text or ""):
        owner, name = match.group(1), match.group(2).rstrip(".")
        if name.lower().endswith(".git"):
            name = name[:-4]
        if not name or owner.lower() in NOT_REPOS or owner.startswith("-") or ".." in name:
            continue
        slug = f"{owner}/{name}"
        found.setdefault(slug.lower(), slug)
    return list(found.values())


@dataclass(frozen=True)
class Record:
    source: str
    external: str
    venue: str
    year: int
    title: str
    status: str
    link: str
    abstract: str = ""
    keywords: str = ""
    doi: str = ""
    detail: str = ""
    code: str = ""

    def __post_init__(self):
        match = re.search(r"10\.\d{4,9}/[^\s?#]+", self.doi or "", re.I)
        object.__setattr__(self, "doi", match[0].lower() if match else "")
        if not self.external or not self.title or not self.venue or not norm(self.title):
            raise ValueError("Missing identity")
        if self.status not in PUBLIC | OTHER or not 1900 <= self.year <= 2100:
            raise ValueError("Invalid status or year")

    def links(self):
        for slug in repos(self.code):
            yield slug, "listed"
        for slug in repos(self.abstract):
            yield slug, "mentioned"


def _status(status, track):
    value = clean(status).casefold()
    if "withdraw" in value:
        return "withdrawn"
    if "reject" in value or "desk-reject" in value:
        return "rejected"
    if (track or "").lower() not in {"main", "research", "main track", "technical"} or SECONDARY.search(
        value
    ):
        return "secondary"
    if value in {
        "oral",
        "poster",
        "spotlight",
        "long",
        "short",
        "highlight",
        "accept",
        "accepted",
        "technical",
        "technical paper",
        "award candidate",
        "main",
        "top-25%",
        "top-5%",
        "top 5%",
        "top 25%",
    }:
        return "accepted"
    return "unverified"


def copilot(path: Path, venue: str, year: int) -> Iterable[Record]:
    papers = json.loads(path.read_bytes())
    if not isinstance(papers, list):
        raise ValueError("Expected a Paper Copilot paper list")
    for i, r in enumerate(papers):
        title = clean(r.get("title"))
        if not norm(title):
            continue
        track = clean(r.get("track"))
        status = clean(r.get("status"))
        link = web_url(r.get("site")) or web_url(r.get("pdf"))
        forum = r.get("openreview_forum")
        if isinstance(forum, str) and re.fullmatch(r"[a-zA-Z0-9_-]{5,40}", forum):
            link = f"https://openreview.net/forum?id={forum}"
        external = f"{path.stem}/{track}/{r.get('id') or i}/{i}"
        yield Record(
            "copilot",
            external,
            venue,
            year,
            title,
            _status(status, track),
            link,
            clean(r.get("abstract")),
            clean(r.get("keywords")),
            clean(r.get("doi")),
            f"{track} / {status}",
            clean([r.get("github") or "", r.get("code") or ""]),
        )


def journal(path: Path, venue: str, year: int) -> Iterable[Record]:
    with gzip.open(path, "rt", encoding="utf8") as src:
        for line in src:
            item = json.loads(line)
            title = clean(item.get("title"))
            if not norm(title) or item.get("type") != "journal-article":
                continue
            doi = item["DOI"].lower()
            if item.get("published", {}).get("date-parts", [[year]])[0][0] != year:
                raise ValueError(f"Unexpected publication date for {doi}")
            status = "secondary" if NON_ARTICLE.search(title) else "journal"
            yield Record(
                "crossref",
                doi,
                venue,
                year,
                title,
                status,
                "https://doi.org/" + doi,
                clean(item.get("abstract")),
                doi=doi,
                detail=clean(item.get("container-title")),
            )


def review_notes(path: Path) -> Iterable[Record]:
    with gzip.open(path, "rt", encoding="utf8") as src:
        for line in src:
            item = json.loads(line)
            vid = item["venueid"]
            year = int(re.search(r"/(20\d\d)/", vid)[1])
            venue = vid.split(".")[0].split("/")[0]
            status = "accepted" if vid.endswith("/Conference") else "unverified"
            if SECONDARY.search(vid + " " + str(item["venue"])):
                status = "secondary"
            if re.search(r"withdraw|reject", str(item["venue"]), re.I):
                status = "unverified"
            yield Record(
                "openreview",
                item["id"],
                venue,
                year,
                clean(item["title"]),
                status,
                "https://openreview.net/forum?id=" + item["forum"],
                clean(item["abstract"]),
                clean(item["keywords"]),
                detail=vid,
                code=clean(item["code"]),
            )


def curated(path: Path) -> Iterable[Record]:
    with path.open(encoding="utf8") as src:
        for line in src:
            if not line.strip():
                continue
            item = json.loads(line)
            item.pop("source", None)
            if not web_url(item["link"]):
                raise ValueError("Curated evidence requires a public link")
            yield Record(source="curated", **item)


# DBLP release format is a stream of flat articles and proceedings entries.
# Never load a DTD, contact an entity resolver, or hold the full XML in memory.
KEY = re.compile(rb'\bkey="((conf|journals)/([^/"]+)/[^"]+)"')
YEAR = re.compile(rb"<year>(\d{4})</year>")
TITLE = re.compile(rb"<title(?: [^>]*)?>(.*?)</title>", re.S)
CONTAINER = re.compile(rb"<(?:booktitle|journal)>(.*?)</(?:booktitle|journal)>", re.S)
DOI = re.compile(rb"<ee[^>]*>https?://(?:dx\.)?doi\.org/([^<]+)</ee>", re.I)
END = re.compile(
    rb"</(?:inproceedings|article|incollection|proceedings|book|www|phdthesis|mastersthesis|data)>"
)
SKIP_TYPES = re.compile(rb'publtype="(?:editorial|withdrawn|informal|retracted|software|dataset)"')


def _chunks(stream):
    tail = b""
    while data := stream.read(2**20):
        parts = END.split(tail + data)
        tail = parts.pop()
        if len(tail) > 16 * 1024**2:
            raise ValueError("Unrecognized or oversized DBLP record")
        yield from parts
    if not tail.rstrip().endswith(b"</dblp>"):
        raise ValueError("Truncated DBLP snapshot")


# A stream may host another conference or several non-main proceedings.
# Only apply these tests to known DBLP streams, preserving unfamiliar custom feeds.
VENUE_BOOKS = {
    "icse": r"ICSE",
    "chi": r"CHI",
    "sensys": r"SenSys",
    "buildsys": r"BuildSys",
    "iccv": r"ICCV",
    "wacv": r"WACV",
    "icde": r"ICDE",
    "mobicom": r"MobiCom",
    "icml": r"ICML(?: \(\d+\))?",
    "miccai": r"MICCAI(?: \(\d+\))?",
    "recsys": r"RecSys",
    "siggraph": r"SIGGRAPH(?: \(Conference Paper Track\))?",
    "siggrapha": r"SIGGRAPH Asia",
    "acl": r"ACL(?: \((?:1|2|Long Papers|Short Papers)\))?",
    "lrec": r"LREC",
    "sigmod": r"SIGMOD Conference",
}
SIDE_BOOK = re.compile(
    r"\b(adjunct|extended abstracts?|industry(?: papers)?|demonstrations?|student)\b", re.I
)


def proceedings(stream: str, book: str):
    """Return the effective DBLP stream and whether to isolate this book."""
    if stream == "sensys" and book.casefold() == "buildsys":
        stream = "buildsys"
    expected = VENUE_BOOKS.get(stream)
    side = bool(SIDE_BOOK.search(book)) or (expected is not None and not re.fullmatch(expected, book, re.I))
    return stream, side


def dblp(path: Path, scope: dict, years: set[int], inventory: Counter | None = None) -> Iterable[Record]:
    names = {
        (kind.encode(), key.encode()): name
        for kind in ("conf", "journals")
        for key, name in scope[kind].items()
    }
    with gzip.open(path, "rb") as src:
        header = src.peek(200)[:200].lower()
        encoding = "latin1" if b"iso-8859-1" in header else "utf8"
        for chunk in _chunks(src):
            head = chunk[:450]
            if b"<article " not in head and b"<inproceedings " not in head:
                continue
            year = YEAR.search(chunk)
            if not year or (y := int(year[1])) not in years:
                continue
            key = KEY.search(head)
            if not key:
                continue
            tag = (key[2], key[3])
            book = CONTAINER.search(chunk)
            label = clean(book[1].decode(encoding)) if book else ""
            if inventory is not None:
                inventory[(key[2].decode(), key[3].decode(encoding), label, y)] += 1
            side = False
            if key[2] == b"conf":
                stream, side = proceedings(key[3].decode(encoding), label)
                tag = (key[2], stream.encode())
            venue = names.get(tag)
            if not venue:
                continue
            match = TITLE.search(chunk)
            title = clean(match[1].decode(encoding)).removesuffix(".").rstrip() if match else ""
            if not norm(title):
                continue
            if (
                side
                or SKIP_TYPES.search(head)
                or SECONDARY.search(label)
                or NON_ARTICLE.search(title)
                or "@" in label
                or re.search(r"Position Papers|Bridge Program|ARI Reports", label)
            ):
                status = "secondary"
            else:
                status = "indexed" if key[2] == b"conf" else "journal"
            ext = key[1].decode(encoding)
            doi = DOI.search(chunk)
            yield Record(
                "dblp",
                ext,
                venue,
                y,
                title,
                status,
                "https://dblp.org/rec/" + ext,
                doi=unescape(doi[1].decode(encoding)).lower() if doi else "",
                detail=label,
            )
