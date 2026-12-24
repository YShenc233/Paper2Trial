import json

import pytest

from paper2trial.index import _upsert, connect, materialize
from paper2trial.programs import cohort, parse, reconcile
from paper2trial.rank import Task, rank
from paper2trial.sources import Record
from paper2trial.topics import corpus
from paper2trial.trials import digest


def test_rosters_handle_each_page_format():
    old = '<h2>SESSION: Research Track Full Papers</h2><h3><a href="https://dl.acm.org/doi/10.1145/123.456">Alpha</a></h3>'
    assert parse(2022, "program", old)[0]["doi"] == "10.1145/123.456"
    assert parse(2023, "research", "<h5>One &amp; two</h5>")[0]["title"] == "One & two"
    row = "<tr><td><strong>Title</strong></td></tr><tr><td>Author</td></tr>"
    assert parse(2024, "research", row)[0]["title"] == "Title"
    paired = row.replace("</strong>", "</strong><br>DOI: https://doi.org/10.1145/123.456")
    result = parse(2025, "datasets", paired)[0]
    assert result["title"] == "Title" and result["doi"] == "10.1145/123.456"
    with pytest.raises(ValueError):
        parse(2025, "research", row)
    with pytest.raises(ValueError):
        parse(2024, "applied", row.replace("<tr><td>Author</td></tr>", ""))
    cycle = 'const cycle1Papers = [{"title":"T","track":"rtp","url":"https://doi.org/10.1145/123.1"}];'
    with pytest.raises(ValueError):
        parse(2026, "program", cycle)
    assert len(parse(2026, "program", cycle + cycle.replace("cycle1", "cycle2"))) == 2


def test_program_conflicts_filters_and_stale_index(tmp_path):
    db = connect(tmp_path / "db")
    try:
        rows = [
            Record(
                "dblp",
                str(i),
                "KDD",
                2026,
                "Power study " + str(i),
                "indexed",
                "https://example.org",
                doi="10.1145/123." + str(i),
            )
            for i in range(4)
        ]
        _upsert(db, "a", "1", rows)
        materialize(db)
        first = dict(title=rows[0].title, doi=rows[0].doi, year=2026, track="research", cycle=1)
        second = dict(first, title=rows[1].title, doi=rows[1].doi)
        entries = [
            first,
            first,
            second,
            dict(second, track="applied"),
            dict(first, doi=rows[2].doi, title="wrong"),
            dict(first, doi="10.1145/456.123"),
        ]
        result = reconcile(db, entries)
        assert len(result["unmatched_in_library"]) == 3
        assert {r["state"] for r in result["items"]} == {
            "matched",
            "title conflict",
            "program conflict",
            "missing",
        }
        assert result["items"][0]["rows"] == 2
        result.update(partitions={"a": "1"})
        result["pin"] = digest(result)
        path = tmp_path / "program.json"
        path.write_text(json.dumps(result))
        keys = cohort(db, path, ["research"])
        assert len(keys) == 1
        task = Task("Test", ["power"])
        assert len(rank(db, task, works=keys)["items"]) == 1
        assert rank(db, task, works=set())["items"] == []
        assert corpus(db, task=task, works=keys)[0] == 1
        assert corpus(db, works=keys)[0] == 1
        db.execute("UPDATE inputs SET digest='2'")
        with pytest.raises(ValueError, match="Stale"):
            cohort(db, path, ["research"])
    finally:
        db.close()
