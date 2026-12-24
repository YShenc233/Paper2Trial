import hashlib
import json
import time

import pytest

from paper2trial import index
from paper2trial.fetch import download
from paper2trial.feeds import openreview, crossref
from paper2trial.rank import code_options
from paper2trial.repositories import inspect, audit, _api
from paper2trial.sources import review_notes
from paper2trial.sync import paperlists_index


class Response:
    def __init__(self, obj=None, code=200, raw=b"sample", headers=None):
        self.obj = obj
        self.status_code = code
        self.raw = raw
        self.url = "https://example.org/document"
        self.headers = headers or {}

    def json(self):
        return self.obj

    def raise_for_status(self):
        if self.status_code >= 400:
            raise ValueError("HTTP")

    def iter_content(self, size):
        yield self.raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class Session:
    def __init__(self, *replies):
        self.responses = list(replies)
        self.calls = []

    def get(self, url, **opts):
        self.calls.append((url, opts))
        return self.responses.pop(0)


def test_download_digest_and_partial(tmp_path):
    p = tmp_path / "blob"
    expected = hashlib.sha256(b"sample").hexdigest()
    s = Session(Response())
    download("https://example.org/blob", p, expected=expected, session=s)
    download("https://example.org/blob", p, expected=expected, session=s)
    assert len(s.calls) == 1
    for failure in [
        Response(raw=b"<html>"),
        Response(raw=b"incomplete", headers={"Content-Length": "900"}),
        Response(code=206),
        Response(raw=b"changed"),
    ]:
        with pytest.raises(ValueError):
            download(
                "https://example.org/blob", p, expected=expected, refresh=True, session=Session(failure)
            )
        assert p.read_bytes() == b"sample" and not list(tmp_path.glob("*.part"))


def test_pinned_list():
    tree = {"sha": "a" * 40, "tree": [{"path": "iclr/iclr2025.json"}, {"path": "other/file.json"}]}
    rev, items = paperlists_index(Session(Response(tree)))
    assert items == {("iclr", 2025): "iclr/iclr2025.json"} and rev == tree["sha"]


def test_feed_retries_unstable_pages(tmp_path, monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda _: None)

    def result(n, names):
        return Response(
            {"message": {"total-results": n, "items": [{"DOI": x} for x in names], "next-cursor": "a"}}
        )

    s = Session(result(2, ["a"]), result(2, ["a"]), result(2, ["a"]), result(1, ["a"]), result(1, ["b"]))
    p = crossref(tmp_path, "0000-000X", 2024, rows=1, session=s)
    assert json.loads(p.with_name(p.name + ".receipt.json").read_text())["rows"] == 2
    assert len(s.calls) == 5
    with pytest.raises(ValueError):
        crossref(tmp_path, "../../etc", 2024, session=Session())


def test_openreview_restricted_fields(tmp_path, monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda _: None)
    vid = "ICLR.cc/2025/Conference"
    response = {
        "count": 1,
        "notes": [
            {
                "id": "x",
                "forum": "x",
                "content": {
                    "venueid": {"value": vid},
                    "title": {"value": "A test contribution"},
                    "unrelated": "not retained",
                },
            }
        ],
    }
    p = openreview(tmp_path, vid, session=Session(Response(response)))
    item = next(review_notes(p))
    assert item.year == 2025 and item.status == "accepted" and item.venue == "ICLR"
    with pytest.raises(ValueError):
        openreview(tmp_path, "ICLR.cc/2024/Conference", session=Session(Response(response)))


def test_audit_preserves_unknown_license(tmp_path):
    s = Session(
        Response({"full_name": "AI/project", "default_branch": "main", "license": None}),
        Response({"sha": "e" * 40}),
    )
    db = index.connect(tmp_path / "test.db")
    try:
        result = audit(db, ["AI/project"], session=s, delay=0)
        assert result["checked"][0]["state"] == "available"
        db.execute("INSERT INTO links VALUES(?,?,?,?,?)", ("a", "doc", "ai/PROJECT", "listed", ""))
        opt = code_options(db, "doc")[0]
        assert not opt["recognized"]
        db.execute("UPDATE repos SET spdx='MIT'")
        assert code_options(db, "doc")[0]["recognized"]
        assert not code_options(db, "doc", now=time.time() + 86400 * 32)[0]["recognized"]
        assert not audit(db, ["ai/Project"], session=s, delay=0)["checked"]
    finally:
        db.close()


def test_metadata_redirection_and_limits(tmp_path):
    s = Session(Response(code=301, headers={"Location": "https://elsewhere.example.org/repos/foo/bar"}))
    with pytest.raises(ValueError):
        _api(s, "/repos/foo/bar")
    assert len(s.calls) == 1
    with pytest.raises(ValueError):
        inspect("foo/bad?token=x", Session())
    assert inspect("foo/bar", Session(Response(code=404)))["state"] == "missing"
    assert inspect("foo/bar", Session(Response({"private": True})))["state"] == "private"
    db = index.connect(tmp_path / "test.db")
    try:
        response = audit(db, ["foo/bar", "x/y"], session=Session(Response(code=429)), delay=0)
        assert len(response["failed"]) == 1 and not response["checked"]
    finally:
        db.close()


def test_dblp_container_has_precedence_over_a_mixed_stream(tmp_path):
    import gzip
    from paper2trial.sources import dblp

    source = tmp_path / "dblp.xml.gz"
    with gzip.open(source, "wt", encoding="utf8") as f:
        f.write("<dblp>\n")
        for n, (stream, book) in enumerate(
            [
                ("sensys", "BuildSys"),
                ("sensys", "SenSys-Adjunct"),
                ("iccv", "ICCVW"),
                ("iccv", "ICCV"),
                ("chi", "CHI Extended Abstracts"),
                ("miccai", "MICCAI (12)"),
            ]
        ):
            f.write(
                f'<inproceedings key="conf/{stream}/Q{n}"><title>Record {n}</title>'
                f"<booktitle>{book}</booktitle><year>2023</year></inproceedings>\n"
            )
        f.write("</dblp>\n")
    scope = {
        "conf": {
            "buildsys": "BuildSys",
            "sensys": "SenSys",
            "iccv": "ICCV",
            "chi": "CHI",
            "miccai": "MICCAI",
        },
        "journals": {},
    }
    rows = list(dblp(source, scope, {2023}))
    assert [(r.venue, r.status) for r in rows] == [
        ("BuildSys", "indexed"),
        ("SenSys", "secondary"),
        ("ICCV", "secondary"),
        ("ICCV", "indexed"),
        ("CHI", "secondary"),
        ("MICCAI", "indexed"),
    ]
    assert rows[0].external == "conf/sensys/Q0"
    assert len(list(dblp(source, {"conf": {"buildsys": "B"}, "journals": {}}, {2023}))) == 1
    assert len(list(dblp(source, {"conf": {"sensys": "S"}, "journals": {}}, {2023}))) == 1
