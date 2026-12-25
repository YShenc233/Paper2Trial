"""Exercise the review queue with complete synthetic top-k reports."""

import copy
import json
from pathlib import Path

import pytest

from paper2trial import blindspots, cli, reading_changes as changes
from paper2trial.trials import digest


def inventory(a="ab", b="bc", abstracts="", observed="", with_pin=True):
    assert len(a) == len(b)
    items = {}
    panels = []
    all_work = sorted(set(a + b + abstracts + observed))
    for scope, group, first, second in [
        ("all", "abcdefg", a, b),
        ("observed", abstracts, observed, observed),
    ]:
        stats = blindspots.compare(
            *[[(1.0 - i * 0.1, w) for i, w in enumerate(lst)] for lst in (first, second)]
        )
        panels.append(dict(question=1, prompt="energy use", scope=scope, eligible=len(group), **stats))
        for h in stats["hits"]:
            w = h["work"]
            entry = items.setdefault(
                w,
                dict(
                    work=w,
                    title="Item " + w,
                    year=2026,
                    venue="Venue",
                    link="https://example.org/" + w,
                    doi="",
                    doi_count=0,
                    with_abstract=w in abstracts,
                    status="indexed",
                    repositories=[],
                    appearances=[],
                ),
            )
            if with_pin:
                entry["reading_fingerprint"] = digest([w, "text" if w in abstracts else ""])
            entry["appearances"].append(
                dict(
                    question=1,
                    scope=scope,
                    view=h["view"],
                    title_rank=h["title_rank"],
                    extended_rank=h["extended_rank"],
                )
            )
    return dict(
        space="local",
        revision="r1",
        examined=7,
        with_abstract=len(abstracts),
        digest=digest(all_work),
        include_keywords=False,
        limit=len(a),
        comparisons=panels,
        items=list(items.values()),
    )


def at(d, w="a"):
    return next(i for i in d["items"] if i["work"] == w)


def repo(name="lab/example"):
    return dict(
        repo=name,
        url="https://github.com/" + name,
        evidence_url="https://example.org/paper",
        relation="listed",
        state="available",
        spdx="MIT",
        revision="1" * 40,
        checked=120,
        points=9,
        recognized=True,
    )


def test_enter_leave_rank_and_route():
    a = inventory("acb", "bac")
    b = inventory("bda", "dab")
    saved = copy.deepcopy(a)
    x = changes.compare(a, b)
    v = x["summary"]
    assert v["retained"] == 2 and v["rank_only"] == 2
    assert v["entered"] == v["left"] == v["to_recheck"] == 1
    assert x["items"] == [dict(work="d", title="Item d")]
    assert a == saved
    assert changes.compare(a, inventory("acb", "bac"))["changes"] == []
    assert changes.compare(inventory(), inventory("cb", "ba"))["summary"]["routes"] == 2


def test_abstract_corpus_grows():
    x = changes.compare(inventory(), inventory(abstracts="ad", observed="da"))
    assert x["summary"]["to_recheck"] == 2
    assert x["summary"]["abstract"] == x["summary"]["text"] == 1
    assert x["items"][0]["work"] == "a"
    assert x["summary"]["text_compared"] == 3


def test_text_change_within_one_scope():
    a = inventory(abstracts="bc", observed="bc")
    b = copy.deepcopy(a)
    at(b, "b")["reading_fingerprint"] = digest(["b", "changed"])
    assert changes.compare(a, b)["changes"][0]["reasons"] == ["text"]
    row = dict(title="Topic", keywords="test", abstract="a" * 2600)
    f = blindspots.reading_fingerprint(row, False)
    assert f != blindspots.reading_fingerprint(dict(row, abstract="a" * 2601), False)
    assert f == blindspots.reading_fingerprint(dict(row, keywords=""), False)
    assert f != blindspots.reading_fingerprint(row, True)


def test_legacy_inputs_have_unknown_text():
    a, b = inventory(with_pin=False), inventory()
    for old, new in [(a, a), (b, a), (a, b)]:
        x = changes.compare(old, new)
        assert x["summary"]["unknown_text"] == 3 and not x["summary"]["text_compared"]
        assert not x["items"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("state", "missing"),
        ("state", "stale"),
        ("revision", "e" * 40),
        ("recognized", False),
        ("relation", "search"),
        ("spdx", "Apache-2.0"),
        ("evidence_url", "https://example.com/deleted"),
    ],
)
def test_substantive_repository_change(field, value):
    old = inventory()
    at(old)["repositories"] = [repo()]
    fresh = copy.deepcopy(old)
    at(fresh)["repositories"][0][field] = value
    delta = changes.compare(old, fresh)
    assert len(delta["items"]) == 1 and delta["changes"][0]["reasons"] == ["code"]
    assert delta["changes"][0]["code_changes"][0]["current"][field] == value


def test_added_removed_and_rechecked():
    a, b = inventory(), inventory()
    at(a)["repositories"] = [repo(), repo("lab/next")]
    at(b)["repositories"] = [dict(repo("lab/next"), checked=121), repo("Lab/Example")]
    assert changes.compare(a, b)["summary"]["unchanged"] == 3
    at(b)["repositories"].pop()
    for old, new in ((a, b), (b, a)):
        assert changes.compare(old, new)["summary"]["code"] == 1


@pytest.mark.parametrize(
    "field,value",
    [
        ("year", 2025),
        ("venue", "Venue B"),
        ("doi", "10.1000/a"),
        ("link", "https://example.org/corrected"),
        ("title", "Corrected"),
        ("status", "accepted"),
    ],
)
def test_work_change_has_precedence(field, value):
    a, b = inventory(), inventory()
    at(b)[field] = value
    report = changes.compare(a, b)
    assert len(report["items"]) == 1
    assert report["summary"]["status" if field == "status" else "identity"] == 1


@pytest.mark.parametrize(
    "field,value", [("space", "new"), ("revision", "other"), ("include_keywords", True)]
)
def test_settings_cannot_change(field, value):
    with pytest.raises(ValueError, match="identical"):
        changes.compare(inventory(), dict(inventory(), **{field: value}))


def test_no_silent_change_of_cutoff_or_prompt():
    a = inventory()
    for p in a["comparisons"]:
        p["prompt"] = "different task"
    for b in (inventory(), inventory("abc", "aef")):
        with pytest.raises(ValueError, match="identical"):
            changes.compare(a, b)


@pytest.mark.parametrize(
    "action",
    [
        lambda d: d["items"].append(d["items"][0]),
        lambda d: d["items"].pop(),
        lambda d: at(d)["appearances"].clear(),
        lambda d: at(d).pop("reading_fingerprint"),
        lambda d: at(d).update(reading_fingerprint="x"),
        lambda d: d.update(examined=1),
        lambda d: d.update(limit=True),
        lambda d: d.update(digest="x"),
        lambda d: d.update(items=3),
        lambda d: d.update(include_keywords=1),
        lambda d: at(d).update(repositories=[repo(), repo("LAB/Example")]),
        lambda d: at(d).update(repositories=[dict(repo(), url="https://other.org/")]),
        lambda d: at(d).update(repositories=[dict(repo(), recognized="yes")]),
        lambda d: at(d).update(with_abstract=True),
        lambda d: at(d).update(doi_count=2),
        lambda d: at(d).update(status="withdrawn"),
        lambda d: d["comparisons"].pop(),
        lambda d: d["comparisons"].reverse(),
        lambda d: d["comparisons"][1].update(prompt="changed"),
        lambda d: d["comparisons"][0].update(eligible=1),
        lambda d: d["comparisons"][0].update(shared=0),
        lambda d: d["comparisons"][0]["hits"].pop(),
        lambda d: d["comparisons"][0]["hits"][0].update(work="x"),
        lambda d: d["comparisons"][0]["hits"][0].update(title_score=float("nan")),
        lambda d: d["comparisons"][0]["hits"][0].update(title_score=0.01),
        lambda d: d["comparisons"][0]["hits"][0].update(title_rank=2),
        lambda d: d["comparisons"][0]["hits"][0].update(view="both"),
    ],
)
def test_corruption(action):
    data = inventory()
    action(data)
    with pytest.raises(ValueError):
        changes.compare(data, inventory())


def test_report_frozen_and_escaped(tmp_path):
    x = inventory("be", "bd")
    at(x, "d").update(title="<img src=x onerror=bad>", link="javascript:bad()")
    out = changes.compare(inventory(), x)
    changes.export(out, tmp_path, "zh")
    html = (tmp_path / "reading-changes.html").read_text("utf8")
    assert (
        "新进候选" in html
        and "<img src=x" not in html
        and "javascript:bad" not in html
        and "&lt;img" in html
    )
    assert json.loads((tmp_path / "reading-changes.json").read_bytes()) == out
    selected = json.loads((tmp_path / "to-review.json").read_bytes())
    assert {r["work"] for r in selected["items"]} == {"d", "e"} and selected["reading_pin"] == out["pin"]
    assert all(set(r) == {"work", "title"} for r in selected["items"])
    with pytest.raises(ValueError, match="new output"):
        changes.export(out, tmp_path)
    out["changes"].clear()
    with pytest.raises(ValueError, match="Changed"):
        changes.export(out, tmp_path / "next")


@pytest.mark.parametrize("delta", [False, 0.0, True, 1.0])
def test_reject_numeric_lookalikes_in_rank_change(delta):
    report = inventory()
    hit = next(h for h in report["comparisons"][0]["hits"] if h["view"] == "both")
    hit["rank_change"] = delta
    with pytest.raises(ValueError, match="rank"):
        changes.validate(report)


def test_cli(tmp_path):
    a, b = [tmp_path / f"{tag}.json" for tag in ("first", "second")]
    a.write_text(json.dumps(inventory()), "utf8")
    b.write_text(json.dumps(inventory("cb", "ca")), "utf8")
    args = ["reading-changes", str(a), str(b), "--out", str(tmp_path / "result")]
    assert cli.main(args) == 0
    report = json.loads((tmp_path / "result" / "reading-changes.json").read_bytes())
    assert report["summary"]["to_recheck"] == 0
    assert cli.main(args) == 2
    b.write_text('{"limit":2,"limit":2}', "utf8")
    args[-1] = str(tmp_path / "other")
    assert cli.main(args) == 2 and not Path(args[-1]).exists()
