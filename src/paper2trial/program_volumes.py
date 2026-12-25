"""Read four reviewed 2026 volumes from publisher deposits in Crossref.

Check the whole registered DOI set before discarding front matter. A deposit
supports an indexed record. It does not establish the submission pool or
the total number of accepted papers.
"""

from dataclasses import dataclass
from hashlib import sha256
from html import unescape
import json
import re
import time

from .feeds import _partition
from .sources import Record, norm


@dataclass(frozen=True)
class Volume:
    title: str
    prefix: str
    size: int
    doi_sha256: str


API = "https://api.crossref.org/works"
VOLUMES = {
    "iros": Volume(
        "2026 IEEE/RSJ International Conference on Intelligent Robots and Systems (IROS)",
        "10.1109/iros61738.2026.",
        1592,
        "24cce3cc466306c9010774f43d246b2c38110850fe55b0764aacdde4780a1f3f",
    ),
    "smartgridcomm": Volume(
        "2026 IEEE International Conference on Communications, Control, and Computing Technologies "
        "for Smart Grids (SmartGridComm)",
        "10.1109/smartgridcomm69338.2026.",
        121,
        "de78ae6acfe9c075051e749711eee52645fc7f7ff78f4c917316ea289a750b3a",
    ),
    "siggrapha": Volume(
        "Proceedings of the SIGGRAPH Asia 2026 Conference Papers",
        "10.1145/3829340.",
        228,
        "9ca98c420694b9de863411a12d7b39f7597c1e49d5162e42f768db32c1b78902",
    ),
    "sdm": Volume(
        "Proceedings of the 2026 SIAM International Conference on Data Mining (SDM)",
        "10.1137/1.9781611979329.",
        53,
        "7f500f88d523df9067a1c4467d6122b93475de6e7e09072bc839c713b9710eb8",
    ),
}

# Match the DOI suffix *and* the label. A title keyword filter could remove
# a real paper that contains "cover", "index" or "committee".
OMIT = {
    "iros": {
        "11777478": "IROS 2026 Breaker Page",
        "11776671": "IROS 2026 Breaker Page",
        "11777074": "IROS 2026 Breaker Page",
        "11776645": "IROS 2026 Breaker Page",
        "11776138": "IROS 2026 Commentary",
        "11776498": "IROS 2026 Commentary",
        "11776346": "IROS 2026 Subject Index Page",
        "11776099": "IROS 2026 Subject Index Page",
        "11777006": "IROS 2026 Cover Page",
        "11776959": "IROS 2026 Author Information Page",
    },
    "smartgridcomm": {
        "11800766": "Front Cover Page",
        "11800926": "Steering Committee",
        "11800775": "Welcome from the General Co-Chairs",
        "11801712": "Title Page",
        "11801037": "Our Patrons",
        "11801132": "Keynotes",
        "11801104": "Welcome from the Technical Program Committee Co-chairs",
        "11801821": "Organizing Committee",
        "11800721": "Copyright Page",
        "11801256": "Technical Program Committee",
    },
}


def query(slug):
    venue = VOLUMES[slug]
    params = {
        "filter": f"container-title:{venue.title},type:proceedings-article",
        "select": "DOI,title,container-title,type,published,page",
        "rows": 600,
    }
    if slug == "sdm":
        params["filter"] = "isbn:9781611979329,type:book-chapter"
        params["select"] += ",ISBN"
    elif slug == "smartgridcomm":
        # Commas in this event name are filter delimiters. Narrow the query,
        # then require the exact full name, month, type and reviewed DOI set.
        params["filter"] = (
            "from-pub-date:2026-10-01,until-pub-date:2026-10-31,type:proceedings-article,prefix:10.1109"
        )
        params["query.container-title"] = "SmartGridComm"
    return params


def _title(value):
    if not isinstance(value, list) or len(value) != 1 or not isinstance(value[0], str):
        raise ValueError("Expected a single paper title")
    text = re.sub(r"\s*<sup>\*</sup>\s*$", "", value[0])
    text = re.sub(r"\s*<(sup|sub|i)>([^<>]+)</\1>", r"\2", text)
    if re.search(r"</?[a-zA-Z][^<>]*>", text):
        raise ValueError("Review markup in the registered title")
    text = " ".join(unescape(text).split())
    if not norm(text):
        raise ValueError("Missing title")
    return text


def checked(rows, slug):
    v = VOLUMES[slug]
    omit = OMIT.get(slug, {})
    kind = "book-chapter" if slug == "sdm" else "proceedings-article"
    seen = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != set(query(slug)["select"].split(",")):
            raise ValueError("Unreviewed fields in proceedings metadata")
        doi = row["DOI"]
        date = row["published"]
        if not isinstance(date, dict):
            raise ValueError("Missing publication date")
        parts = date.get("date-parts")
        if (
            not isinstance(parts, list)
            or len(parts) != 1
            or not isinstance(parts[0], list)
            or parts[0][:1] != [2026]
        ):
            raise ValueError("Wrong year in volume")
        if (
            row["container-title"] != [v.title]
            or row["type"] != kind
            or (slug == "sdm" and row["ISBN"] != ["9781611979329"])
            or (slug == "smartgridcomm" and parts[0][1:2] != [10])
            or not isinstance(doi, str)
            or not re.fullmatch(re.escape(v.prefix) + r"[1-9][0-9]*", doi)
            or doi in seen
        ):
            raise ValueError("Duplicate DOI or unexpected registration")
        suffix = doi.removeprefix(v.prefix)
        title = _title(row["title"])
        if suffix in omit:
            if title != omit[suffix]:
                raise ValueError("Front matter changed. Review the exclusion")
        elif not isinstance(row["page"], str) or not re.fullmatch(r"[1-9][0-9]*-[1-9][0-9]*", row["page"]):
            raise ValueError("Unexpected pagination")
        seen[doi] = title
    if len(seen) != v.size or sha256("\n".join(sorted(seen)).encode()).hexdigest() != v.doi_sha256:
        raise ValueError("Changed DOI set. Review the volume before updating")
    return {doi: title for doi, title in seen.items() if doi.removeprefix(v.prefix) not in omit}


def snapshot(folder, slug, session, refresh):
    params = query(slug)
    v = VOLUMES[slug]

    def pages():
        cursor = "*"
        entries = []
        while len(entries) < v.size:
            time.sleep(1.1)
            with session.get(
                API,
                params=dict(params, cursor=cursor),
                timeout=(15, 75),
                stream=True,
                allow_redirects=False,
            ) as resp:
                resp.raise_for_status()
                if resp.status_code != 200:
                    raise ValueError("Unexpected response from Crossref")
                data = bytearray()
                for chunk in resp.iter_content(65536):
                    if len(data) + len(chunk) > 4_000_000:
                        raise ValueError("Oversized proceedings response")
                    data.extend(chunk)
            page = json.loads(data)["message"]
            items = page["items"]
            expected = min(params["rows"], v.size - len(entries))
            if page["total-results"] != v.size or not isinstance(items, list) or len(items) != expected:
                raise ValueError("Changed volume size or short page")
            entries.extend(items)
            if len(entries) < v.size:
                cursor = page.get("next-cursor")
                if not isinstance(cursor, str) or not cursor or len(cursor) > 8192:
                    raise ValueError("Missing Crossref cursor")
        checked(entries, slug)
        yield v.size, sorted(entries, key=lambda entry: entry["DOI"])

    return _partition(
        folder / "programs" / f"{slug}_2026.jsonl.gz",
        {"url": API, "schema": 1, "doi_sha256": v.doi_sha256, **params},
        pages(),
        refresh=refresh,
    )


def records(rows, slug, venue):
    for doi, title in checked(rows, slug).items():
        yield Record(
            "program",
            f"{slug}/2026/{doi}",
            venue,
            2026,
            title,
            "indexed",
            "https://doi.org/" + doi,
            doi=doi,
            detail="Crossref 2026 volume",
        )
