"""Validate presentation identity before taking metadata from the 2026 schedules."""

from collections import Counter
from hashlib import sha256
from html import unescape
import re


def _text(s):
    return " ".join(unescape(s).split())


def mobicom(s):
    """The acceptance list supplies no stable number. Key on the printed title."""
    if (
        "<title>MobiCom 2026: The 32nd Annual International Conference on Mobile Computing and Networking</title>"
        not in s
    ):
        raise ValueError("Unknown MobiCom year")
    blocks = re.findall(r"<h2>([^<]+)</h2><br /> <ul>(.*?)</ul>", s)
    if [name for name, _ in blocks] != ["Summer Round", "Winter Round"]:
        raise ValueError("Missing MobiCom round")
    count = 0
    for track, block in blocks:
        items = re.findall(r'<li><b>([^<]+)</b> <div class="pauthors">[^<]+</div> </li>', block)
        if not items or len(items) != block.count("<li>"):
            raise ValueError("Unpaired MobiCom title")
        for item in items:
            title = _text(item)
            count += 1
            yield sha256(title.encode()).hexdigest(), track, title, ""
    if s.count('class="pauthors"') != count:
        raise ValueError("Unexpected paper outside a round")


# Journal presentations and encore talks occupy the same columns as new work.
# Pair rows by cell address, even when columns have different track labels.
ACML_TRACKS = {
    "s8": r"[0-9]+\. Conference — ([1-9][0-9]*)",
    "s11": r"[0-9]+\. Journal — (2026-[0-9]+)",
    "s12": r"[0-9]+\. Encore — (Encore[0-9]+)",
}


def acml(s):
    if "<title>ACML 2026 Main Conference Program</title>" not in s:
        raise ValueError("Unknown ACML schedule")
    cells = re.findall(
        r'<td colspan="1" rowspan="1" data-cell="([A-E])([1-9][0-9]*)" class="(s8|s9|s11|s12)">(.*?)</td>',
        s,
    )
    if len(cells) != len(re.findall(r'<td [^>]*class="(?:s8|s9|s11|s12)"', s)):
        raise ValueError("Unrecognized ACML cell")
    data = {}
    for col, n, kind, body in cells:
        key = (col, int(n))
        content = re.fullmatch(r"<div [^>]+><span>(.*?)</span></div>", body)
        if not content or key in data:
            raise ValueError("Invalid or repeated ACML cell")
        data[key] = kind, content[1]
    tracks = Counter()
    for (col, n), (kind, info) in data.items():
        if kind == "s9":
            continue
        tracks[kind] += 1
        found = re.fullmatch(ACML_TRACKS[kind], _text(info))
        role, body = data.get((col, n + 1), ("", ""))
        if not found or role != "s9":
            raise ValueError("Unpaired ACML presentation")
        if kind != "s8":
            if "paper-link" in body:
                raise ValueError("Unexpected forum on a journal or encore presentation")
            continue
        uid = found[1]
        paper = re.fullmatch(
            r'([^<]+) (?:<a class="online-link" [^>]*>\(online\)</a> )?'
            r'<a class="paper-link" href="https://openreview[.]net/forum[?]id=([a-zA-Z0-9_-]{10})" '
            rf'[^>]*aria-label="Paper {uid} on OpenReview" title="Open paper {uid} on OpenReview">[^<]+</a>',
            body,
        )
        if not paper:
            raise ValueError("ACML number, title and forum disagree")
        yield uid, "Conference", _text(paper[1]), paper[2]
    if (
        tracks != ACML_COUNTS
        or sum(tracks.values()) * 2 != len(cells)
        or s.count('class="paper-link"') != tracks["s8"]
    ):
        raise ValueError("Unmatched ACML schedule cells")


ACML_COUNTS = {"s8": 114, "s11": 32, "s12": 44}
BIG_SESSIONS = {"main": 55, "industry": 7}


def bigdataconf(s):
    if "<title>Program Schedule | IEEE BigData 2026</title>" not in s:
        raise ValueError("Unknown IEEE Big Data schedule")
    seen = set()
    tracks = Counter()
    sections = re.findall(
        r'<details class="paper-session" id="session-(D[123]S[0-9]+|I&amp;G-[0-9]+)" data-entry="paper" data-days="(1[567])">(.*?)</details>',
        s,
    )
    if len(sections) != s.count('class="paper-session"') or len(sections) != s.count(
        'class="schedule-table paper-table"'
    ):
        raise ValueError("Unexpected IEEE Big Data session")
    for key, day, section in sections:
        track = "main" if key.startswith("D") else "industry"
        expected_day = 14 + int(key[1]) if track == "main" else int(day)
        if (
            key in seen
            or int(day) != expected_day
            or f"December {day} |" not in section.partition("</summary>")[0]
            or not section.startswith(f"<summary>{key}: ")
            or f'<caption class="sr-only">{key}: ' not in section
        ):
            raise ValueError("Repeated or inconsistent IEEE Big Data session")
        seen.add(key)
        tracks[track] += 1
        tables = re.findall(
            r'<table class="schedule-table paper-table">.*?<tbody>(.*?)</tbody></table>', section
        )
        if len(tables) != 1:
            raise ValueError("Expected one IEEE Big Data table")
        entries = re.findall(
            r"<tr><td>([^<]*)</td><td>([^<]*)</td><td>[^<]*</td><td>([^<]*)</td></tr>", tables[0]
        )
        if not entries or len(entries) != tables[0].count("<tr"):
            raise ValueError("Unexpected IEEE Big Data row")
        for entry, title, duration in entries:
            head = re.fullmatch(
                r"((BigD|N|SP)[1-9][0-9]*) ([0-9]{1,2}):([0-9]{2})–([0-9]{1,2}):([0-9]{2})( DEMO)?", entry
            )
            tail = re.fullmatch(r"(Regular|Short|DEMO) (15|20|25) minutes", duration)
            if not head or not tail:
                raise ValueError("Unrecognized paper label")
            kind = tail[1]
            prefix = "N" if track == "industry" else "SP" if kind == "DEMO" else "BigD"
            if (
                head[2] != prefix
                or bool(head[7]) != (kind == "DEMO")
                or (track == "industry" and kind == "DEMO")
            ):
                raise ValueError("Inconsistent paper type")
            h, m, hh, mm = map(int, head.group(3, 4, 5, 6))
            if max(h, hh) >= 24 or max(m, mm) >= 60 or (hh - h) * 60 + mm - m != int(tail[2]):
                raise ValueError("Inconsistent talk length")
            yield head[1], f"{track} {kind.lower()}", _text(title), ""
    if tracks != BIG_SESSIONS:
        raise ValueError("Unexpected IEEE Big Data session count")
