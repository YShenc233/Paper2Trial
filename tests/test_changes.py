from copy import deepcopy
import json
from pathlib import Path

import pytest
from paper2trial import changes
from paper2trial.cli import main

ROOT = Path(__file__).parents[1] / "examples"


@pytest.fixture
def pair():
    return [json.loads((ROOT / f"changes-{t}.json").read_bytes()) for t in ("earlier", "later")]


def test_examples(pair):
    delta = changes.compare(*pair)
    assert delta["changed"] == 3 and delta["unchanged"] == 1 and delta["concerns"] == 0
    assert delta["comparable_completions"] == 30
    assert delta["focus"] == {"failure": 1, "null": 1, "locked": 1}
    assert [r["focus"] for r in delta["entries"]] == ["failure", "locked", "null"]
    assert delta["entries"][-1]["screen"]["null_wins"] == 3
    assert delta["entries"][1]["screen"] is None


def test_absent_and_arriving_studies_are_not_completions(pair):
    a, b = pair
    del b["studies"][0]
    b["studies"].append(dict(a["studies"][0], id="new", protocol="f" * 64))
    rows = changes.compare(a, b)
    gone, arrived = [next(z for z in rows["entries"] if z["id"] == key) for key in ("room-1", "new")]
    assert gone["concern"] == "missing" and gone["completed"] is None and gone["screen"] is None
    assert arrived["previous_stage"] is None and arrived["new_completions"] is None
    assert rows["comparable_completions"] == 25


def test_empty_change_and_order(pair):
    a, b = pair
    b["studies"] = list(reversed(deepcopy(a["studies"])))
    r = changes.compare(a, b)
    assert r["entries"] == [] and r["unchanged"] == 4 and r["comparable_completions"] == 0
    for s in pair:
        s["studies"] = []
    assert changes.compare(*pair)["changed"] == 0


@pytest.mark.parametrize(
    "field,v",
    [
        ("id", ""),
        ("id", " leading"),
        ("id", "\x00"),
        ("protocol", "a" * 63),
        ("scope", "test"),
        ("total", False),
        ("total", 0),
        ("completed", 19),
        ("completed", 20.0),
        ("completed", True),
        ("failed", 1),
        ("stage", "ready"),
        ("stage", "running"),
        ("stage", "planned"),
        ("stage", "archived"),
        ("stage", "paused"),
        ("question", ""),
        ("unrecognized", 3),
        ("scope", "locked"),
    ],
)
def test_reject_invalid_study(pair, field, v):
    pair[1]["studies"][0][field] = v
    with pytest.raises(ValueError):
        changes.compare(*pair)


@pytest.mark.parametrize(
    "field,v",
    [
        ("plan", "a"),
        ("candidate", "direct"),
        ("control", ""),
        ("primary", None),
        ("cases", 0),
        ("cases", 21),
        ("null_wins", 11),
        ("null_wins", -1),
        ("null_wins", True),
        ("wins", 11),
        ("wins", False),
        ("wins", -1),
        ("median_gain", float("inf")),
        ("median_gain", float("nan")),
        ("median_gain", "1"),
        ("median_gain", True),
        ("decision", "replicate"),
        ("decision", "success"),
        ("reasons", "no"),
        ("reasons", []),
        ("reasons", [""]),
        ("metric", 1),
    ],
)
def test_reject_bad_screen(pair, field, v):
    pair[1]["studies"][0]["screen"][field] = v
    with pytest.raises(ValueError):
        changes.compare(*pair)


@pytest.mark.parametrize(
    "kind",
    ["time", "future_order", "duplicate", "unicode", "reused", "bad_time", "bad_list", "extra", "removal"],
)
def test_inventory_contract(pair, kind):
    a, b = pair
    if kind == "time":
        b["observed"] = a["observed"]
    if kind == "future_order":
        pair.reverse()
    if kind == "duplicate":
        b["studies"][0]["id"] = b["studies"][1]["id"]
    if kind == "unicode":
        b["studies"][0]["id"] = "e\u0301"
        b["studies"][1]["id"] = "é"
    if kind == "reused":
        b["studies"][0]["protocol"] = b["studies"][1]["protocol"]
    if kind == "bad_time":
        b["observed"] = "2026-02-30T00:00:00Z"
    if kind == "bad_list":
        a["studies"] = {}
    if kind == "extra":
        a["count"] = 5
    if kind == "removal":
        del b["studies"][0]["screen"]
    with pytest.raises(ValueError):
        changes.compare(*pair)


@pytest.mark.parametrize(
    "reason,decision,tag",
    [
        (["regressed f1 (delta)"], "hold", "guard"),
        (["failed safeguard pair"], "hold", "guard"),
        (["too few case wins"], "hold", "diagnose"),
        ([], "replicate", "replicate"),
        (["missing metrics"], "incomplete", "audit"),
        (["weak against null predictor", "failed safeguard activity"], "hold", "null"),
    ],
)
def test_review_priority(pair, reason, decision, tag):
    pair[1]["studies"][0]["screen"].update(reasons=reason, decision=decision)
    assert changes.compare(*pair)["focus"][tag] == 1


def test_finished_but_unscreened(pair):
    pair[1]["studies"][0]["screen"] = None
    assert changes.compare(*pair)["focus"]["audit"] == 1


def test_archives_stay_visible(pair):
    pair[1]["studies"][1]["stage"] = "archived"
    r = changes.compare(*pair)
    assert r["focus"]["archive"] == 1
    assert next(e for e in r["entries"] if e["focus"] == "archive")["failed"] == 1


@pytest.mark.parametrize(
    "kind",
    ["counter_decrease", "protocol_change", "scope_change", "reassigned", "revised_screen", "reopened"],
)
def test_dont_reuse_ambiguous_results(pair, kind):
    a, b = [p["studies"][0] for p in pair]
    if kind == "counter_decrease":
        a.update(failed=1)
    if kind == "protocol_change":
        a["protocol"] = "f" * 64
    if kind == "scope_change":
        a["total"] += 1
    if kind == "reassigned":
        a["id"] = "renamed"
    if kind == "revised_screen":
        a.update(deepcopy(b))
        a["screen"]["wins"] = 8
    if kind == "reopened":
        a.update(stage="archived")
    r = changes.compare(*pair)
    item = next(e for e in r["entries"] if e["id"] == "room-1")
    assert item["concern"] == kind and item["focus"] == "verify"
    assert item["new_completions"] is None and item["screen"] is None
    assert r["comparable_completions"] == 25


def test_replicate_requires_a_defined_primary(pair):
    pair[1]["studies"][0]["screen"].update(median_gain=None, decision="replicate", reasons=[])
    with pytest.raises(ValueError):
        changes.compare(*pair)


def test_cli_html_and_fingerprints(pair, tmp_path):
    pair[1]["studies"][0].update(question="<img src=x onerror=alert(1)>")
    pair[1]["studies"][0]["screen"].update(reasons=["<script>exit()</script>"])
    sources = [tmp_path / f"{i}.json" for i in (0, 1)]
    for src, obj in zip(sources, pair):
        src.write_text(json.dumps(obj), encoding="utf8")
    expected = changes.compare(*pair)
    untouched = deepcopy(expected)
    pair[1]["studies"][0]["screen"]["reasons"].clear()
    assert expected == untouched
    for lang in ("zh", "en"):
        dest = tmp_path / lang
        assert main(["--lang", lang, "changes", *map(str, sources), "--out", str(dest)]) == 0
        assert json.loads((dest / "changes.json").read_bytes()) == expected
        page = (dest / "changes.html").read_text(encoding="utf8")
        assert "<img src=x" not in page and "<script>exit" not in page
        assert "room-1" in page
    expected["entries"][0]["failed"] = 0
    with pytest.raises(ValueError):
        changes.export(expected, tmp_path / "bad")
    assert not (tmp_path / "bad").exists()
    sources[1].write_text('{"studies":[],"studies":[]}', encoding="utf8")
    assert main(["changes", *map(str, sources), "--out", str(tmp_path / "bad")]) == 2
