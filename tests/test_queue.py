from copy import deepcopy
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path

import pytest
from paper2trial import queue
from paper2trial.cli import main

EXAMPLE = Path(__file__).parents[1] / "examples/queue.json"
NOW = datetime(2026, 6, 1, 9, tzinfo=UTC)


@pytest.fixture
def spec():
    return json.loads(EXAMPLE.read_bytes())


def at(spec, seconds=0):
    return queue.assess(spec, now=NOW + timedelta(seconds=seconds))


@pytest.mark.parametrize("left", [0, 1, 24, 25])
def test_threshold_inclusive_has_priority_over_review(spec, left):
    spec["remaining_percent"] = left
    spec["pools"][0]["studies"][2]["stage"] = "failed"
    old = deepcopy(spec)
    out = at(spec)
    assert spec == old and out["action"] == "stop"
    assert out["stop_research"] and out["review_after_minutes"] is None
    assert out["detached_jobs"] == 8 and out["pools"][0]["needs_review"] == ["requests"]


def test_slots_age_and_readiness(spec):
    spec["remaining_percent"] = 26
    result = at(spec)
    pool = result["pools"][0]
    assert not result["stop_research"] and result["action"] == "prepare"
    assert pool["first_free_minutes"] == [230, 380]
    assert pool["empty_minutes"] == [280, 440]
    assert pool["prepared"] == ["requests"] and pool["research"] == ["coupling"]
    assert pool["lead_shortfall_minutes"] == 10
    spec["lead_minutes"] = 230
    assert at(spec)["action"] == "investigate"
    assert at(spec)["review_after_minutes"] == 90
    assert at(spec, 1)["pools"][0]["first_free_minutes"] == [229, 379]
    assert at(spec, 900)["pools"][0]["empty_minutes"] == [265, 425]


@pytest.mark.parametrize("age,left", [(-1, 90), (901, 26), (0, None), (800, None)])
def test_refresh(spec, age, left):
    spec["remaining_percent"] = left
    out = at(spec, age)
    assert out["stop_research"] and out["action"] == "refresh"
    assert out["review_after_minutes"] is None


def test_pool_with_attached_or_idle_worker(spec):
    p = spec["pools"][0]
    p["detached"] = False
    v = at(spec)
    assert v["detached_jobs"] == 0 and v["action"] == "verify"
    assert v["pools"][0]["empty_minutes"] == [0, 0]
    assert v["pools"][0]["accepted_jobs"] == 8
    p["detached"] = True
    p["studies"].pop(1)
    v = at(spec)["pools"][0]
    assert v["first_free_minutes"] == [0, 0] and v["empty_minutes"] == [20, 50]
    p["studies"] = []
    assert at(spec)["action"] == "prepare"


def test_parallel_pools(spec):
    spec["pools"].append(dict(pool="CPU", workers=1, basis="past fit", studies=[], detached=True))
    spec["lead_minutes"] = 30
    assert at(spec)["action"] == "prepare"
    spec["pools"][1]["studies"].append(spec["pools"][0]["studies"].pop(2))
    spec["pools"][1]["studies"][0]["stage"] = "review"
    v = at(spec)
    assert v["review_after_minutes"] == 0 and v["action"] == "review" and v["detached_jobs"] == 8


def test_idle_before_next_review(spec):
    spec["pools"][0]["workers"] = 1
    spec["pools"][0]["studies"].pop(1)
    assert at(spec, 60)["review_after_minutes"] == 19


@pytest.mark.parametrize(
    "field,value",
    [
        ("remaining_percent", True),
        ("remaining_percent", -1),
        ("remaining_percent", 101),
        ("reserve_percent", 101),
        ("review_minutes", 0),
        ("lead_minutes", -2),
        ("fresh_minutes", 0),
        ("observed", "2026-2-1"),
        ("observed", "2026-02-31T00:00:00Z"),
        ("pools", []),
        ("pools", None),
    ],
)
def test_invalid_config(spec, field, value):
    spec[field] = value
    with pytest.raises(ValueError):
        at(spec)


@pytest.mark.parametrize(
    "field,value",
    [
        ("stage", "blind"),
        ("id", "duration"),
        ("evidence", ""),
        ("protocol", "xyz"),
        ("protocol", "f" * 65),
        ("control", "a\n"),
        ("minutes", [5, 3]),
        ("minutes", [2]),
        ("jobs", True),
        ("jobs", 3),
        ("minutes", [0, 1]),
        ("jobs", 2.0),
        ("test_read", True),
        ("command", "run"),
    ],
)
def test_invalid_job(spec, field, value):
    spec["pools"][0]["studies"][0][field] = value
    with pytest.raises(ValueError):
        at(spec)


def test_duplicate_normalization_and_order(spec):
    studies = spec["pools"][0]["studies"]
    studies[0]["id"] = "e\u0301"
    studies[1]["id"] = "é"
    with pytest.raises(ValueError, match="Duplicate"):
        at(spec)
    studies[0]["id"] = "a"
    studies.reverse()
    with pytest.raises(ValueError, match="before"):
        at(spec)


def test_read_only_replay(spec, tmp_path):
    spec["pools"][0]["studies"][1]["next"] = "<img src=x>"
    spec["pools"][0]["studies"][0]["question"] = "<script>exit()</script>"
    expected = queue.assess(spec, replay=True)
    assert expected["stop_research"] and expected["review_after_minutes"] is None
    source = tmp_path / "source.json"
    source.write_text(json.dumps(spec), encoding="utf8")
    for lang in ("en", "zh"):
        dest = tmp_path / lang
        assert main(["--lang", lang, "queue", str(source), "--replay", "--out", str(dest)]) == 0
        assert expected == json.loads((dest / "queue.json").read_bytes())
        html = (dest / "queue.html").read_text(encoding="utf8")
        assert "<img src=x" not in html and "<script>exit()" not in html
    expected["detached_jobs"] = 100
    with pytest.raises(ValueError):
        queue.export(expected, tmp_path / "bad")
    assert not (tmp_path / "bad").exists()
    source.write_text('{"reserve_percent":25,"reserve_percent":0}', encoding="utf8")
    assert main(["queue", str(source), "--out", str(tmp_path / "bad")]) == 2
