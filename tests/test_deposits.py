"""Artificial metadata, no external downloads."""

import json
import sqlite3
from unittest.mock import MagicMock
import pytest

from paper2trial import deposits as d
from paper2trial.trials import digest

TITLE = "Household transfer over admissible training intervals"
PAPER = "10.1234/abc.5"
VERSION = "10.5281/zenodo.100"
PARENT = "10.5281/zenodo.99"


def edge(kind, value):
    return {"relatedIdentifierType": "DOI", "relationType": kind, "relatedIdentifier": value}


def item(key=VERSION, title="Code for " + TITLE, links=()):
    return {
        "id": key,
        "type": "dois",
        "attributes": {
            "doi": key,
            "titles": [{"title": title}],
            "state": "findable",
            "types": {"resourceTypeGeneral": "Software"},
            "version": "release",
            "relatedIdentifiers": links,
            "rightsList": [{"rightsIdentifier": "mit"}],
            "url": "https://untrusted.invalid/path",
        },
    }


def response(obj):
    r = MagicMock()
    s = r.__enter__.return_value
    s.status_code = 200
    s.iter_content.return_value = [json.dumps(obj).encode()]
    return r


def results(*items, total=None):
    return response(dict(data=items, meta=dict(total=len(items) if total is None else total)))


def zen():
    return dict(
        id="100",
        doi=VERSION,
        conceptdoi=PARENT,
        metadata={
            "title": "Code for " + TITLE,
            "resource_type": {"type": "software"},
            "access_right": "open",
            "license": {"id": "mit-license"},
        },
        files=[
            dict(
                key="code.zip",
                size=175,
                checksum="md5:" + "a" * 32,
                links={"self": "https://other.invalid"},
            )
        ],
    )


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(d.time, "sleep", lambda t: None)


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "library.sqlite3"
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute(
        "create table works(work text,title text,doi text,doi_count int,status text,year int,venue text)"
    )
    for i, title, doi, cnt, status in [
        ("1", TITLE, PAPER, 1, "indexed"),
        ("2", TITLE + " II", "", 0, "indexed"),
        ("3", TITLE, PAPER, 2, "accepted"),
        ("4", "Withdrawn: " + TITLE, PAPER, 1, "journal"),
        ("5", TITLE, PAPER, 1, "rejected"),
        ("6", "A B", "", 0, "accepted"),
    ]:
        conn.execute("insert into works values(?,?,?,?,?,2026,'venue')", (i, title, doi, cnt, status))
    conn.commit()
    yield conn, path
    conn.close()


def rank():
    return {
        "items": [{"work": "1", "title": TITLE, "doi": PAPER, "private": "do not send"}],
        "prompt": "local research problem",
    }


def test_preview_is_offline(db, tmp_path, monkeypatch):
    monkeypatch.setattr(d.fetch, "client", lambda: pytest.fail("offline"))
    out = tmp_path / "plan"
    v = d.run(db[1], rank(), None, out, "zh")
    report = json.loads((out / "deposits.json").read_bytes())
    assert v["planned"] == 2 and v["requested"] == 0 and not report["online"]
    assert (out / "deposits.html").is_file()
    assert report.pop("pin") == digest(report)
    assert "local research" not in str(report) and "do not send" not in str(report)
    with pytest.raises(ValueError, match="fresh"):
        d.run(db[1], rank(), None, out, "en")
    with pytest.raises(ValueError, match="online"):
        d.run(db[1], rank(), None, tmp_path / "other", "zh", files=True)


@pytest.mark.parametrize(
    "change", [{"work": "no-such"}, {"title": "altered"}, {"work": "5"}, {"doi": "10.5512/different"}]
)
def test_index_consistency(db, change):
    r = rank()
    r["items"][0].update(change)
    with pytest.raises(ValueError):
        d.plan(db[0], r)


@pytest.mark.parametrize("n", [0, 2, 21])
def test_bounds_and_duplicate(db, n):
    with pytest.raises(ValueError):
        d.plan(db[0], {"items": rank()["items"] * n})


def test_skips(db):
    rows = [dict(x) for x in db[0].execute("select * from works where work in ('3','4','6')")]
    plan = d.plan(db[0], {"items": rows})
    assert all(p["skip"] and not p["queries"] for p in plan["papers"])
    s = MagicMock()
    assert d.collect(plan, s)["summary"]["skipped"] == 3
    s.get.assert_not_called()


def test_parent_and_version_not_double_counted(db, tmp_path):
    concept = item(PARENT, links=[edge("HasVersion", VERSION)])
    archive = item(links=[edge("IsVersionOf", PARENT), edge("IsSupplementTo", PAPER)])
    client = MagicMock()
    client.get.side_effect = [results(archive), results(concept, archive), response(zen())]
    report = d.collect(d.plan(db[0], rank()), client, files=True)
    assert [c.args[0] for c in client.get.call_args_list] == [d.API, d.API, d.ZENODO + "100"]
    assert all(c.kwargs["allow_redirects"] is False for c in client.get.call_args_list)
    assert report["summary"]["leads"] == report["summary"]["concepts"] == 1
    assert report["inventories"][VERSION]["files"] == [
        dict(name="code.zip", bytes=175, checksum="md5:" + "a" * 32)
    ]
    assert {m["state"] for m in report["matches"]} == {"linked", "concept"}
    assert "untrusted.invalid" not in str(report)
    d.export(report, tmp_path, "zh")
    html = (tmp_path / "deposits.html").read_text(encoding="utf8")
    assert "版本总入口" in html and "code.zip" not in html and "https://doi.org/" in html


def test_title_clash_and_weak_reference():
    p = dict(work="a", doi=PAPER, title=TITLE, skip="")
    r = d._record(item())
    exact, records = d.resolve([p], {"q": dict(records=[r])})
    assert exact[0]["state"] == "title" and len(records) == 1
    two, _ = d.resolve([p, dict(p, work="b", doi="")], {"q": dict(records=[r])})
    assert [x["state"] for x in two] == ["ambiguous"] * 2
    mention = d._record(item(title="Notes", links=[edge("References", PAPER)]))
    weak, _ = d.resolve([p], {"q": dict(records=[mention])})
    assert weak[0]["state"] == "mention"
    changes, _ = d.resolve(
        [p], {"one": dict(records=[r]), "two": dict(records=[dict(r, version="changed")])}
    )
    assert changes[0]["state"] == "ambiguous"
    for kind in ["Requires", "IsVersionOf", "IsSupplementedBy"]:
        assert d.pair(p, d._record(item(title="Unrelated", links=[edge(kind, PAPER)]))) == []


def test_embedded_html_only_text(tmp_path):
    row = dict(work="a", title="<svg onload=none> " + TITLE, doi="", queries=["x"], skip="")
    prepared = dict(papers=[row])
    client = MagicMock()
    client.get.return_value = results(item(title=row["title"]))
    d.export(d.collect(prepared, client), tmp_path)
    s = (tmp_path / "deposits.html").read_text(encoding="utf8")
    assert "<svg" not in s and "&lt;svg" in s


@pytest.mark.parametrize(
    "field,value",
    [
        ("doi", PARENT),
        ("state", "draft"),
        ("types", {"resourceTypeGeneral": "Dataset"}),
        ("titles", []),
    ],
)
def test_nonsummary_registrations(db, field, value):
    obj = item()
    obj["attributes"][field] = value
    client = MagicMock()
    client.get.side_effect = [results(obj), results()]
    report = d.collect(d.plan(db[0], rank()), client)
    assert report["summary"]["errors"] == 1 and not report["matches"]


@pytest.mark.parametrize("mode", ["id", "parent", "checksum", "size", "title", "dir", "double", "type"])
def test_zenodo_revalidation(mode):
    v = zen()
    if mode == "id":
        v["id"] = 101
    if mode == "parent":
        v["conceptdoi"] = "10.5281/zenodo.50"
    if mode == "checksum":
        v["files"][0]["checksum"] = "none"
    if mode == "size":
        v["files"][0]["size"] = True
    if mode == "title":
        v["metadata"]["title"] = "unrelated"
    if mode == "dir":
        v["files"][0]["key"] = "../a"
    if mode == "double":
        v["files"] *= 2
    if mode == "type":
        v["metadata"]["resource_type"]["type"] = "dataset"
    s = MagicMock()
    s.get.return_value = response(v)
    with pytest.raises(ValueError):
        d.inventory(s, d._record(item(links=[edge("IsVersionOf", PARENT)])))


def test_closed_record_no_file_access():
    v = zen()
    v["metadata"]["access_right"] = "restricted"
    s = MagicMock()
    s.get.return_value = response(v)
    assert d.inventory(s, d._record(item()))["files"] == []
    with pytest.raises(ValueError):
        d.inventory(s, d._record(item("10.1234/other")))
    assert s.get.call_count == 1


def test_result_truncation_and_throttling(db, monkeypatch):
    monkeypatch.setattr(d, "PAGE", 1)
    s = MagicMock()
    s.get.side_effect = [results(item(), total=2), OSError("private or signed details")]
    report = d.collect(d.plan(db[0], rank()), s)
    assert report["summary"]["truncated"] == report["summary"]["errors"] == 1
    assert "private or signed" not in str(report)


@pytest.mark.parametrize("bad", ["too_large", "redirect", "duplicate", "short"])
def test_invalid_page_is_visible(db, bad):
    r = results(item(), item()) if bad == "duplicate" else results(item(), total=2)
    if bad == "redirect":
        r.__enter__.return_value.status_code = 302
    if bad == "too_large":
        r.__enter__.return_value.iter_content.return_value = [b" " * 4_000_001]
    client = MagicMock()
    client.get.side_effect = [r, results()]
    out = d.collect(d.plan(db[0], rank()), client)
    assert out["summary"]["errors"] == 1 and out["summary"]["leads"] == 0
