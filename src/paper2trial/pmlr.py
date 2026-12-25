"""Import proceedings from the official PMLR volume index and per-volume BibTeX.

This is deliberately a reader for the machine-generated PMLR layout only.
It neither compiles LaTeX nor follows any external links in an entry.
"""

from __future__ import annotations

import re
from pathlib import Path
from html import unescape

from . import fetch
from .sources import NON_ARTICLE, Record, clean, norm

SITE = "https://proceedings.mlr.press/"
VOLUME = re.compile(r'<li>\s*<a href="v(\d+)/?">\s*<b>Volume\s+(\d+)</b>\s*</a>\s*([^<]+)\s*</li>', re.I)
FILENAME = re.compile(r"([A-Za-z0-9]+)_(20\d\d)_v(\d+)\.bib")
ENTRY = re.compile(r"(?im)^@([A-Za-z]+)\s*\{\s*([^,\r\n]+),")
FIELD = re.compile(r"(?im)^[ \t]*([a-z]+)[ \t]*=[ \t]*\{")
FRONT = re.compile(r"\b(?:preface|foreword|front matter|introduction to this volume)\b", re.I)


# Older volumes sometimes use the full series name in the year label.
# Normalize exact names only, so workshops mentioning these series stay out.
SERIES = {
    "Learning for Dynamics and Control": "L4DC",
    "Machine Learning for Healthcare": "MLHC",
    "Conference on Parsimony and Learning": "CPAL",
    "AutoML-Conf": "AutoML",
}


def volumes(html, venues):
    """Exact series and meeting year. 'Workshop at ICML' is not 'ICML'."""
    out = {}
    for link, printed, label in VOLUME.findall(html):
        if printed != link:
            raise ValueError("PMLR volume label and link disagree")
        label = clean(label)
        match = re.fullmatch(
            r"(?:Proceedings of ([A-Za-z0-9 -]+) (20\d\d)|([A-Za-z0-9 -]+) (20\d\d) Proceedings)", label
        )
        if not match:
            continue
        series = match[1] or match[3]
        slug = SERIES.get(series, series)
        if not slug.isascii() or not slug.isalnum():
            continue
        if slug not in venues:
            continue
        k = (slug, int(match[2] or match[4]))
        if k in out and out[k] != int(link):
            raise ValueError(f"Multiple PMLR volumes for {slug} {k[1]}, review manually")
        out[k] = int(link)
    return out


def catalog(venues, session):
    resp = session.get(SITE, timeout=(15, 50))
    resp.raise_for_status()
    result = volumes(resp.content.decode("utf8"), venues)
    if not result:
        raise ValueError("No recognized PMLR volumes in catalogue")
    return result


def fields(text):
    hits = list(FIELD.finditer(text))
    result = {}
    for i, match in enumerate(hits):
        end = hits[i + 1].start() if i + 1 < len(hits) else len(text)
        raw = text[match.end() : end].strip().removesuffix(",").rstrip()
        if not raw.endswith("}"):
            raise ValueError("Incomplete PMLR BibTeX field")
        result[match[1].lower()] = raw[:-1].strip()
    return result


def display(text):
    # Retain math, escape literal symbols and remove capitalization braces.
    text = re.sub(r"\\([&_#%$])", r"\1", text)
    text = re.sub(r"\\(?:url|textit|emph|textbf|texttt)\s*\{", "{", text)
    return " ".join(unescape(text.replace("{", "").replace("}", "")).split())


def records(path: Path, venue: str, year: int, volume: int):
    raw = path.read_text(encoding="utf-8-sig")
    entries = list(ENTRY.finditer(raw))
    if not entries or entries[0][1].casefold() != "proceedings":
        raise ValueError("PMLR BibTeX header missing")
    ids = {}
    for i, match in enumerate(entries):
        end = entries[i + 1].start() if i + 1 < len(entries) else len(raw)
        block = raw[match.end() : end].strip()
        if not block.endswith("}"):
            raise ValueError("Truncated PMLR volume")
        if not i:
            continue
        key = match[2].strip()
        if match[1].casefold() != "inproceedings" or not key.startswith(f"pmlr-v{volume}-"):
            raise ValueError("Unexpected or misplaced PMLR entry")
        item = fields(block[:-1])
        if key in ids:
            # CoRL 2023 (v229) repeats two identical articles. Never pick a
            # winner if any of the bibliographic fields actually disagree.
            if item != ids[key]:
                raise ValueError("Conflicting PMLR entry")
            continue
        ids[key] = item
        title = display(item.get("title", ""))
        url = item.get("url", "")
        if not norm(title) or not re.fullmatch(
            rf"https?://proceedings\.mlr\.press/v{volume}/[^/?#\s]+\.html", url
        ):
            raise ValueError(f"Invalid PMLR title or URL in {key}")
        abstract = display(item.get("abstract", ""))
        front = (
            NON_ARTICLE.search(title)
            or FRONT.search(title)
            or abstract.casefold().strip(".") == "presentation of this volume"
        )
        yield Record(
            "pmlr",
            key,
            venue,
            year,
            title,
            "secondary" if front else "indexed",
            "https://" + url.split("://", 1)[1],
            abstract=abstract,
            doi=item.get("doi", ""),
            detail=f"PMLR v{volume}, metadata year {item.get('year', 'unknown')}",
        )
    if not ids:
        raise ValueError("Empty PMLR volume")


def snapshot(folder, slug, year, volume, *, session, refresh=False):
    name = f"{slug}_{year}_v{volume}.bib"
    if not FILENAME.fullmatch(name):
        raise ValueError("Invalid PMLR volume selection")

    def validate(path):
        # Exhaust the iterator before replacing any previous good volume.
        for _ in records(path, slug, year, volume):
            pass

    return fetch.download(
        f"{SITE}v{volume}/assets/bib/bibliography.bib",
        folder / "pmlr" / name,
        max_bytes=80_000_000,
        session=session,
        refresh=refresh,
        validate=validate,
    )


def partitions(folder, years, venues):
    for path in sorted((folder / "pmlr").glob("*.bib")):
        match = FILENAME.fullmatch(path.name)
        if match and match[1] in venues and int(match[2]) in years:
            key, y, v = match.groups()
            yield f"pmlr/{key}/{y}", path, records(path, venues[key], int(y), int(v))
