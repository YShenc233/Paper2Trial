"""Synthetic collections for offline, reproducible ingestion checks."""

import gzip
import json
import pytest

from paper2trial import cli, index, pmlr, sources, streams, sync
from paper2trial import proceedings as p

PIN = "4" * 40
TREE = "5" * 40
BASE = b"""<collection id="2025.acl"><volume id="long">
<meta><year>2025</year><booktitle>Long Papers</booktitle></meta>
<paper id="0"><title>Preface</title></paper>
<paper id="1"><title>Grid <fixed-case>AI</fixed-case> &amp; Watts</title>
<abstract>Models for <i>disaggregation</i>, details on https://github.com/example/code</abstract>
<doi>10.18653/v1/2025.acl-long.1</doi></paper>
<paper id="2"><title>Former study</title><withdrawal/></paper>
</volume><volume id="short">
<meta><year>2025</year><booktitle>Short Papers</booktitle></meta>
<paper id="1"><title>Robust segments in long sequences</title></paper></volume>
<volume id="industry"><paper id="1"><title>Outside</title></paper></volume></collection>"""
BOOK = b"""<html><h1>Robotics: Science and Systems XXII</h1>
<a href="p001.html">Recover <em>events</em> from noisy mixtures</a>
<a href="https://example.org/p002.html">No</a></html>"""


def test_volume_identity():
    x = list(p.anthology(BASE, "acl", 2025))
    assert [v["status"] for v in x] == ["indexed", "withdrawn", "indexed"]
    assert x[0]["title"] == "Grid AI & Watts"
    assert "disaggregation," in x[0]["abstract"]
    assert x[2]["link"] == "https://aclanthology.org/2025.acl-short.1/"
    assert x[0]["doi"] == "10.18653/v1/2025.acl-long.1"


@pytest.mark.parametrize(
    "old,new",
    [
        (b"2025.acl", b"2025.naacl"),
        (b"<year>2025", b"<year>2026"),
        (b"Long Papers", b"Demonstrations"),
        (b'paper id="2"', b'paper id="1"'),
        (b"<collection", b"<!DOCTYPE collection><collection"),
        (b"</collection>", b""),
        (b"Former study", b""),
        (b"Former study", b"\x00"),
        (b'paper id="2"', b'paper id="0x"'),
    ],
)
def test_bad_collection(old, new):
    with pytest.raises(ValueError):
        list(p.anthology(BASE.replace(old, new), "acl", 2025))


def test_joint():
    xml = BASE.replace(b"2025", b"2024").replace(b".acl", b".lrec").replace(b'"long"', b'"main"')
    assert list(p.anthology(xml, "coling", 2024))[0]["id"] == "2024.lrec-main.1"
    with pytest.raises(ValueError):
        list(p.anthology(xml, "lrec", 2024))
    with pytest.raises(ValueError):
        list(p.anthology(xml, "other", 2024))


@pytest.mark.parametrize(
    "year,html",
    [(2025, BOOK), (2026, BOOK[:-8]), (2026, BOOK.replace(b"p001", b"index")), (2026, BOOK + BOOK)],
)
def test_bad_rss(year, html):
    with pytest.raises(ValueError):
        list(p.rss(html, year))


class Response:
    status_code = 200

    def __init__(self, url, value):
        self.url = url
        self.payload = value
        self.headers = {"Content-Length": str(len(value))}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def __iter__(self):
        return iter([self.payload])

    def iter_content(self, size):
        yield self.payload

    def raise_for_status(self):
        pass

    def json(self):
        return self.payload


class Fake:
    def __init__(self):
        self.calls = []
        self.xml = BASE
        self.listing = dict(
            sha=TREE,
            truncated=False,
            tree=[
                dict(type="blob", path="data/xml/2025.acl.xml"),
                dict(type="blob", path="data/xml/2025.acl-demo.xml"),
                dict(type="tree", path="data/xml/2024.acl.xml"),
            ],
        )

    def get(self, url, **kwargs):
        self.calls.append(url)
        if url.endswith("/commits/master"):
            return Response(url, dict(sha=PIN, commit=dict(tree=dict(sha=TREE))))
        if url.endswith("/git/trees/" + TREE):
            return Response(url, self.listing)
        if url.endswith("/rss22/"):
            return Response(url, BOOK)
        if url.endswith("/" + PIN + "/data/xml/2025.acl.xml"):
            return Response(url, self.xml)
        raise AssertionError(url)


def test_revisions(tmp_path):
    client = Fake()
    assert p.catalog("master", client) == (PIN, {("acl", 2025)})
    assert p.catalog(PIN, client) == (PIN, None)
    client.listing["truncated"] = True
    with pytest.raises(ValueError):
        p.catalog("master", client)
    client.listing.update(truncated=False, sha=PIN)
    with pytest.raises(ValueError):
        p.catalog("master", client)
    with pytest.raises(ValueError):
        p.catalog("../main", client)
    with pytest.raises(ValueError):
        p.snapshot(tmp_path, "acl", 2025, session=client)
    with pytest.raises(ValueError):
        p.snapshot(tmp_path, "rss", 2018, session=client)
    assert len(client.calls) == 6


def test_cache_and_rollback(tmp_path):
    s = Fake()

    def pull(**kw):
        return p.snapshot(tmp_path, "acl", 2025, revision=PIN, session=s, **kw)

    a = pull()
    before = a.read_bytes()
    assert pull() == a and len(s.calls) == 1
    s.xml = b"<bad/>"
    with pytest.raises(ValueError):
        pull(refresh=True)
    assert before == a.read_bytes() and not list(a.parent.glob("*.part"))
    records = list(p.records(a, "acl", "ACL", 2025))
    assert [v.venue for v in records] == ["ACL"] * 3
    with pytest.raises(ValueError):
        list(p.records(a, "naacl", "NAACL", 2025))
    b = p.snapshot(tmp_path, "rss", 2026, session=s)
    first = list(p.records(b, "rss", "RSS", 2026))
    assert len(first) == 1 and "noisy mixtures" in first[0].title
    assert first[0].link == "https://roboticsproceedings.org/rss22/p001.html"
    row = json.loads(gzip.decompress(b.read_bytes()))
    row["link"] = "https://example.com/"
    b.write_bytes(gzip.compress(json.dumps(row).encode()))
    with pytest.raises(ValueError):
        list(p.records(b, "rss", "RSS", 2026))


def test_end_to_end(tmp_path, monkeypatch):
    s = Fake()
    monkeypatch.setattr(sync.fetch, "client", lambda: s)
    monkeypatch.setattr(sync.time, "sleep", lambda _: None)
    args = cli.parser().parse_args(
        [
            "--home",
            str(tmp_path),
            "sync",
            "--years",
            "2025:2026",
            "--rss",
            "--anthology",
            "--venue",
            "RSS",
            "--venue",
            "ACL",
        ]
    )
    res = cli.run(args)
    assert res == {"states": {"ready": 2, "not-listed": 1, "failed": 1}, "errors": 1}
    saved = json.loads((tmp_path / "latest-sync.json").read_bytes())
    assert saved["anthology_revision"] == PIN
    assert saved["results"][1]["part"] == "proceedings/rss/2025"
    assert saved["results"][1]["state"] == "failed"
    parts = list(p.partitions(tmp_path / "snapshots", {2025, 2026}, streams.scope()["conf"]))
    assert len(parts) == 2
    db = index.connect(tmp_path / "library.sqlite3")
    try:
        assert len(index.build(db, tmp_path / "snapshots", {2025, 2026}, archive=False)) == 2
        assert db.execute("select count(*) from inputs").fetchone()[0] == 2
    finally:
        db.close()
    s.calls.clear()
    again = sync.sync(tmp_path, [2025], names=["ACL"], anthology=PIN)
    assert again["errors"] == 0 and not s.calls
    x = sync.sync(tmp_path, [2024], names=["LREC"], anthology=PIN)
    assert x["results"] == [{"part": "proceedings/lrec/2024", "state": "joint", "under": "COLING"}]
    y = sync.sync(tmp_path, [2025], names=["ACL"], anthology="invalid")
    assert y["errors"] == 1 and not s.calls


@pytest.mark.parametrize(
    "stream,book,secondary",
    [
        ("acl", "ACL (1)", False),
        ("acl", "ACL (2)", False),
        ("acl", "ACL (3)", True),
        ("acl", "ACL (Long Papers)", False),
        ("acl", "ACL (Industry Track)", True),
        ("siggrapha", "SIGGRAPH Asia", False),
        ("lrec", "LREC", False),
    ],
)
def test_streams(stream, book, secondary):
    assert sources.proceedings(stream, book) == (stream, secondary)
    assert stream in streams.scope()["conf"]


@pytest.mark.parametrize(
    "name,slug,yr",
    [
        ("Machine Learning for Healthcare", "MLHC", 2023),
        ("Learning for Dynamics and Control", "L4DC", 2022),
        ("Conference on Parsimony and Learning", "CPAL", 2024),
        ("AutoML-Conf", "AutoML", 2022),
    ],
)
def test_exact_series(name, slug, yr):
    text = f'<li><a href="v7/"><b>Volume 7</b></a>Proceedings of {name} {yr}</li>'
    assert pmlr.volumes(text, {slug: slug}) == {(slug, yr): 7}
    assert pmlr.volumes(text.replace(name, "Workshop " + name), {slug: slug}) == {}
