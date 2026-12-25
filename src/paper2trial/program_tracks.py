"""Machine-readable evidence from public 2026 conference programs.

Only titles, abstracts, tracks and identifiers cross the cache boundary.
A schedule attests to a listing. Only explicit acceptance lists confer
accepted status. See annual.py for transport and atomic publication.
"""

from collections import Counter
from hashlib import sha256
from html import unescape
import json
import re

from . import conference_lists, program_sessions
from .sources import Record, norm

PAGES = {
    "mobicom": "https://www.sigmobile.org/mobicom/2026/accepted.html",
    "bigdataconf": "https://bigdataieee.org/BigData2026/program/schedule/",
    "acml": "https://www.acml-conf.org/2026/program/sessions.html?v=20261215",
    "corl": "https://2026.corl.org/program/accepted-papers",
    "icdm": "https://icdm2026.neu.edu.cn/DetailedSessions/list.htm",
    "icse": "https://conf.researchr.org/track/icse-2026/icse-2026-research-track",
    "automl": "https://2026.automl.cc/accepted-papers/",
    "cikm": "https://cikm2026.diag.uniroma1.it/cikm-program/CIKM2026_program.html",
    "mm": "https://2026.acmmm.org/site/program-data.json",
}
MM_PROGRAM = "https://2026.acmmm.org/site/technical-programme.html"
CIKM_PREFIX = {"FULL": "cfp", "SHORT": "csp", "APPLIED": "cap", "RESOURCE": "crp", "DEMO": "cde"}
SIZES = {
    "mobicom": {"Summer Round": 29, "Winter Round": 59},
    "acml": {"Conference": 114},
    "bigdataconf": {
        "main regular": 129,
        "main short": 78,
        "main demo": 6,
        "industry regular": 24,
        "industry short": 6,
    },
    "corl": {"poster": 594, "oral and poster": 21, "spotlight and poster": 72},
    "icdm": {"research long": 127, "research short": 114, "applied long": 41, "applied short": 42},
    "icse": {"Research Track": 321},
    "automl": {"ABCD Track": 10, "Methods Track": 15},
    "cikm": {"FULL": 596, "SHORT": 234, "APPLIED": 86, "RESOURCE": 45, "DEMO": 44},
    "mm": {"poster": 1541, "oral and poster": 162},
}
FIELDS = {"id", "track", "title", "abstract", "doi", "forum", "page_sha256"}


def clean(value):
    if not isinstance(value, str):
        raise ValueError("Expected text in the conference program")
    return " ".join(value.split())


def words(value):
    return clean(unescape(re.sub(r"</?[a-zA-Z][^<>]*>", " ", value)))


def row(uid, track, title, abstract="", doi="", forum=""):
    return dict(id=uid, track=track, title=title, abstract=abstract, doi=doi, forum=forum)


def _icse(s):
    marker = '<h3>Accepted Papers</h3><table class="table table-condensed">'
    if "<title>ICSE 2026 - Research Track - ICSE 2026</title>" not in s or s.count(marker) != 1:
        raise ValueError("ICSE Research Track table is missing")
    table, end, _ = s.split(marker)[1].partition("</table>")
    if not end:
        raise ValueError("Incomplete ICSE table")
    for entry in table.split("<tr><td>")[1:]:
        stars = re.findall(r'data-event-star="([^"]+)"', entry)
        links = re.findall(r'<a href="#" data-event-modal="([^"]+)">([^<]+)', entry)
        if len(links) != 1 or stars != [links[0][0]]:
            raise ValueError("ICSE identifiers disagree")
        key, title = links[0]
        yield row(key, "Research Track", words(title))


def _automl(s):
    if not re.search(r"<title>Accepted Papers (?:–|&#8211;) AutoML 2026</title>", s):
        raise ValueError("AutoML acceptance page is missing")
    parts = re.split('<h2 class="wp-block-heading">([^<]+)</h2>', s)
    if parts[1::2] != [*SIZES["automl"], "Late-Breaking Abstract Track", "Hot-Off-the-Press Track"]:
        raise ValueError("Check AutoML tracks before updating")
    for category, body in zip(parts[1:5:2], parts[2:6:2]):
        for section in body.split('<p class="wp-block-paragraph"><strong>')[1:]:
            head, end, tail = section.partition("</strong>")
            match = re.fullmatch(r"ID ([1-9][0-9]*): (.+)", head)
            refs = re.findall(
                r'class="ap-or" href="https://openreview[.]net/forum[?]id=([a-zA-Z0-9_-]+)"',
                tail.split("</p>")[0],
            )
            if not match or not end or len(refs) != 1:
                raise ValueError("Changed AutoML title or OpenReview link")
            yield row(category.split()[0] + "-" + match[1], category, words(match[2]), forum=refs[0])


def _cikm(s):
    if "<title>CIKM 2026 — Conference Program</title>" not in s:
        raise ValueError("CIKM conference program is missing")
    for part in s.split('<div class="paper"')[1:]:
        labels = re.findall(r'<span class="badge [^"]+"[^>]*>([^<]+)</span>', part)
        if len(labels) != 1:
            raise ValueError("Missing or duplicate CIKM track")
        if labels[0] not in CIKM_PREFIX:
            continue
        ids = re.match(r' data-pid="([^"]+)">', part)
        papers = re.findall(
            r'<a class="ptitle plink" href="https://www[.]google[.]com/url[?]q=https://doi[.]org/(10[.]1145/3799682[.][0-9]+)&amp;[^"]*"[^>]*>(.*?)</a>',
            part,
        )
        abstracts = re.findall(r'<div class="abstxt">(.*?)</div>', part)
        if not ids or len(papers) != 1 or len(abstracts) != 1:
            raise ValueError("Review CIKM identifier, title, DOI and abstract")
        doi, title = papers[0]
        yield row(ids[1], labels[0], words(title), words(abstracts[0]), doi)


def _mm(s):
    data = json.loads(s)
    if (
        not isinstance(data, dict)
        or data.get("days") != [1, 2, 3, 4, 5]
        or not isinstance(data.get("entries"), list)
    ):
        raise ValueError("Expected the official ACM MM program")
    papers, seen = {}, set()
    for session in data["entries"]:
        if not isinstance(session, dict) or not isinstance(session.get("papers"), (list, type(None))):
            raise ValueError("Changed ACM MM session format")
        track = session.get("type")
        for item in session.get("papers") or []:
            if not isinstance(item, dict):
                raise ValueError("Invalid ACM MM entry")
            if item.get("track") != "Main Track":
                continue
            key = item["paper_id"]
            if track not in {"oral", "poster"} or (key, track) in seen:
                raise ValueError("Unexpected or repeated main-track slot")
            seen.add((key, track))
            pair = clean(item["title"]), clean(item["abstract"] or "")
            if papers.setdefault(key, pair) != pair:
                raise ValueError("ACM MM title or abstract conflict")
    for key, (title, abstract) in sorted(papers.items()):
        if (key, "poster") not in seen:
            raise ValueError("ACM MM oral missing a matching poster")
        yield row(key, "oral and poster" if (key, "oral") in seen else "poster", title, abstract)


def status(slug, track):
    if slug == "bigdataconf" and track not in {"main regular", "main short"}:
        return "secondary"
    if slug in {"automl", "icse", "corl", "mobicom"}:
        return "accepted"
    if slug == "cikm" and track in {"RESOURCE", "DEMO"}:
        return "secondary"
    return "indexed"


def checked(rows, slug):
    if slug not in SIZES:
        raise ValueError("Unknown conference")
    ids = set()
    titles = set()
    publishers = set()
    digests = set()
    counts = Counter()
    for obj in rows:
        if (
            not isinstance(obj, dict)
            or set(obj) != FIELDS
            or any(type(v) is not str or v != clean(v) for v in obj.values())
        ):
            raise ValueError("Invalid or unrecognized field in schedule")
        key, track = obj["id"], obj["track"]
        doi, forum = obj["doi"], obj["forum"]
        if track not in SIZES[slug]:
            raise ValueError("Unexpected track")
        bigdata_id = "N" if track.startswith("industry") else "SP" if track == "main demo" else "BigD"
        patterns = {
            "mobicom": r"[a-f0-9]{64}",
            "acml": r"[1-9][0-9]{0,4}",
            "bigdataconf": bigdata_id + r"[1-9][0-9]{0,5}",
            "corl": r"[A-Za-z0-9]{10}",
            "icdm": r"DM[1-9][0-9]{2,3}",
            "icse": r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}",
            "automl": re.escape(track.split()[0]) + r"-[1-9][0-9]{0,4}",
            "cikm": CIKM_PREFIX.get(track, "") + r"[0-9]{1,6}",
            "mm": r"mfp[0-9]{3,6}",
        }
        if not re.fullmatch(patterns[slug], key):
            raise ValueError("Invalid program ID")
        if slug == "cikm":
            if not re.fullmatch(r"10[.]1145/3799682[.][0-9]{7}", doi) or not obj["abstract"]:
                raise ValueError("Invalid CIKM DOI or abstract")
        elif doi:
            raise ValueError("Unexpected DOI")
        if slug in {"automl", "acml"}:
            if not re.fullmatch(r"[0-9a-zA-Z_-]{10}", forum):
                raise ValueError("Invalid forum")
        elif slug == "corl":
            if key != forum:
                raise ValueError("Poster does not match its forum")
        elif forum:
            raise ValueError("Unexpected forum")
        if slug == "mobicom" and sha256(obj["title"].encode()).hexdigest() != key:
            raise ValueError("MobiCom title fingerprint mismatch")
        if slug not in {"mm", "cikm"} and obj["abstract"]:
            raise ValueError("Unexpected abstract")
        ext = doi or forum or key
        title = norm(obj["title"])
        if not title or key in ids or title in titles or ext in publishers:
            raise ValueError("Conflicting or missing paper identity")
        if not re.fullmatch(r"[a-f0-9]{64}", obj["page_sha256"]):
            raise ValueError("Invalid program provenance")
        digests.add(obj["page_sha256"])
        ids.add(key)
        titles.add(title)
        publishers.add(ext)
        counts[track] += 1
    if len(digests) != 1 or counts != SIZES[slug]:
        raise ValueError("Unexpected program size or mixed snapshots. Recheck the source")
    return rows


def parse(buf, slug):
    text = buf.decode("utf8")
    if slug != "mm":
        text = clean(re.sub(r"<!--.*?-->", "", text, flags=re.S))
        if "</html>" not in text.lower():
            raise ValueError("Truncated conference page")
    pin = sha256(buf).hexdigest()
    sessions = {
        "acml": program_sessions.acml,
        "mobicom": program_sessions.mobicom,
        "bigdataconf": program_sessions.bigdataconf,
    }
    if slug in sessions or slug in {"icdm", "corl"}:
        if slug in sessions:
            items = sessions[slug](text)
        else:
            roster = {"icdm": conference_lists.icdm, "corl": conference_lists.corl}[slug]
            items = roster(text, SIZES[slug])
        entries = [
            dict(row(key, track, title, forum=forum), page_sha256=pin) for key, track, title, forum in items
        ]
        return checked(entries, slug)
    parser = {"icse": _icse, "automl": _automl, "mm": _mm, "cikm": _cikm}[slug]
    return checked([dict(item, page_sha256=pin) for item in parser(text)], slug)


def records(rows, slug, venue):
    for obj in checked(rows, slug):
        link = MM_PROGRAM if slug == "mm" else PAGES[slug]
        if slug == "icdm":
            link += "#paper-" + obj["id"]
        if obj["forum"]:
            link = "https://openreview.net/forum?id=" + obj["forum"]
        if obj["doi"]:
            link = "https://doi.org/" + obj["doi"]
        yield Record(
            "program",
            f"{slug}/2026/{obj['id']}",
            venue,
            2026,
            obj["title"],
            status(slug, obj["track"]),
            link,
            abstract=obj["abstract"],
            doi=obj["doi"],
            detail=obj["track"],
        )
