import gzip
import json

import pytest

from paper2trial import annual, fetch, sync
from paper2trial.index import build, connect


class Reply:
    def __init__(self, body, *, code=200, length=None, other=False):
        self.body = body
        self.status_code = code
        self.headers = {"Content-Length": str(len(body) if length is None else length)}
        self.calls = []
        self.other = other

    def get(self, url, **kwargs):
        assert kwargs["allow_redirects"] is False
        assert kwargs["stream"] is True
        self.calls.append(url)
        self.url = "https://example.org/" if self.other else url
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def raise_for_status(self):
        return None

    def iter_content(self, size):
        yield self.body[:90]
        yield self.body[90:]


def table(key):
    bm = key == "bmvc"
    site = "British Machine Vision Conference 2026: Proceedings" if bm else "IEEE ICASSP 2026"
    attr = "" if bm else ' id="acceptedPapers"'
    header = "<th>ID</th><th>Paper</th>" if bm else "<th>Paper Number</th><th>Paper Title</th>"
    title = "Signal &amp; observations"
    if bm:
        title = f'<strong>{title}</strong><!-- <a href="https://ignored.example"></a> --><a href="{annual.BMVA.format(4)}">Page</a>'
    row = f"<tr><td>4</td><td>{title}</td></tr>"
    return f"<html><title>{site}</title><table{attr}><tr>{header}</tr>{row}</table></html>".encode()


def contributions():
    template = '<p>List of all {} papers accepted for RecSys 2026 (in alphabetical order).</p> <ul class="accordion fixed" id="accordion-{}">{}</ul>'
    blocks = []
    for i, (track, label) in enumerate(zip(annual.TRACKS["recsys"], annual.LABELS, strict=True), 1):
        item = (
            f"<li><a rel=\"#accordion-{i}-slide-{i}\"><span class=paper-type title='Research'>{label}</span>"
            f"Test title {i}<br /> <em>by Team</em></a></p> <div style='display:none;'> "
            "<p>p < 0.05. See github.com/example/method </p> <p> "
            f'<a target="_blank" href="https://doi.org/10.1145/3773078.112233{i}" rel="noopener">Paper</a> </p> </div> </li>'
        )
        blocks.append(template.format(track, i, item))
    return ("<html>" + "".join(blocks) + "</html>").encode()


@pytest.fixture
def tiny(monkeypatch):
    for key, tracks in annual.TRACKS.items():
        monkeypatch.setitem(annual.TRACKS, key, {track: 1 for track in tracks})


@pytest.mark.parametrize("slug", ["bmvc", "icassp", "recsys"])
def test_end_to_end(tiny, tmp_path, monkeypatch, slug):
    session = Reply(contributions() if slug == "recsys" else table(slug))
    monkeypatch.setattr(fetch, "client", lambda: session)
    conf = {"conf": {slug: "Target", "unrelated": "Other", "rss": "RSS"}}

    def run():
        return sync.sync(tmp_path, {2025, 2026}, programs=True, names=["Target"], catalog=conf)

    report = run()
    assert [r["state"] for r in report["results"]] == ["ready", "not-listed"]
    assert run()["errors"] == 0
    assert session.calls == [annual.PROGRAMS[slug, 2026]]
    folder = tmp_path / "snapshots"
    db = connect(tmp_path / "library.sqlite3")
    with db:
        part = f"programs/{slug}/2026"
        assert build(db, folder, {2026}, catalog=conf) == {part: 9 if slug == "recsys" else 1}
        assert not build(db, folder, {2026}, catalog=conf)
        records = db.execute("select * from evidence where part=? order by external", (part,)).fetchall()
        assert {r["venue"] for r in records} == {"Target"}
        if slug == "recsys":
            assert [r["status"] for r in records] == ["accepted"] * 2 + ["secondary"] * 7
            assert "p < 0.05." in records[0]["abstract"]
            assert records[0]["link"].endswith(records[0]["doi"])
            assert db.execute("select count(*) from links where relation='mentioned'").fetchone()[0] == 9
        else:
            assert records[0]["title"] == "Signal & observations"
            assert records[0]["link"] == (
                annual.BMVA.format(4) if slug == "bmvc" else annual.PROGRAMS[slug, 2026]
            )
        assert not list(annual.partitions(folder, {2025}, conf["conf"]))
    db.close()


@pytest.mark.parametrize("kwargs", [{"code": 302}, {"other": True}, {"length": 4}])
def test_no_redirects_or_short_responses(tiny, tmp_path, kwargs):
    with pytest.raises(ValueError):
        annual.snapshot(tmp_path, "bmvc", 2026, session=Reply(table("bmvc"), **kwargs))
    assert not list(tmp_path.rglob("*.part"))
    assert not list(tmp_path.rglob("*.gz"))


def test_keep_checked_cache_on_malformed_refresh(tiny, tmp_path, monkeypatch):
    raw = table("bmvc")
    path = annual.snapshot(tmp_path, "bmvc", 2026, session=Reply(raw))
    evidence = path.read_bytes()
    for broken in [
        raw[:-7],
        raw.replace(b"00004", b"00005"),
        raw.replace(b"bmva.org", b"example.com"),
        raw.replace(b"2026", b"2024"),
    ]:
        with pytest.raises(ValueError):
            annual.snapshot(tmp_path, "bmvc", 2026, session=Reply(broken), refresh=True)
        assert path.read_bytes() == evidence
    monkeypatch.setattr(annual, "LIMIT", 97)
    with pytest.raises(ValueError, match="Oversized"):
        annual.snapshot(tmp_path, "bmvc", 2026, session=Reply(raw), refresh=True)
    assert path.read_bytes() == evidence


def test_full_size_check_and_catalog(tmp_path):
    with pytest.raises(ValueError, match="size"):
        annual.parse(table("icassp"), "icassp", 2026)
    with pytest.raises(ValueError, match="Unknown"):
        annual.snapshot(tmp_path, "../root", 2026, session=None)
    with pytest.raises(ValueError, match="Unknown"):
        annual.parse(b"", "icassp", 2027)


@pytest.mark.parametrize(
    "token,replacement",
    [
        (b"1122332", b"1122331"),
        (b"Test title 2", b"Test title 1"),
        (b"Research & Practice Notes", b"News"),
        (b">REPR<", b">RES<"),
        (b"-slide-9", b"-slide-8"),
        (b"doi.org", b"example.org"),
        (b"<li>", b""),
    ],
)
def test_changed_recsys(tiny, token, replacement):
    with pytest.raises(ValueError):
        annual.parse(contributions().replace(token, replacement), "recsys", 2026)


def test_repeated_listing_preserves_evidence(tiny, tmp_path, monkeypatch):
    raw = contributions().decode()
    row = raw.split("<li>", 1)[1].split("</li>", 1)[0]
    first = row.replace("Test title 1", "Tweedie Objective $sigma$").replace("1122331", "3831839")
    second = first.replace("Objective", "Likelihood").replace("$sigma$", "σ").replace("slide-1", "slide-2")
    for i in range(9, 1, -1):
        raw = raw.replace(f"slide-{i}", f"slide-{i + 1}")
    raw = raw.replace(row, first + "</li><li>" + second)
    monkeypatch.setitem(annual.TRACKS["recsys"], "Long", 2)
    path = annual.snapshot(tmp_path, "recsys", 2026, session=Reply(raw.encode()))
    records = list(annual.records(path, "recsys", "RecSys", 2026))
    assert records[0].title == records[1].title == "Tweedie Objective σ"
    assert records[0].external != records[1].external and records[0].doi == records[1].doi
    assert "Likelihood" in records[1].detail
    assert len(set(r.title for r in records)) == 9
    assert len(records) == 10


def test_no_injected_cache(tiny, tmp_path):
    path = annual.snapshot(tmp_path, "icassp", 2026, session=Reply(table("icassp")))
    with gzip.open(path, "rt", encoding="utf8") as f:
        row = json.loads(f.readline())
    for edit in [
        {"id": "../anything"},
        {"link": "file:///bad"},
        {"abstract": "injected"},
        {"page_sha256": "x"},
        {"track": "Industry"},
    ]:
        with gzip.open(path, "wt", encoding="utf8") as f:
            f.write(json.dumps(row | edit))
        with pytest.raises(ValueError):
            list(annual.records(path, "icassp", "ICASSP", 2026))
