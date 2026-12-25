"""Small synthetic lists with no network or paper downloads."""

from contextlib import closing
from hashlib import sha256
from html import escape
import gzip
import json

import pytest
import requests

from paper2trial import annual, fetch, program_tracks as tracks, sync
from paper2trial.index import build, connect

SIZES = {
    "corl": {"poster": 1, "oral and poster": 1, "spotlight and poster": 1},
    "icdm": {"research short": 1, "applied long": 1},
}
CO = "<title>CoRL 2026 - Accepted Papers</title>"
DM = "<title>IEEE International Conference on Data Mining 2026 (ICDM 2026) IEEE ICDM 2026</title>"


def robot_program():
    talks = ""
    posters = ""
    for i, (title, code, label) in enumerate(
        [("CO<sub>2</sub> &amp; local", "O1", "Oral"), ("Robust", "S1", "Spotlight"), ("Timing", "", "")], 1
    ):
        link = f'<a href="https://openreview.net/forum?id=Id0000000{i}" target="_blank" rel="noopener">{title}</a>'
        badge = ""
        if label:
            badge = f'<a class="badge {label.lower()}" href="#sess-{code.lower()}">{label} {code}</a>'
            talks += (
                f'<section class="session" data-sess="{code}">'
                f'<h3 id="sess-{code.lower()}" class="{label.lower()}">{code}</h3>'
                f'<li class="paper">{link}<div><a href="#post-p1">Poster Session 1</a> · No. {i}</div></li>'
                "</section>"
            )
        posters += (
            f'<tr class="paper"><td class="num">{i}</td><td>{link}</td><td class="also">{badge}</td></tr>'
        )
    return (
        "<html>"
        + CO
        + '<p class="sub">3 accepted papers &middot; 1 orals &middot; 1 spotlights &middot; 3 posters &middot; city</p>'
        + talks
        + '<section class="session poster" id="post-p1">'
        + posters
        + "</section></html>"
    )


def outer(inner):
    return (f'<html>{CO}<div data-code="{escape(inner)}"></div><script>ignore()</script></html>').encode()


def mining_program():
    groups = ""
    for code, track, fmt, key in (
        ("S1", "research", "short", "DM102"),
        ("L2", "applied", "long", "DM1024"),
    ):
        groups += (
            f'<details class="sd-session" id="{code}" data-session-id="{code}" data-track="{track}" data-format="{fmt}" open>'
            f'<span class="sd-session-code">{code}</span>'
            f'<span class="sd-track sd-track-{track}">{track.title()} Track</span>'
            f'<span class="sd-format">{fmt.title()} · 1 papers</span>'
            f'<tr data-paper-id="{key}" id="paper-{key}"><td class="sd-paper-id">{key}</td>'
            f'<td class="sd-paper-title">Data &amp; {track}</td></tr></details>'
        )
    return f"<html>{DM}<strong>2 sessions · 2 papers</strong>{groups}</html>"


def payload(slug):
    return outer(robot_program()) if slug == "corl" else mining_program().encode()


@pytest.fixture
def small(monkeypatch):
    for slug, obj in SIZES.items():
        monkeypatch.setitem(tracks.SIZES, slug, obj)


@pytest.mark.parametrize("slug", SIZES)
def test_sync_and_reload(monkeypatch, tmp_path, small, slug):
    raw = payload(slug)
    visited = []

    class Client:
        def get(self, url, **opts):
            assert url == tracks.PAGES[slug] and not opts["allow_redirects"]
            visited.append(url)
            res = requests.Response()
            res.url = url
            res.status_code = 200
            res._content = raw
            res._content_consumed = True
            return res

    monkeypatch.setattr(fetch, "client", lambda: Client())
    catalog = {"conf": {slug: "Venue"}}
    for _ in range(2):
        assert not sync.sync(tmp_path, {2026}, programs=True, catalog=catalog)["errors"]
    assert visited == [tracks.PAGES[slug]]
    with closing(connect(tmp_path / "library.sqlite3")) as db:
        expected = sum(SIZES[slug].values())
        for counts in ({f"programs/{slug}/2026": expected}, {}):
            assert build(db, tmp_path / "snapshots", {2026}, catalog=catalog) == counts
        rows = list(db.execute("select title,link,detail,status from evidence"))
        assert len(rows) == expected
        assert {r["detail"] for r in rows} == set(SIZES[slug])
        if slug == "corl":
            assert {r["status"] for r in rows} == {"accepted"}
            assert {r["title"] for r in rows} == {"CO2 & local", "Robust", "Timing"}
            assert all(r["link"].startswith("https://openreview.net/forum?id=Id") for r in rows)
        else:
            assert {r["status"] for r in rows} == {"indexed"}
            assert {r["title"] for r in rows} == {"Data & research", "Data & applied"}
            assert {r["link"] for r in rows} == {
                tracks.PAGES[slug] + "#paper-" + k for k in ["DM102", "DM1024"]
            }
    cache = gzip.decompress((tmp_path / f"snapshots/programs/{slug}_2026.jsonl.gz").read_bytes())
    assert sha256(raw).hexdigest().encode() in cache and b"ignore()" not in cache


@pytest.mark.parametrize("slug", SIZES)
def test_small_pages_are_not_complete(slug):
    with pytest.raises(ValueError):
        annual.parse(payload(slug), slug, 2026)


@pytest.mark.parametrize(
    "old,new",
    [
        ("3 accepted", "13 accepted"),
        ("1 orals", "2 orals"),
        ("3 posters", "30 posters"),
        ('data-sess="O1"', 'data-sess="O2"'),
        ('class="oral"', 'class="other"'),
        ('href="#sess-o1"', 'href="#sess-o3"'),
        ("Oral O1", "Spotlight S1"),
        ("No. 1", "No. 2"),
        ("#post-p1", "#post-p2"),
        (">1</td>", ">2</td>"),
        ("Id00000001", "Id00000003"),
        ("Id00000003", "Id00000001"),
        ("Robust", "Conflicting"),
        ("Timing", "robust"),
        ("Timing", "<a>Bad</a>"),
        ("Timing", "  "),
        ("Timing", "https://openreview.net/forum?id=extra"),
        ("https://openreview.net", "https://example.org"),
        ("Accepted Papers", "Submissions"),
        ("</html>", ""),
        ("</li>", ""),
        ("</section>", ""),
        ("</tr>", ""),
    ],
)
def test_corl_drift(small, old, new):
    body = robot_program()
    assert old in body
    with pytest.raises(ValueError):
        annual.parse(outer(body.replace(old, new, 1)), "corl", 2026)


@pytest.mark.parametrize("prefix", [b"aria-", b"data-", b'data-code="duplicate" '])
def test_only_one_embedded_program(small, prefix):
    with pytest.raises(ValueError):
        annual.parse(payload("corl").replace(b"data-code=", prefix + b"data-code=", 1), "corl", 2026)


def test_scripts_are_not_metadata(small):
    inner = robot_program().replace(
        "</html>", '<script>window.open("https://openreview.net/forum?id=link")</script></html>'
    )
    raw = outer(inner).replace(b"</html>", b'<script data-code="unused">ignore()</script></html>')
    assert len(annual.parse(raw, "corl", 2026)) == 3


@pytest.mark.parametrize(
    "old,new",
    [
        ("2026", "2027"),
        ("2 sessions", "1 sessions"),
        ("2 papers", "3 papers"),
        ('data-session-id="S1"', 'data-session-id="L1"'),
        ('data-format="short"', 'data-format="long"'),
        ('data-track="research"', 'data-track="applied"'),
        (">Research Track<", ">Applied Track<"),
        (">S1<", ">L1<"),
        ("1 papers", "2 papers"),
        ('DM102"', 'DM103"'),
        (">DM102<", ">DM103<"),
        ("Data &amp; research", "Data &amp; Applied"),
        ("Data &amp; research", '<img src="/x">'),
        ("</details>", ""),
        ("</tr>", ""),
    ],
)
def test_icdm_drift(small, old, new):
    body = mining_program()
    assert old in body
    with pytest.raises(ValueError):
        annual.parse(body.replace(old, new, 1).encode(), "icdm", 2026)


@pytest.mark.parametrize(
    "slug,key,value",
    [
        ("corl", "forum", "Id00000003"),
        ("icdm", "forum", "Id00000003"),
        ("icdm", "abstract", "Unverified"),
        ("corl", "page_sha256", "1" * 64),
        ("corl", "id", "other"),
        ("icdm", "id", "/link"),
        ("icdm", "track", "research long"),
        ("corl", "track", "poster"),
    ],
)
def test_reject_changed_snapshot(small, tmp_path, slug, key, value):
    rows = annual.parse(payload(slug), slug, 2026)
    assert rows[0][key] != value
    rows[0][key] = value
    path = tmp_path / "list.jsonl.gz"
    with gzip.open(path, "wt", encoding="utf8") as stream:
        for row in rows:
            stream.write(json.dumps(row) + "\n")
    with pytest.raises(ValueError):
        list(annual.records(path, slug, "Venue", 2026))
