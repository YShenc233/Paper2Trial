import gzip
import json
from hashlib import sha256

import pytest

from paper2trial import annual, fetch, program_tracks as tracks, sync
from paper2trial.index import build, connect

EVENT = "01234567-1234-1234-1234-123456789abc"
ID = "https://doi.org/10.1145/3799682.3841112"


def page(title, main):
    return f"<html><title>{title}</title>{main}</html>".encode()


def icse():
    return page(
        "ICSE 2026 - Research Track - ICSE 2026",
        f'<a href="#" data-event-modal="{EVENT}">Listing outside</a>'
        '<h3>Accepted Papers</h3><table class="table table-condensed"><tr><th>Title</th></tr>'
        f'<tr><td><span data-event-star="{EVENT}"></span></td><td><a href="#" data-event-modal="{EVENT}">'
        'Topic &amp; Benchmark<span class="pull-right">Award</span></a></td></tr></table>',
    )


def automl():
    html = ""
    for i, t in enumerate(
        ["ABCD Track", "Methods Track", "Late-Breaking Abstract Track", "Hot-Off-the-Press Track"]
    ):
        html += f'<h2 class="wp-block-heading">{t}</h2>'
        html += f'<p class="wp-block-paragraph"><strong>ID 3: Project {i}</strong><br>People'
        html += f'<a class="ap-or" href="https://openreview.net/forum?id=abcd0123z{i}">OpenReview</a></p>'
    return page("Accepted Papers &#8211; AutoML 2026", html)


def cikm():
    items = ""
    for i, track in enumerate(["FULL", "RESOURCE"]):
        pid = tracks.CIKM_PREFIX[track]
        doi = ID[:-1] + str(i)
        items += (
            f'<div class="paper" data-pid="{pid}341"><div class="prow">'
            f'<span class="badge b-reg" title="test">{track}</span>'
            f'<a class="ptitle plink" href="https://www.google.com/url?q={doi}&amp;signature=omit">Topic {i}</a>'
            f'<div class="abstxt">p &lt; 0.1 example {i}</div></div></div>'
        )
    return page(
        "CIKM 2026 — Conference Program",
        items + '<div class="paper"><span class="badge b-w">WORKSHOP</span></div>',
    )


def mm():
    def paper(number):
        return dict(
            paper_id=f"mfp{number}",
            title=f"Title {number}",
            emails=["demo@example.org"],
            track="Main Track",
            abstract="text",
        )

    return json.dumps(
        dict(
            days=[1, 2, 3, 4, 5],
            entries=[
                dict(type="oral", papers=[paper("1111")]),
                dict(type="poster", papers=[paper("1111"), paper("0123")]),
                dict(type="poster", papers=[dict(track="BNI")]),
                dict(type="workshop", papers=None),
            ],
        )
    ).encode()


SAMPLES = {"mm": mm, "cikm": cikm, "automl": automl, "icse": icse}
SMALL = {
    "mm": {"poster": 1, "oral and poster": 1},
    "cikm": {"FULL": 1, "RESOURCE": 1},
    "automl": {"ABCD Track": 1, "Methods Track": 1},
    "icse": {"Research Track": 1},
}


@pytest.fixture
def subset(monkeypatch):
    monkeypatch.setattr(tracks, "SIZES", SMALL)


@pytest.mark.parametrize("slug", SAMPLES)
def test_program_to_catalog(subset, slug, tmp_path, monkeypatch):
    import requests

    payload = SAMPLES[slug]()
    calls = []

    class Client:
        def get(self, url, **kw):
            assert url == tracks.PAGES[slug] and kw["allow_redirects"] is False
            calls.append(url)
            r = requests.Response()
            r.status_code = 200
            r.url = url
            r._content = payload
            r._content_consumed = True
            return r

    monkeypatch.setattr(fetch, "client", lambda: Client())
    options = dict(programs=True, catalog={"conf": {slug: "Venue"}})
    for _ in range(2):
        assert not sync.sync(tmp_path, {2026}, **options)["errors"]
    assert calls == [tracks.PAGES[slug]]
    folder = tmp_path / "snapshots"
    path = folder / f"programs/{slug}_2026.jsonl.gz"
    cache = gzip.decompress(path.read_bytes())
    for token in [
        b"signature",
        b"emails",
        b"example.org",
        b"Award",
        b"Listing outside",
        b"WORKSHOP",
        b"Project 2",
    ]:
        assert token not in cache
    assert sha256(payload).hexdigest().encode() in cache
    count = sum(SMALL[slug].values())
    with connect(tmp_path / "library.sqlite3") as db:
        assert build(db, folder, {2026}, catalog=options["catalog"]) == {f"programs/{slug}/2026": count}
        assert not build(db, folder, {2026}, catalog=options["catalog"])
        records = list(db.execute("select title,link,status,abstract,detail from evidence"))
        assert len(records) == count
        if slug == "icse":
            assert records[0]["title"] == "Topic & Benchmark"
            assert records[0]["status"] == "accepted"
        elif slug == "automl":
            assert {r["status"] for r in records} == {"accepted"}
            assert all(r["link"].startswith("https://openreview.net/forum?id=") for r in records)
        elif slug == "mm":
            assert {r["detail"] for r in records} == {"poster", "oral and poster"}
            assert all(r["status"] == "indexed" and r["link"] == tracks.MM_PROGRAM for r in records)
        else:
            assert {r["status"] for r in records} == {"indexed", "secondary"}
            assert all(
                r["link"].startswith("https://doi.org/") and "p < 0.1" in r["abstract"] for r in records
            )


@pytest.mark.parametrize("slug", SAMPLES)
def test_do_not_accept_an_incomplete_program(slug):
    with pytest.raises(ValueError):
        annual.parse(SAMPLES[slug](), slug, 2026)


@pytest.mark.parametrize(
    ("slug", "key", "value"),
    [
        ("icse", "id", "not-a-uuid"),
        ("icse", "abstract", "injected"),
        ("mm", "forum", "unlisted"),
        ("mm", "track", "Workshop"),
        ("automl", "forum", "../../bad"),
        ("cikm", "doi", "https://example.org/"),
        ("cikm", "id", "cfp/123"),
        ("mm", "title", " "),
        ("icse", "page_sha256", "0"),
    ],
)
def test_cache_rechecked(subset, slug, key, value, tmp_path):
    rows = annual.parse(SAMPLES[slug](), slug, 2026)
    rows[0][key] = value
    path = tmp_path / "x.gz"
    with gzip.open(path, "wt", encoding="utf8") as f:
        for item in rows:
            f.write(json.dumps(item) + "\n")
    with pytest.raises(ValueError):
        list(annual.records(path, slug, "Target", 2026))


@pytest.mark.parametrize(
    ("slug", "old", "new"),
    [
        ("mm", b"Title 1111", b"Conflict"),
        ("cikm", b"3799682", b"0000000"),
        ("cikm", b"google.com", b"other.example"),
        ("automl", b"Methods Track", b"Reports"),
        ("automl", b"openreview.net", b"other.example"),
        ("icse", b'star="01234567-', b'star="11234567-'),
        ("icse", b"Accepted Papers", b"Submissions"),
    ],
)
def test_drift_rejected(subset, slug, old, new):
    raw = SAMPLES[slug]()
    raw = raw.replace(old, new, 1)
    with pytest.raises(ValueError):
        annual.parse(raw, slug, 2026)


def test_poster_required(subset):
    body = json.loads(mm())
    del body["entries"][1]["papers"][0]
    with pytest.raises(ValueError, match="poster"):
        annual.parse(json.dumps(body).encode(), "mm", 2026)
