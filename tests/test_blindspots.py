import json
import pytest

from paper2trial import blindspots, index, semantic
from paper2trial.cli import main
from paper2trial.sources import Record


def test_disagreement_preserves_the_cutoff():
    r = blindspots.compare([(0.9, "a"), (0.8, "b")], [(0.85, "b"), (0.81, "c")])
    assert (r["cutoff"], r["union"], r["shared"], r["title_only"], r["extended_only"]) == (2, 3, 1, 1, 1)
    assert r["jaccard"] == pytest.approx(1 / 3)
    keyed = {h["work"]: h for h in r["hits"]}
    assert keyed["b"]["rank_change"] == 1
    assert keyed["a"]["rank_change"] is None and keyed["a"]["extended_rank"] is None
    assert keyed["c"]["title_score"] is None
    assert blindspots.compare([], [])["jaccard"] is None
    with pytest.raises(ValueError):
        blindspots.compare([(1, "a")], [])
    with pytest.raises(ValueError):
        blindspots.compare([(1, "a"), (0.9, "a")], [(0.8, "c"), (0.7, "d")])


@pytest.fixture
def library(tmp_path):
    db = index.connect(tmp_path / "library.sqlite3")
    rows = [
        Record(
            "dblp",
            "a",
            "V",
            2022,
            "Needle tutorial",
            "indexed",
            "https://example.org/1",
            "Away from our task",
        ),
        Record(
            "dblp", "b", "V", 2023, "New paper two", "accepted", "https://example.org/2", "Needle result"
        ),
        Record(
            "dblp", "c", "V", 2024, "Other paper", "journal", "https://example.org/3", keywords="Needle"
        ),
    ]
    with db:
        index._upsert(db, "base", "v1", rows)
        index.materialize(db)
    yield db
    db.close()


class Local:
    def __init__(self, *a, **kw):
        pass

    def encode(self, docs):
        import numpy as np

        out = np.zeros((len(docs), 384), dtype=np.float32)
        for i, doc in enumerate(docs):
            out[i, 0 if "needle" in doc.lower() and "away" not in doc.lower() else 1] = 1
        return out


def test_input_is_only_a_filter(library):
    data = [dict(row) for row in library.execute("SELECT work,title FROM works")]
    keys = blindspots.choose_works(library, data)
    assert keys == {r["work"] for r in data}
    with pytest.raises(ValueError, match="Repeated"):
        blindspots.choose_works(library, [data[0], data[0]])
    for item in [dict(work="no", title="a"), dict(work="no", title=None), dict(data[0], title="changed")]:
        with pytest.raises(ValueError):
            blindspots.choose_works(library, [item])
    with pytest.raises(ValueError, match="Empty"):
        blindspots.choose_works(library, [])


def test_abstract_only_change(library, tmp_path, monkeypatch):
    pytest.importorskip("numpy")
    monkeypatch.setattr(semantic, "Encoder", Local)
    q = ["needle", "<script>"]
    x = blindspots.evaluate(library, tmp_path, q, limit=1)
    assert (x["examined"], x["with_abstract"]) == (3, 2)
    assert len(x["comparisons"]) == 4
    for sheet in x["comparisons"][:2]:
        assert sheet["shared"] == 0 and sheet["cutoff"] == 1 and sheet["union"] == 2
        first = next(h for h in sheet["hits"] if h["view"] == "title")
        assert next(i["title"] for i in x["items"] if i["work"] == first["work"]) == "Needle tutorial"
    blindspots.export(x, tmp_path, lang="zh")
    page = (tmp_path / "overlap.html").read_text("utf8")
    assert "&lt;script&gt;" in page and "检索盲点" in page
    assert json.loads((tmp_path / "papers.json").read_text("utf8")) == x
    original = semantic.batches
    monkeypatch.setattr(semantic, "batches", lambda db, **kwargs: original(db, size=1, **kwargs))
    assert blindspots.evaluate(library, tmp_path, q, limit=1) == x


def test_observed_set_empty_and_keyword_lane(library, tmp_path, monkeypatch):
    pytest.importorskip("numpy")
    monkeypatch.setattr(semantic, "Encoder", Local)

    def go(kw):
        return blindspots.evaluate(library, tmp_path, ["needle"], years=[2024], include_keywords=kw)

    a, b = go(False), go(True)
    assert a["digest"] != b["digest"]
    assert a["comparisons"][1]["eligible"] == 0
    assert a["comparisons"][1]["jaccard"] is None
    assert b["comparisons"][0]["hits"][0]["extended_score"] == 1
    assert a["comparisons"][0]["hits"][0]["extended_score"] == 0


def test_command(library, tmp_path, monkeypatch):
    pytest.importorskip("numpy")
    monkeypatch.setattr(semantic, "Encoder", Local)
    args = ["--home", str(tmp_path), "blindspots", "--prompt", "needle", "--out", str(tmp_path / "hits")]
    assert main(args) == 0
    old = tmp_path / "hits" / "papers.json"
    assert main([*args, "--papers", str(old)]) == 0
    assert main([*args, "--papers", str(old), "--venue", "V"]) == 2
    assert main([*args, "--years", "2000"]) == 2
    assert main([*args, "--prompt", "needle"]) == 2
    assert main([*args, "--threads", "0"]) == 2
    assert main([*args, "--limit", "0"]) == 2


def test_batched_questions_preserve_first_block(library, tmp_path, monkeypatch):
    pytest.importorskip("numpy")
    monkeypatch.setattr(semantic, "Encoder", Local)
    prompts = [f"needle {i}" if i < 32 else f"new {i}" for i in range(257)]
    one = blindspots.evaluate(library, tmp_path, prompts[:32], limit=1)
    many = blindspots.evaluate(library, tmp_path, prompts[:256], limit=1)
    assert one["comparisons"] == many["comparisons"][:64]
    assert len(many["comparisons"]) == 512
    assert [s["question"] for s in many["comparisons"][::2]] == list(range(1, 257))
    assert one["digest"] == many["digest"]
    assert many["comparisons"][0]["hits"] != many["comparisons"][64]["hits"]
    for bad in (prompts, prompts[:32] + prompts[:1]):
        with pytest.raises(ValueError, match="distinct"):
            blindspots.evaluate(library, tmp_path, bad, limit=1)
