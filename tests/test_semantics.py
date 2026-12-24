import pytest

from paper2trial import index, semantic
from paper2trial.rank import Task
from paper2trial.sources import Record

np = pytest.importorskip("numpy")


class Tiny:
    def __init__(self, *a, **kw):
        pass

    def encode(self, docs):
        output = np.zeros((len(docs), 384), dtype="f4")
        for i, doc in enumerate(docs):
            output[i, 0 if "power" in doc else 1] = 1
        return output


def test_vector_invalidation_and_order(tmp_path):
    store = semantic.vector_store(tmp_path)
    rows = [dict(title=x, work=str(i), abstract="", keywords="") for i, x in enumerate(["power", "events"])]
    try:
        saved = semantic.matrix(store, rows, Tiny())
        assert np.array_equal(saved[::-1], semantic.matrix(store, rows[::-1]))
        rows[1]["title"] = "power analysis"
        with pytest.raises(ValueError):
            semantic.matrix(store, rows)
        new = semantic.matrix(store, rows, Tiny())
        assert np.array_equal(new[0], new[1])
    finally:
        store.close()


def test_hybrid_retrieves_unmatched_neighbor(tmp_path, monkeypatch):
    db = index.connect(tmp_path / "library.sqlite3")
    monkeypatch.setattr(semantic, "Encoder", Tiny)
    rows = [
        Record("dblp", str(i), "V", 2024, title, "indexed", "https://example.org")
        for i, title in enumerate(["power", "events"])
    ]
    with db:
        index._upsert(db, "base", "v1", rows)
        index.materialize(db)
    t = Task("electricity", ["power"])
    try:
        semantic.embed(db, tmp_path)
        r = semantic.hybrid(db, tmp_path, t, ["power", "events"], code="any", limit=2, per_question=1)
        assert [x["title"] for x in r["items"]] == ["power", "events"]
        assert r["items"][1]["lane"] == "neighbor"
    finally:
        db.close()
