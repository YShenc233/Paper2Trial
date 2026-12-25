"""Reconcile 2026 paper lists delivered as static HTML, including escaped markup.

No script execution or requests to links in the input. The two formats carry
different claims: a poster roster that explicitly says accepted papers and
an in-person schedule that only establishes a listing.
"""

from __future__ import annotations

from html import unescape
import re


def _without_scripts(page):
    # These annual pages do not need script or stylesheet content.
    return re.sub(r"<(script|style)\b[^>]*>.*?</\1\s*>", "", page, flags=re.I | re.S)


def _one(pattern, text, message):
    hits = re.findall(pattern, text)
    if len(hits) != 1:
        raise ValueError(message)
    return hits[0]


def _title(value):
    # Subscripts and superscripts are inline. Inserting spaces changes paper identities.
    value = re.sub(r"<(sub|sup)>([^<>]*)</\1>", r"\2", value)
    if "<" in value or ">" in value:
        raise ValueError("Unexpected markup in a title")
    title = " ".join(unescape(value).split())
    if not title:
        raise ValueError("Missing paper title")
    return title


def _forum(text):
    return _one(
        r'<a href="https://openreview[.]net/forum[?]id=([0-9A-Za-z]{10})"'
        r' target="_blank" rel="noopener">(.*?)</a>',
        text,
        "Check CoRL forum identity",
    )


def _poster_rows(section, session):
    seen = set()
    for item in section.split('<tr class="paper">')[1:]:
        row, end, _ = item.partition("</tr>")
        if not end:
            raise ValueError("Truncated CoRL poster")
        number = _one(r'<td class="num">([1-9][0-9]{0,2})</td>', row, "Invalid poster number")
        if number in seen:
            raise ValueError("Two posters use the same slot")
        seen.add(number)
        key, title = _forum(row)
        badge = _one(r'<td class="also">(.*?)</td>', row, "Missing secondary session field")
        code = ""
        if badge:
            kind, ref, label, code = _one(
                r'^<a class="badge (oral|spotlight)" href="#sess-([os][0-9]+)">'
                r"(Oral|Spotlight) ([OS][0-9]+)</a>$",
                badge,
                "Unexpected CoRL badge",
            )
            if ref != code.lower() or kind != label.lower() or code[0] != label[0]:
                raise ValueError("Inconsistent talk reference")
        yield key, (_title(title), session, number, code)


def _talk_rows(section, code):
    kind = "oral" if code.startswith("O") else "spotlight"
    if section.count(f'<h3 id="sess-{code.lower()}" class="{kind}">') != 1:
        raise ValueError("Check CoRL session name")
    for item in section.split('<li class="paper">')[1:]:
        row, end, _ = item.partition("</li>")
        if not end:
            raise ValueError("Truncated CoRL talk")
        key, title = _forum(row)
        session, number = _one(
            r'<a href="#post-p([123])">Poster Session \1</a> [^<>]*?No[.] ([1-9][0-9]{0,2})</div>',
            row,
            "Unexpected poster reference",
        )
        yield key, (_title(title), session, number, code)


def corl(text, expected):
    label = "<title>CoRL 2026 - Accepted Papers</title>"
    text = _without_scripts(text)
    if text.count(label) != 1:
        raise ValueError("Check CoRL acceptance page")
    raw = _one(r'\sdata-code="([^"]+)"', text, "Missing or repeated embedded program")
    inner = " ".join(_without_scripts(unescape(raw)).split())
    counts = (
        f'<p class="sub">{sum(expected.values())} accepted papers &middot; {expected["oral and poster"]} orals'
        f" &middot; {expected['spotlight and poster']} spotlights &middot; {sum(expected.values())} posters &middot;"
    )
    if inner.count(label) != 1 or inner.count(counts) != 1 or not inner.endswith("</html>"):
        raise ValueError("Incomplete CoRL acceptance list")
    posters, talks, sessions = {}, {}, set()
    blocks = inner.split('<section class="session')
    for entry in blocks[1:]:
        body, end, _ = entry.partition("</section>")
        if not end:
            raise ValueError("Truncated CoRL session")
        if body.startswith(" poster"):
            day = _one(r'^ poster" id="post-p([123])">', body, "Missing CoRL poster marker")
            entries = _poster_rows(body, day)
            target, identity = posters, "P" + day
        else:
            identity = _one(r'^" data-sess="([OS][1-9][0-9]?)">', body, "Unknown CoRL session")
            entries = _talk_rows(body, identity)
            target = talks
        if identity in sessions:
            raise ValueError("Duplicate CoRL session")
        sessions.add(identity)
        count = 0
        for forum, slot in entries:
            if forum in target:
                raise ValueError("Duplicate CoRL presentation")
            target[forum] = slot
            count += 1
        if count == 0:
            raise ValueError("Empty CoRL session")
    if inner.count("https://openreview.net/forum?") != len(posters) + len(talks):
        raise ValueError("Unaccounted CoRL links")
    if talks != {k: item for k, item in posters.items() if item[3]}:
        raise ValueError("Presentation and poster disagree")
    for key, (title, _, _, code) in posters.items():
        track = {"O": "oral and poster", "S": "spotlight and poster", "": "poster"}[code[:1]]
        yield key, track, title, key


def _scheduled(block):
    for entry in block.split("<tr data-paper-id=")[1:]:
        row, end, _ = entry.partition("</tr>")
        if not end:
            raise ValueError("Truncated ICDM paper")
        key = _one(r'^"(DM[1-9][0-9]{2,3})" id="paper-\1">', row, "Inconsistent ICDM paper ID")
        visible = _one(r'<td class="sd-paper-id">([^<]+)</td>', row, "Missing ICDM identifier")
        if key != visible:
            raise ValueError("Visible ICDM identifier mismatch")
        title = _one(r'<td class="sd-paper-title">([^<>]+)</td>', row, "Check ICDM title")
        yield key, _title(title)


def icdm(text, expected):
    text = _without_scripts(text)
    expected_size = sum(expected.values())
    if (
        "<title>IEEE International Conference on Data Mining 2026 (ICDM 2026) IEEE ICDM 2026</title>"
        not in text
    ):
        raise ValueError("Check ICDM year or page")
    blocks = text.split('<details class="sd-session"')[1:]
    if (
        not blocks
        or text.count(f"<strong>{len(blocks)} sessions · {expected_size} papers</strong>") != 1
        or text.count("data-paper-id=") != expected_size
    ):
        raise ValueError("ICDM paper or session count mismatch")
    sessions = set()
    for block in blocks:
        body, end, _ = block.partition("</details>")
        if not end:
            raise ValueError("Incomplete ICDM session")
        code, track, presentation = _one(
            r'^ id="([LS][1-9][0-9]?)" data-session-id="\1" data-track="(research|applied)"'
            r' data-format="(long|short)"(?: open)?>',
            body,
            "Invalid ICDM session fields",
        )
        if code in sessions or code[0] != presentation[0].upper():
            raise ValueError("Conflicting ICDM session or format")
        sessions.add(code)
        papers = list(_scheduled(body))
        required = (
            f'<span class="sd-session-code">{code}</span>',
            f'<span class="sd-track sd-track-{track}">{track.title()} Track</span>',
            f'<span class="sd-format">{presentation.title()} · {len(papers)} papers</span>',
        )
        if not papers or any(body.count(s) != 1 for s in required):
            raise ValueError("ICDM session metadata mismatch")
        for key, title in papers:
            yield key, f"{track} {presentation}", title, ""
