from copy import deepcopy
from itertools import combinations
from pathlib import Path
from statistics import mean
import json

import pytest

from paper2trial import fetch, spans
from paper2trial.cli import main


def example(**kwargs):
    a = dict(
        population_id="demo",
        split="train",
        capacity=2,
        step_seconds=4,
        starts=[0, 8, 16, 24, 32, 64, 72, 80, 88],
        budget=4,
        widths=[1, 2, 4],
        edge="left",
    )
    return {**a, **kwargs}


def counts(p):
    return dict(
        calendar=p["calendar"],
        split="train",
        positive=1,
        negative=1,
        rows=[[t, x] for t, x in zip(example()["starts"], [2, 2, 0, 0, 1, 0, 0, 0, 0])],
    )


def test_exact_with_gaps_and_retrospective_join():
    s = example()
    p = spans.plan(s, seed=1)
    c = counts(p)
    before = deepcopy(p)
    c["rows"].reverse()
    x = spans.audit(s, p, c, pin=p["pin"])
    assert p == before
    assert p["seconds"] == 32 and p["eligible"] == 8 and p["stretches"] == 2 and p["inclusion"] == 0.5
    assert p["eligible_indices"] == [0, 1, 2, 3, 5, 6, 7, 8]
    assert p["quotes"][0]["available_alone"] == 9
    assert (x["all_positives"], x["retained_positives"]) == (5, 4)
    for r, q in zip(x["reports"], p["quotes"]):
        w = q["width"]
        start = [s["starts"][i] for i in p["eligible_indices"][::w]]
        counter = dict(c["rows"])
        costs = []
        scores = []
        for choice in combinations(start, q["requests"]):
            costs.append(1 + sum(b - a > 8 * w for a, b in zip(choice, choice[1:])))
            scores.append(sum(counter[t + 8 * j] for t in choice for j in range(w)))
        assert q["expected_runs"] == pytest.approx(mean(costs))
        assert r["risk"]["no_activity"]["value"] == pytest.approx(scores.count(0) / len(scores))
        assert r["risk"]["expected_positives"] == pytest.approx(mean(scores))
        assert r["risk"]["unsupported"]["value"] == mean(z in (0, 8) for z in scores)
        assert r["realized_positive_readings"] == sum(counter[s["starts"][i]] for i in q["indices"])
        assert len(set(q["indices"])) == 4
        assert q["runs"] == 1 + sum(b - a > 8 * w for a, b in zip(q["starts"], q["starts"][1:]))


def test_non_nested_widths_and_full_budget():
    p = spans.plan(
        example(starts=[8 * i for i in range(7)], budget=6, widths=[2, 3, 6], edge="right"), seed=9
    )
    assert p["tile"] == 6 and p["eligible_indices"] == [1, 2, 3, 4, 5, 6]
    assert all(q["runs"] == q["expected_runs"] == 1 for q in p["quotes"])
    assert all(q["indices"] == p["eligible_indices"] for q in p["quotes"])


@pytest.mark.parametrize(
    "changes",
    [
        {"split": "valid"},
        {"split": "test"},
        {"starts": [0, 8, 14, 32]},
        {"starts": [0, 16, 8, 24]},
        {"starts": [0, 8, 8, 32]},
        {"starts": [0, 8, 32, 48]},
        {"starts": [0, 8, 16, True]},
        {"step_seconds": 0},
        {"capacity": False},
        {"capacity": 10_000_000},
        {"edge": "middle"},
        {"widths": [2, 2]},
        {"widths": [3]},
        {"widths": []},
        {"budget": 99},
        {"budget": -1},
        {"positive": 4},
        {"population_id": " hidden"},
    ],
)
def test_invalid_calendar(changes):
    with pytest.raises(ValueError):
        spans.plan(example(**changes))


def test_plan_replay_and_counts_safety():
    s = example()
    p = spans.plan(s, seed=15)
    c = counts(p)
    for key, alt in (
        ("split", "test"),
        ("calendar", "other"),
        ("rows", c["rows"][:-1]),
        ("rows", c["rows"] + [[7, 2]]),
        ("rows", c["rows"] + [[8, 2]]),
        ("rows", [[8, False]]),
        ("rows", [[0, 3], *c["rows"][1:]]),
        ("negative", False),
        ("positive", 129),
    ):
        with pytest.raises(ValueError):
            spans.audit(s, p, {**c, key: alt}, pin=p["pin"])
    with pytest.raises(ValueError, match="pin"):
        spans.audit(s, p, c, pin="0" * 64)
    with pytest.raises(ValueError):
        spans.audit({**s, "edge": "right"}, p, c, pin=p["pin"])
    p["quotes"][0]["indices"][0] = 1
    with pytest.raises(ValueError, match="pin"):
        spans.audit(s, p, c, pin=p["pin"])


def test_plan_without_seed_and_cli(tmp_path):
    s = example(population_id="<tag>")
    p = spans.plan(s)
    assert all("indices" not in q for q in p["quotes"])
    f = tmp_path / "s.json"
    f.write_text(json.dumps(s))
    out = tmp_path / "first"
    args = ["spans", str(f), "--out", str(out)]
    assert main(args) == 0 and main(args) == 2
    assert json.loads((out / "plan.json").read_text()) == p
    assert "<tag>" not in (out / "spans.html").read_text("utf8")
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps(counts(p)))
    out2 = tmp_path / "second"
    extra = ["--plan", str(out / "plan.json"), "--labels", str(labels), "--pin", p["pin"]]
    cmd = ["--lang", "zh", *args[:-1], str(out2)]
    assert main(cmd + extra[:2]) == 2
    assert main(cmd + extra + ["--propose", "4"]) == 2
    assert main(cmd + extra) == 0
    assert (out2 / "support.json").is_file()
    assert "共同范围" in (out2 / "spans.html").read_text("utf8")


@pytest.mark.parametrize("failures", [0, 2, 5])
def test_record_write_retries_locked_target_and_preserves_old(tmp_path, monkeypatch, failures):
    dest = tmp_path / "record.json"
    dest.write_text("old")
    original = Path.replace
    calls = []
    waits = []

    def locked(path, target):
        calls.append(1)
        assert dest.read_text() == "old"
        if len(calls) <= failures:
            raise PermissionError("locked by reader")
        return original(path, target)

    monkeypatch.setattr(Path, "replace", locked)
    monkeypatch.setattr(fetch.time, "sleep", waits.append)
    if failures == 5:
        with pytest.raises(PermissionError):
            fetch.save_json(dest, [1])
        assert dest.read_text() == "old"
    else:
        fetch.save_json(dest, [1])
        assert json.loads(dest.read_text()) == [1]
    assert len(waits) == min(failures, 4) and sum(waits) < 0.4
    assert list(tmp_path.iterdir()) == [dest]
