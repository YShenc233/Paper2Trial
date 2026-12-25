"""Synthetic deposits for completeness, page boundaries and negative controls."""

from dataclasses import replace
from hashlib import sha256
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from paper2trial import annual, program_volumes as volumes
from paper2trial.fetch import checksum


def sample(slug, monkeypatch, n=2):
    v = volumes.VOLUMES[slug]
    rows = []
    for i in range(n):
        row = {
            "DOI": v.prefix + str(i + 1),
            "title": [f"Area <sup>{i}</sup> &amp; coverage"],
            "type": "proceedings-article",
            "container-title": [v.title],
            "published": {"date-parts": [[2026, 10]]},
            "page": "1-6",
        }
        if slug == "sdm":
            row.update(type="book-chapter", ISBN=["9781611979329"])
        rows.append(row)
    if slug in volumes.OMIT:
        rows.append(dict(rows[0], DOI=v.prefix + "5000", title=["Chair welcome"], page="C1-C1"))
        monkeypatch.setitem(volumes.OMIT, slug, {"5000": "Chair welcome"})
    pin = sha256("\n".join(sorted(x["DOI"] for x in rows)).encode()).hexdigest()
    monkeypatch.setitem(volumes.VOLUMES, slug, replace(v, size=len(rows), doi_sha256=pin))
    monkeypatch.setattr(volumes.time, "sleep", lambda _: None)
    return rows


@pytest.mark.parametrize("slug", volumes.VOLUMES)
def test_citation_identity_and_exclusions(monkeypatch, slug):
    rows = sample(slug, monkeypatch)
    entries = list(volumes.records(rows, slug, "Meeting"))
    assert len(entries) == 2
    assert all(r.link == "https://doi.org/" + r.doi and r.status == "indexed" for r in entries)
    assert entries[0].title == "Area0 & coverage"
    rows[0]["title"] = rows[1]["title"]
    assert len(volumes.checked(rows, slug)) == 2  # distinct DOIs survive to ambiguity audit
    with pytest.raises(ValueError):
        annual.parse(b"{}", slug, 2026)


@pytest.mark.parametrize(
    ("slug", "key", "bad"),
    [
        ("iros", "DOI", "10.1109/iros61738.2026.3"),
        ("iros", "container-title", ["Workshop"]),
        ("iros", "page", "i-iv"),
        ("smartgridcomm", "published", {"date-parts": [[2026, 9]]}),
        ("sdm", "ISBN", ["123"]),
        ("sdm", "type", "other"),
        ("siggrapha", "published", {"date-parts": [[2025]]}),
        ("siggrapha", "title", ["<script>Click</script>"]),
        ("siggrapha", "title", ["", "alternate"]),
        ("siggrapha", "title", []),
        ("siggrapha", "injected", "unexpected"),
    ],
)
def test_inconsistent_registration(monkeypatch, slug, key, bad):
    rows = sample(slug, monkeypatch)
    rows[0][key] = bad
    with pytest.raises(ValueError):
        volumes.checked(rows, slug)


def test_do_not_drop_changed_front_matter(monkeypatch):
    rows = sample("iros", monkeypatch)
    rows[-1]["title"] = ["Paper replaces the welcome"]
    with pytest.raises(ValueError, match="exclusion"):
        volumes.checked(rows, "iros")


def response(rows, total):
    stream = MagicMock()
    obj = stream.__enter__.return_value
    obj.status_code = 200
    obj.iter_content.return_value = [
        json.dumps({"message": {"total-results": total, "items": rows, "next-cursor": "opaque"}}).encode()
    ]
    return stream


@pytest.mark.parametrize("error", ["duplicate", "short", "count", "cursor", "redirect", "size"])
def test_reject_page_issues_and_keep_previous_snapshot(monkeypatch, error, tmp_path):
    rows = sample("siggrapha", monkeypatch, 601)
    session = SimpleNamespace(
        get=MagicMock(side_effect=[response(rows[:600], 601), response(rows[600:], 601)])
    )
    snapshot = annual.snapshot(tmp_path, "siggrapha", 2026, session=session)
    assert session.get.call_count == 2
    assert session.get.call_args.kwargs["params"]["cursor"] == "opaque"
    assert session.get.call_args.kwargs["allow_redirects"] is False
    assert len(list(annual.records(snapshot, "siggrapha", "Venue", 2026))) == 601
    before = checksum(snapshot)
    first = response(rows[:600], 601)
    second = response(rows[600:], 601)
    if error == "duplicate":
        second = response(rows[:1], 601)
    if error == "short":
        second = response([], 601)
    if error == "count":
        second = response(rows[600:], 602)
    if error == "cursor":
        first.__enter__.return_value.iter_content.return_value = [
            json.dumps({"message": {"total-results": 601, "items": rows[:600]}}).encode()
        ]
    if error == "redirect":
        second.__enter__.return_value.status_code = 302
    if error == "size":
        second.__enter__.return_value.iter_content.return_value = [b"a" * 4_000_001]
    session.get = MagicMock(side_effect=[first, second])
    with pytest.raises(ValueError):
        annual.snapshot(tmp_path, "siggrapha", 2026, session=session, refresh=True)
    assert checksum(snapshot) == before
    assert not list(snapshot.parent.glob("*.part"))
