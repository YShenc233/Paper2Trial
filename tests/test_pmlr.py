"""Contract tests for the supported official layout, with synthetic records."""

import pytest
from paper2trial import pmlr
from paper2trial.index import build, connect
from paper2trial.sync import sync

HEAD = "@Proceedings{Sample,\n title={Sample}\n}\n"
ROW = r"""@InProceedings{pmlr-v12-author25a,
 title = {On {NILM} \& measurement},
 year = {2026},
 url = {https://proceedings.mlr.press/v12/author25a.html},
 abstract = {A short
      abstract with a \url{https://github.com/owner/example}.}
}
"""
CAT = """
<li><a href="v12"><b>Volume 12</b></a> Proceedings of CoRL 2025</li>
<li><a href="v13"><b>Volume 13</b></a> ALT 2022 Proceedings</li>
<li><a href="v14"><b>Volume 14</b></a> Proceedings of AutoML-Conf 2022</li>
<li><a href="v15"><b>Volume 15</b></a> Proceedings of ICML 2025 Workshop on X</li>
<li><a href="v16"><b>Volume 16</b></a> Workshop at ICML 2025</li>
"""


def test_exact_meeting_names():
    assert pmlr.volumes(CAT, {"CoRL", "ICML", "AutoML", "ALT"}) == {
        ("CoRL", 2025): 12,
        ("ALT", 2022): 13,
        ("AutoML", 2022): 14,
    }
    with pytest.raises(ValueError):
        pmlr.volumes(CAT.replace('href="v13"', 'href="v99"'), {"CoRL"})
    with pytest.raises(ValueError):
        pmlr.volumes(CAT + CAT.replace("12", "99"), {"CoRL"})


def test_meeting_year_preserves_release_evidence(tmp_path):
    f = tmp_path / "pmlr" / "CoRL_2025_v12.bib"
    f.parent.mkdir()
    f.write_text(HEAD + ROW + ROW, encoding="utf8")
    (article,) = pmlr.records(f, "CoRL", 2025, 12)
    assert article.year == 2025 and "2026" in article.detail
    assert article.title == "On NILM & measurement"
    assert list(article.links()) == [("owner/example", "mentioned")]
    db = connect(tmp_path / "sample.sqlite")
    try:
        build(db, tmp_path, {2025})
        assert tuple(db.execute("select venue,year,evidence_count from works").fetchone()) == (
            "CoRL",
            2025,
            1,
        )
        f.write_text(HEAD + ROW + ROW.replace("On {NILM}", "Wrong"), encoding="utf8")
        with pytest.raises(ValueError, match="Conflicting"):
            build(db, tmp_path, {2025})
        assert db.execute("select title from works").fetchone()[0] == article.title
    finally:
        db.close()


@pytest.mark.parametrize(
    "raw",
    [
        HEAD,
        ROW,
        HEAD + ROW.rstrip()[:-1],
        HEAD + ROW.replace("v12", "v13"),
        HEAD + ROW.replace("proceedings.mlr.press", "unrelated.invalid"),
    ],
)
def test_reject_bad_volumes(tmp_path, raw):
    path = tmp_path / "input.bib"
    path.write_text(raw, encoding="utf8")
    with pytest.raises(ValueError):
        list(pmlr.records(path, "CoRL", 2025, 12))


def test_front_matter_is_not_research(tmp_path):
    path = tmp_path / "input.bib"
    path.write_text(HEAD + ROW.replace("On {NILM}", "Sample 2025: Preface"), encoding="utf8")
    (row,) = pmlr.records(path, "CoRL", 2025, 12)
    assert row.status == "secondary"


def test_preserve_past_snapshot_on_failed_refresh(tmp_path, monkeypatch):
    class Response:
        headers = {}
        status_code = 200
        bib = HEAD + ROW

        def raise_for_status(self):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def iter_content(self, size):
            yield self.content

        def get(self, url, **kwargs):
            self.url = url
            self.content = (CAT if url == pmlr.SITE else self.bib).encode()
            return self

    s = Response()
    monkeypatch.setattr(pmlr.fetch, "client", lambda: s)
    monkeypatch.setattr("paper2trial.sync.time.sleep", lambda t: None)

    def run():
        return sync(tmp_path, [2025, 2026], names=["CoRL"], proceedings=True, refresh=True)

    first = run()
    assert [v["state"] for v in first["results"]] == ["not-listed", "ready"]
    path = tmp_path / first["results"][1]["paths"][0]
    before = path.read_bytes()
    s.bib = HEAD
    assert run()["errors"] == 1
    assert path.read_bytes() == before and not list(path.parent.glob("*.part"))
