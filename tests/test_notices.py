"""Synthetic works only. No external network or literature fixtures."""

import csv
import hashlib
import json
import sqlite3

import pytest

from paper2trial import notices as n, reviewer
from paper2trial.cli import run, parser

COLUMNS = ["Record ID", "OriginalPaperDOI", "RetractionDOI", "RetractionDate", "RetractionNature", "Notes"]
BASE = ["77", "10.1234/a", "10.1234/B", "1/23/2025 0:00", "Retraction", ""]


def write(tmp_path, rows, columns=COLUMNS):
    path = tmp_path / "updates.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as out:
        f = csv.writer(out)
        f.writerow(columns)
        f.writerows(rows)
    return path


def index(tmp_path):
    rows = [
        ("aa", "Ordinary work", "10.1234/a", 1, "journal"),
        ("bb", "Ordinary work", "", 0, "accepted"),
        ("cc", "Retracted: <style>", "", 0, "accepted"),
        ("dd", "Another title", "10.1234/b", 1, "indexed"),
        ("ee", "Correction: test", "10.1234/e", 1, "indexed"),
        ("ff", "Original title", "10.1234/f", 1, "accepted"),
        ("gg", "Another original", "", 2, "indexed"),
        ("hh", "Not admitted", "", 0, "submitted"),
    ]
    con = sqlite3.connect(tmp_path / "library.sqlite3")
    con.row_factory = sqlite3.Row
    con.execute("CREATE TABLE works(work PRIMARY KEY,title,doi,doi_count,status,year,venue)")
    con.executemany("INSERT INTO works VALUES (?,?,?,?,?,2025,'Sample')", rows)
    con.commit()
    return con


@pytest.mark.parametrize(
    "value",
    [
        " 10.1234/EXPERIMENT.01 ",
        "DOI:10.1234/experiment.01",
        "https://doi.org/10.1234/Experiment.01",
        "http://dx.doi.org/10.1234/experiment.01",
    ],
)
def test_canonical(value):
    assert n.canon(value) == "10.1234/experiment.01"


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "n/a",
        "unavailable",
        "https://example.com/10.1234/data",
        "10.1234/b b",
        "10.1234/",
        "10.1234/b\u2002c",
    ],
)
def test_no_guess(value):
    assert n.canon(value) == ""


@pytest.mark.parametrize(
    ("title", "sig"),
    [
        (" RETRACTED ARTICLE: Synthetic signal", "title_retracted"),
        ("withdrawn： Test", "title_withdrawn"),
        ("[Withdrawn] New ideas", "title_withdrawn"),
        ("Old paper (retracted)", "title_retracted"),
        ("Correction to 'Example'", "notice_title"),
        ("Retraction note to Example", "notice_title"),
        ("Corrigendum to ‘example’", "notice_title"),
        ("A survey of retracted articles", ""),
        ("Retraction in geometry", ""),
        ("Error correction with feedback", ""),
        ("Withdrawn samples as a source of bias", ""),
    ],
)
def test_classify_titles(title, sig):
    assert n.title_signal(title) == sig


def test_reinstatement_kept_for_review(tmp_path):
    rows = [BASE, ["2", "DOI: 10.1234/a", "10.1234/c", "2024", "Reinstatement", "nested,\nnotes"]]
    path = write(tmp_path, rows)
    register = n.read_register(path)
    decision, reasons, notes = n.classify("Retracted: case", "10.1234/a", register)
    assert decision == "review" and len(notes) == 2
    assert reasons == ["reinstatement", "retraction", "title_retracted"]
    assert register.metadata["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert n.classify("Other", "10.1234/C", register)[:2] == ("review", ["notice_doi"])


@pytest.mark.parametrize(
    ("nature", "kind"),
    [
        ("Correction", "correction"),
        ("Expression of concern", "concern"),
        ("Undocumented notice", "unknown"),
    ],
)
def test_update_kinds(tmp_path, nature, kind):
    path = write(
        tmp_path, [BASE[:4] + [nature, ""], ["3", "Unavailable", "10.1234/x", "2024", "Correction", ""]]
    )
    register = n.read_register(path)
    assert register.metadata["unlinked"] == 1
    assert n.classify("A", "10.1234/A", register)[:2] == ("review", [kind])
    assert n.classify("A", "", register)[:2] == ("no_doi", [])
    assert n.classify("A", "10.1234/AA", register)[:2] == ("no_match", [])


@pytest.mark.parametrize("rows", [[], [BASE, BASE], [BASE[:2]], [BASE + ["extra"]], [[""] + BASE[1:]]])
def test_bad_register(tmp_path, rows):
    with pytest.raises(ValueError):
        n.read_register(write(tmp_path, rows))


def test_wrong_header(tmp_path):
    with pytest.raises(ValueError, match="columns"):
        n.read_register(write(tmp_path, [BASE], COLUMNS[:-2]))


def test_same_doi_retraction(tmp_path):
    path = write(tmp_path, [["1", "10.1234/a", "10.1234/a", "2025", "Retraction", ""]])
    assert n.classify("A", "10.1234/a", n.read_register(path))[:2] == ("hold", ["retraction"])


def test_corpus_scope_and_html(tmp_path):
    db = index(tmp_path)
    try:
        report = n.audit(db, n.read_register(write(tmp_path, [BASE])))
        assert report["examined"] == 7
        assert report["counts"] == {"hold": 2, "review": 3, "no_match": 1, "no_doi": 1}
        assert any("multiple_dois" in r["reasons"] for r in report["flagged"])
        n.export(report, tmp_path / "report", lang="zh")
        view = (tmp_path / "report/notices.html").read_text("utf8")
        assert "暂停采用" in view and "原始 DOI" in view and "&lt;style&gt;" in view
        assert not (tmp_path / "report/screened.json").exists()
        with pytest.raises(ValueError, match="fresh"):
            n.export(report, tmp_path / "report")
    finally:
        db.close()


@pytest.mark.parametrize(
    "items",
    [
        [],
        [{"work": "uu", "title": "Missing"}],
        [{"work": "hh", "title": "Not admitted"}],
        [{"work": "aa", "title": "Wrong"}],
        [{"work": "aa", "title": "Ordinary work", "doi": "10.1234/d"}],
        [{"work": "aa", "title": "Ordinary work"}] * 2,
        [{"work": ["bad"]}],
    ],
)
def test_bad_shortlist(tmp_path, items):
    db = index(tmp_path)
    try:
        with pytest.raises(ValueError):
            n.audit(db, n.read_register(write(tmp_path, [BASE])), {"items": items})
    finally:
        db.close()


def test_cli_retains_ranking(tmp_path):
    index(tmp_path).close()
    data = {
        "items": [
            {"work": "ff", "title": "Original title", "position": 7},
            {"work": "aa", "title": "Ordinary work"},
            {"work": "bb", "title": "Ordinary work"},
        ]
    }
    papers = tmp_path / "papers.json"
    papers.write_text(json.dumps(data), encoding="utf8")
    csv_file = write(tmp_path, [BASE])
    args = parser().parse_args(
        [
            "--home",
            str(tmp_path),
            "notices",
            "--watch",
            str(csv_file),
            "--papers",
            str(papers),
            "--out",
            str(tmp_path / "answers"),
        ]
    )
    report = run(args)
    assert report["examined"] == 3
    kept = json.loads((tmp_path / "answers/screened.json").read_bytes())
    assert kept["items"] == data["items"][::2] and kept["no_doi"] == 1
    assert kept["notices_pin"] == report["pin"]
    assert json.loads(papers.read_bytes()) == data


def test_block_approved_retraction():
    task = {"unavailable": []}
    papers = [dict(work="aa", title="WITHDRAWN: Synthetic paper")]
    key = reviewer.evidence_digest(task, papers)
    package = dict(schema=2, task=task, evidence=papers, input_digest=key)
    note = dict(cards=[dict(work="aa", decision="adapt")], input_digest=key)
    with pytest.raises(ValueError, match="withdrawn"):
        reviewer.check_decisions(package, note)
    note["cards"][0]["decision"] = "defer"
    assert reviewer.check_decisions(package, note) == []
