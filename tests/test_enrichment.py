"""Local contract tests, no live API key or real user data."""

import pytest

from paper2trial.enrichment import enrich, snapshots, text_from_index
from paper2trial.index import _upsert, connect, materialize
from paper2trial.sources import Record


class Service:
    def __init__(self, response=None, reserve=False):
        self.response = response
        self.reserve = reserve
        self.calls = []

    def get(self, url, params, **kw):
        assert url == "https://api.openalex.org/works"
        assert kw["allow_redirects"] is False
        ids = params["filter"][4:].split("|")
        self.calls.append(ids)
        if self.response is not None:
            return self.response
        results = [
            dict(
                doi="https://doi.org/" + doi,
                id="https://openalex.org/W" + doi.split("/")[-1],
                title="Different" if doi.endswith("/2") else "Original " + doi.split("/")[-1],
                abstract_inverted_index={"Power": [0], "https://github.com/example/repo": [1]},
            )
            for doi in ids
        ]

        class Response:
            status_code = 200

            def json(self):
                return dict(meta=dict(count=len(ids)), results=results)

        reply = Response()
        reply.headers = {
            "X-RateLimit-Remaining": "1" if self.reserve else "999",
            "X-RateLimit-Limit": "1000",
        }
        return reply


def entries(n=3):
    return [
        Record(
            "dblp",
            str(i),
            "K",
            2025,
            "Original " + str(i),
            "indexed",
            "https://example.org",
            doi="10.9999/" + str(i),
        )
        for i in range(1, n + 1)
    ]


def test_doi_and_title_join_preserves_metadata(tmp_path):
    db = connect(tmp_path / "db")
    source = Service()
    try:
        _upsert(
            db,
            "a",
            "s",
            entries()
            + [
                Record(
                    "curated", "4", "K", 2025, "Draft", "journal", "https://example.org", doi="10.9999/4"
                ),
                Record(
                    "crossref",
                    "5",
                    "K",
                    2025,
                    "Other",
                    "journal",
                    "https://example.org",
                    "existing",
                    doi="10.9999/5",
                ),
            ],
        )
        materialize(db)
        old = list(db.execute("SELECT work,title,status,link,doi FROM works ORDER BY title"))
        options = dict(years=[2025], venues=["K"], session=source, delay=0)
        assert enrich(db, tmp_path, **options)["requested"] == 3
        assert source.calls == [["10.9999/1", "10.9999/2", "10.9999/3"]]
        assert enrich(db, tmp_path, **options)["requested"] == 0
        assert len(source.calls) == 1
        assert materialize(db, list(snapshots(tmp_path))) == dict(attached=2, conflict=1)
        assert old == list(db.execute("SELECT work,title,status,link,doi FROM works ORDER BY title"))
        assert db.execute("select count(*) from search where search match 'power'").fetchone()[0] == 2
        assert db.execute("select count(*) from supplements").fetchone()[0] == 2
        assert db.execute("select count(*) from links where relation='mentioned'").fetchone()[0] == 2
        db.execute("DELETE FROM evidence WHERE part='a'")
        assert materialize(db, list(snapshots(tmp_path))) == dict(out_of_scope=3)
        assert db.execute("select count(*) from works").fetchone()[0] == 0
        assert db.execute("select count(*) from supplements").fetchone()[0] == 0
        assert db.execute("select count(*) from links").fetchone()[0] == 0
    finally:
        db.close()


def test_budget_and_receipts(tmp_path):
    db = connect(tmp_path / "db")
    try:
        _upsert(db, "a", "s", entries(120))
        materialize(db)
        api = Service(reserve=True)
        first = enrich(db, tmp_path, years=[2025], venues=["K"], session=api, delay=0)
        assert first["stopped_for_reserve"] and first["pending"] == 20 and len(api.calls) == 1
        batch, _ = next(snapshots(tmp_path))
        batch.write_bytes(b"corrupt")
        with pytest.raises(ValueError, match="receipt"):
            list(snapshots(tmp_path))
    finally:
        db.close()


def test_no_ambiguous_inverted_indices():
    assert text_from_index({"A": [0, 2], "B": [1]}) == "A B A"
    for bad in ({"M": [1]}, {"A": [0], "B": [0]}, {"A": [0, 10**9]}, {"A": [True]}, None):
        assert text_from_index(bad) == ""


def test_foreign_doi_is_never_attached():
    from paper2trial.enrichment import _query

    class Aliased:
        status_code = 200
        headers = {}

        def json(self):
            return {
                "meta": {"count": 1},
                "results": [
                    {
                        "id": "https://openalex.org/W50",
                        "doi": "https://doi.org/10.1234/other",
                        "title": "Same title",
                        "abstract_inverted_index": {"text": [0]},
                    }
                ],
            }

    rows, _ = _query(Service(response=Aliased()), ["10.1234/source"])
    assert rows == [{"DOI": "10.1234/source", "state": "unresolved"}]
