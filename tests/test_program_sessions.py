"""Artificial meeting schedules. No network access or publisher data required."""

from hashlib import sha256

import pytest

from paper2trial import annual, program_sessions as sessions, program_tracks as tracks


def page(title, body):
    return f"<html><title>{title}</title>{body}</html>".encode()


def mobicom():
    title = "MobiCom 2026: The 32nd Annual International Conference on Mobile Computing and Networking"
    return page(
        title,
        "".join(
            f'<h2>{season} Round</h2><br /> <ul> <li><b>Design &amp; {n}</b> <div class="pauthors">Person</div> </li> </ul>'
            for n, season in enumerate(("Summer", "Winter"))
        ),
    )


def acml():
    def cell(coord, version, body):
        return f'<td colspan="1" rowspan="1" data-cell="{coord}" class="s{version}"><div style="width:auto"><span>{body}</span></div></td>'

    note = '<a class="online-link" href="https://example.invalid/">(online)</a>'
    forum = (
        '<a class="paper-link" href="https://openreview.net/forum?id=abcde01234" '
        'aria-label="Paper 7 on OpenReview" title="Open paper 7 on OpenReview">icon</a>'
    )
    return page(
        "ACML 2026 Main Conference Program",
        cell("A15", 8, "1. Conference — 7")
        + cell("B15", 11, "2. Journal — 2026-4")
        + cell("C15", 12, "3. Encore — Encore1")
        + cell("B16", 9, "Journal talk")
        + cell("C16", 9, "Encore talk")
        + cell("A16", 9, "Title &amp; Number " + note + " " + forum),
    )


def bigdata():
    def session(key, items):
        start = (
            f'<details class="paper-session" id="session-{key}" data-entry="paper" data-days="15">'
            f"<summary>{key}: Group <span>Tuesday, December 15 | Room</span></summary>"
            f'<table class="schedule-table paper-table"><caption class="sr-only">{key}: Group </caption><tbody>'
        )
        return (
            start
            + "".join(
                f"<tr><td>{pid} 10:00–10:{minutes}{flag}</td><td>Work {pid}</td><td>People</td>"
                f"<td>{kind} {minutes} minutes</td></tr>"
                for pid, kind, minutes, flag in items
            )
            + "</tbody></table></details>"
        )

    return page(
        "Program Schedule | IEEE BigData 2026",
        session(
            "D1S7",
            [("BigD1", "Regular", 25, ""), ("BigD2", "Short", 15, ""), ("SP44", "DEMO", 15, " DEMO")],
        )
        + session("I&amp;G-1", [("N67", "Regular", 25, "")]),
    )


@pytest.fixture(autouse=True)
def sample(monkeypatch):
    monkeypatch.setitem(tracks.SIZES, "mobicom", {"Summer Round": 1, "Winter Round": 1})
    monkeypatch.setitem(tracks.SIZES, "acml", {"Conference": 1})
    monkeypatch.setitem(
        tracks.SIZES,
        "bigdataconf",
        {"main regular": 1, "main short": 1, "main demo": 1, "industry regular": 1},
    )
    monkeypatch.setattr(sessions, "ACML_COUNTS", {"s8": 1, "s11": 1, "s12": 1})
    monkeypatch.setattr(sessions, "BIG_SESSIONS", {"main": 1, "industry": 1})


@pytest.mark.parametrize(
    ("key", "html", "expected"),
    [
        ("acml", acml, ["indexed"]),
        ("mobicom", mobicom, ["accepted", "accepted"]),
        ("bigdataconf", bigdata, ["indexed", "indexed", "secondary", "secondary"]),
    ],
)
def test_read_only_papers(key, html, expected):
    blob = html()
    rows = annual.parse(blob, key, 2026)
    assert {r["page_sha256"] for r in rows} == {sha256(blob).hexdigest()}
    records = list(tracks.records(rows, key, "Venue"))
    assert [r.status for r in records] == expected
    assert all(not r.abstract and not r.doi for r in records)
    if key == "acml":
        assert records[0].title == "Title & Number"
        assert records[0].link == "https://openreview.net/forum?id=abcde01234"
    if key == "mobicom":
        assert records[0].title == "Design & 0"
        rows[0]["title"] = "Substituted"
        with pytest.raises(ValueError, match="fingerprint"):
            list(tracks.records(rows, key, "Venue"))


@pytest.mark.parametrize(
    ("key", "body", "old", "new"),
    [
        ("acml", acml, b"Paper 7", b"Paper 9"),
        ("acml", acml, b"openreview.net", b"outside.invalid"),
        ("acml", acml, b"A16", b"B16"),
        ("acml", acml, b"A15", b"A12"),
        ("acml", acml, b"Journal", b"Conference"),
        ("mobicom", mobicom, b"Summer", b"Spring"),
        ("mobicom", mobicom, b"pauthors", b"other"),
        ("mobicom", mobicom, b"&amp; 0", b"&amp; 1"),
        ("bigdataconf", bigdata, b"N67", b"BigD67"),
        ("bigdataconf", bigdata, b"D1S7: ", b"D1S9: "),
        ("bigdataconf", bigdata, b"10:25", b"10:12"),
        ("bigdataconf", bigdata, b" DEMO</td>", b"</td>"),
        ("bigdataconf", bigdata, b"December 15", b"December 17"),
    ],
)
def test_changed_schedule(key, body, old, new):
    raw = body()
    assert old in raw
    with pytest.raises(ValueError):
        annual.parse(raw.replace(old, new, 1), key, 2026)


def test_acml_uses_existing_catalog():
    assert annual.venues({"pmlr": {"ACML": "Custom"}}) == {"acml": "Custom"}
    assert "acml" not in annual.venues({"pmlr": {}})
    assert annual.venues({"conf": {"acml": "Explicit"}, "pmlr": {"ACML": "Custom"}}) == {"acml": "Explicit"}
