from collections import Counter
from contextlib import closing
import gzip
import json

import pytest

from paper2trial import index
from paper2trial.coverage import coverage
from paper2trial.rank import Task, rank
from paper2trial.sources import Record, _status, dblp, repos, web_url, norm, journal
from paper2trial.streams import scope
from paper2trial.topics import corpus
from paper2trial.views import export_search


def rec(title, **kwargs):
    context = dict(
        source="dblp", external="db/a", venue="V", year=2025, status="indexed", link="https://example.org"
    )
    return Record(title=title, **(context | kwargs))


@pytest.fixture
def db(tmp_path):
    with closing(index.connect(tmp_path / "lib.db")) as connection:
        yield connection


def test_html_and_slug_safety():
    assert repos("URL https://github.com/Org/code.git. https://github.com/Org/code/issues") == ["Org/code"]
    assert (
        repos("https://github.com/topics/example github.com.example.org/a/b https://evilgithub.com/a/b")
        == []
    )
    assert repos("https://notgithub.com/a/b https://github.com/owner/../repo") == []
    assert not web_url("javascript:alert(1)")
    assert not web_url("https://example.org\\@other.test/path")
    assert not web_url("https://user@example.org")
    assert norm("Single-channel 负载!") == norm("single channel 负载.")


@pytest.mark.parametrize(
    "decision,track,expected",
    [
        ("Withdraw", "main", "withdrawn"),
        ("Desk Reject", "main", "rejected"),
        ("Oral", "workshop_xyz", "secondary"),
        ("Poster", "main", "accepted"),
        ("Poster", "", "secondary"),
        ("Future", "main", "unverified"),
        ("Findings", "main", "secondary"),
    ],
)
def test_status(decision, track, expected):
    assert _status(decision, track) == expected


def test_reconcile_and_block(tmp_path, db):
    title = "Energy disaggregation with a time-series learner"
    path = tmp_path / "paperlists" / "iclr2025.json"
    path.parent.mkdir()
    sample = [
        dict(
            title=title,
            status="Poster",
            track="main",
            abstract="Normalization in time series.",
            github="https://github.com/example/lead",
            id="t",
        ),
        dict(title=title, status="Reject", track="main", id="r", github="https://github.com/no/reject"),
        dict(title="Energy disaggregation for images", status="Oral", track="workshop", id="x"),
    ]
    path.write_text(json.dumps(sample))
    changes = index.build(db, tmp_path, {2025})
    assert sum(changes.values()) == 3
    assert index.build(db, tmp_path, {2025}) == {}
    task = Task("power", ["energy disaggregation"], ["time series"], {"stability": ["normalization"]})
    response = rank(db, task, code="linked")
    assert response["returned"] == 1
    assert response["items"][0]["repositories"][0]["repo"] == "example/lead"
    assert rank(db, task, code="licensed")["returned"] == 0
    assert rank(db, task, include_secondary=True)["returned"] == 2
    assert not rank(db, Task("x", ["energy disaggregation"], block=["learner"]))["items"]
    assert coverage(db)["totals"]["rejected"] == 1
    path.write_text(json.dumps(sample[1:]))
    index.build(db, tmp_path, {2025})
    assert not rank(db, task)["items"]
    assert db.execute("SELECT count(*) FROM links").fetchone()[0] == 1


def test_stream_entities_track_and_truncation(tmp_path):
    content = """<?xml version="1.0" encoding="ISO-8859-1"?>
<!DOCTYPE dblp SYSTEM "never-fetched.dtd"><dblp>
<inproceedings key="conf/kdd/one"><title>Trace &amp; <i>Power</i>.</title>
<year>2025</year><booktitle>KDD</booktitle><ee>https://doi.org/10.1111/EX.2</ee></inproceedings><inproceedings key="conf/kdd/two"><title>Tiny.</title><year>2025</year><booktitle>Demo@KDD</booktitle></inproceedings>
<article key="journals/tsg/three"><title>Énergie.</title><year>2024</year><journal>TSG</journal></article>
</dblp>"""
    path = tmp_path / "release.gz"
    path.write_bytes(gzip.compress(content.encode("latin1")))
    counts = Counter()
    records = list(dblp(path, scope(), {2024, 2025}, counts))
    assert len(records) == 3
    assert records[0].title == "Trace & Power"
    assert records[0].doi == "10.1111/ex.2"
    assert records[1].status == "secondary"
    assert records[2].title == "Énergie"
    assert not list(dblp(path, scope(), {2022}))
    path.write_bytes(gzip.compress(content[:-10].encode("latin1")))
    with pytest.raises(ValueError):
        list(dblp(path, scope(), {2025}))


def test_identifiers_and_merge(db):
    x = rec("A long title for an energy disaggregation paper", doi="https://doi.org/10.1234/ex.1")
    y = rec(
        x.title,
        source="copilot",
        external="other",
        status="accepted",
        abstract="Specific long abstract",
        doi="https://link.springer.com/chapter/10.1234/EX.1",
    )
    z = rec(x.title, source="curated", external="manual", link="https://example.net/method")
    for j, v in enumerate([x, y, z]):
        index._upsert(db, str(j), "hash", [v])
    index.materialize(db)
    paper = db.execute("SELECT * FROM works").fetchone()
    assert paper["status"] == "accepted" and paper["evidence_count"] == 3
    assert paper["doi_count"] == 1 and paper["link"] == z.link and paper["abstract"] == y.abstract
    index._upsert(
        db, "conflict", "hash", [rec(x.title, doi="10.2345/different", code="github.com/owner/new")]
    )
    index.materialize(db)
    assert not rank(db, Task("N", ["energy disaggregation"]), code="linked")["items"]


def test_transaction_preserves_old_library(tmp_path, db):
    path = tmp_path / "user.jsonl"
    row = dict(
        external="1",
        title="Energy disaggregation",
        venue="Example",
        year=2025,
        status="journal",
        link="https://example.org/paper",
    )
    path.write_text(json.dumps(row))
    index.build(db, tmp_path, {2025}, additions=[path])
    path.write_text(json.dumps(row) + "\n{")
    with pytest.raises(ValueError):
        index.build(db, tmp_path, {2025}, additions=[path])
    assert len(rank(db, Task("power", ["energy disaggregation"]))["items"]) == 1


def test_scope_and_topics_sampling(db):
    items = [rec(f"Electricity disaggregation trial {i}", external=str(i)) for i in range(40)]
    index._upsert(db, "base", "hash", items)
    index.materialize(db)
    a, sa = corpus(db, limit=12)
    b, sb = corpus(db, limit=12)
    assert a == b == 40 and [x["work"] for x in sa] == [x["work"] for x in sb]
    report = coverage(db, catalog={"conf": {"v": "V", "empty": "Unknown"}}, years=[2024, 2025])
    assert report["empty_cells"] == 3 and report["totals"]["public"] == 40


def test_escaped_report(tmp_path, db):
    item = rec('Energy disaggregation </script><img onerror="bad">', link="javascript:x")
    index._upsert(db, "part", "hash", [item])
    index.materialize(db)
    result = rank(db, Task("<script>probe", ["energy disaggregation"]))
    export_search(result, tmp_path)
    page = (tmp_path / "papers.html").read_text(encoding="utf8")
    assert "<img onerror" not in page and "<script>probe" not in page
    assert "javascript:x" not in page and "&lt;img" in page


def test_journal_missing_title_and_year(tmp_path):
    p = tmp_path / "sample.gz"
    payload = {
        "title": ["Measured power"],
        "DOI": "10.1234/slug",
        "type": "journal-article",
        "published": {"date-parts": [[2024]]},
        "container-title": ["Example"],
    }
    p.write_bytes(gzip.compress((json.dumps(payload) + "\n").encode()))
    assert next(iter(journal(p, "Example", 2024))).doi == "10.1234/slug"
    with pytest.raises(ValueError):
        list(journal(p, "Example", 2023))
