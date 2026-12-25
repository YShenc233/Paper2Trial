import json
import sqlite3

import pytest
from paper2trial import editions
from paper2trial.index import connect, _upsert, materialize, identity
from paper2trial.sources import Record
from paper2trial.fetch import checksum
from paper2trial.trials import digest


def paper(venue, year=2025, title="Matching title <img src=x onerror=alert(1)>", status="journal"):
    return Record("curated", venue + str(year), venue, year, title, status, "")


def write_db(path, works, links=()):
    db = connect(path)
    with db:
        _upsert(db, "curated", "one", works)
        materialize(db, [])
        for work, relation, name in links:
            db.execute(
                "insert into links values (?,?,?,?,?)",
                ("pwc", identity(work), "example/" + name, relation, "https://example.org"),
            )
    db.close()


def test_editions(tmp_path):
    previous, latest = tmp_path / "old", tmp_path / "new"
    journal = paper("Journal")
    conf = paper("Conference", 2026, status="accepted")
    same_title = paper("Workshop", status="secondary")
    extra = paper("Unique", 2022, "Different article", status="indexed")
    write_db(previous, [journal, same_title], [(journal, "archive-author", "repo")])
    write_db(latest, [journal, same_title, extra, conf], [(extra, "archive-other", "other")])
    before = checksum(previous), checksum(latest)
    folder = tmp_path / "one"
    result = editions.run(latest, previous, folder, "zh")
    report = json.loads((folder / "editions.json").read_bytes())
    assert result["pin"] == report.pop("pin") == digest(report)
    assert result["delta"] == dict(
        new_public=2,
        no_longer_public=0,
        new_by_venue={"Conference": 1, "Unique": 1},
        titles_for_review=1,
        new_in_review=1,
        added_links=1,
        retired_links=1,
        reasons={"title_collision": 1},
    )
    group = report["groups"][0]
    assert group["new"] == [identity(conf)]
    assert [r["venue"] for r in group["current"]] == ["Journal", "Conference"]
    assert len(group["previous"]) == 1
    html = (folder / "editions.html").read_text("utf8")
    assert "<img" not in html and "&lt;img" in html
    assert (checksum(previous), checksum(latest)) == before
    assert editions.run(latest, previous, tmp_path / "two", "en") == result
    with pytest.raises(ValueError, match="fresh"):
        editions.run(latest, previous, folder, "en")


def test_unchanged_and_moved(tmp_path):
    older, newer = tmp_path / "older", tmp_path / "newer"
    a, b, c, d = paper("A"), paper("B", title="B"), paper("C", title="C"), paper("D", title="D")
    write_db(
        older, [a, b, c], [(a, "archive-other", "a"), (b, "archive-other", "b"), (c, "archive-other", "c")]
    )
    write_db(newer, [a, b, d], [(a, "archive-author", "a")])
    data = editions.run(newer, older, tmp_path / "report", "en")["delta"]
    assert data["reasons"] == dict(alternative_evidence=1, review=1, outside_public_index=1)
    assert data["no_longer_public"] == data["new_public"] == 1
    assert data["titles_for_review"] == 0
    with pytest.raises(ValueError, match="distinct"):
        editions.run(older, older, tmp_path / "twice", "en")
    import shutil

    backup = tmp_path / "copy"
    shutil.copyfile(older, backup)
    unchanged = editions.run(backup, older, tmp_path / "none", "zh")["delta"]
    assert not any(unchanged.values())
    with sqlite3.connect(backup) as db:
        db.execute("delete from works where work=?", (identity(a),))
    with pytest.raises(ValueError, match="Orphan"):
        editions.run(newer, backup, tmp_path / "bad", "en")


def test_new_collisions_are_not_changes_to_old_rows(tmp_path):
    old, current = tmp_path / "old", tmp_path / "new"
    x, y, z = paper("X"), paper("Y"), paper("Z", title="Title 2")
    write_db(old, [z])
    write_db(current, [x, y, z])
    delta = editions.run(current, old, tmp_path / "report", "en")["delta"]
    assert delta["titles_for_review"] == 1
    assert delta["new_in_review"] == 2
    assert delta["retired_links"] == 0
