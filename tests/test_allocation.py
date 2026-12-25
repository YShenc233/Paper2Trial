"""Small cohorts admit an independent exhaustive enumeration, including every omission."""

from copy import deepcopy
from fractions import Fraction
from itertools import combinations
import json
from pathlib import Path
from random import Random

import pytest

from paper2trial.allocation import analyze, export
from paper2trial.cli import main

DEMO = Path(__file__).resolve().parents[1] / "examples" / "allocation.json"


def make(groups):
    root = json.loads(DEMO.read_text(encoding="utf8"))
    header = root["observations"][0]
    root.update(cases=[], observations=[])
    for i, pairs in enumerate(groups):
        for j, (off, on) in enumerate(pairs):
            name = f"group{i}-case{j}"
            root["cases"].append(dict(id=name, group=f"group{i}", support=header["support"]))
            for enabled, score in [(False, off), (True, on)]:
                for method, s in [("level", 0), ("base", score)]:
                    root["observations"].append(
                        {**header, "case": name, "enabled": enabled, "score": s, "method": method}
                    )
    return root


def values(pairs, h):
    for enabled in combinations(range(len(pairs)), h):
        yield sum(p[i in enabled] for i, p in enumerate(pairs)) / len(pairs)


@pytest.mark.parametrize("n", range(1, 10))
def test_brute(n):
    rng = Random(812 + n)
    for trial in range(4):
        groups = [
            [(rng.randint(-8, 9), rng.randint(-7, 7)) for _ in range(rng.randint(1, 4))] for _ in range(n)
        ]
        pairs = [tuple(Fraction(sum(col), len(col)) for col in zip(*g)) for g in groups]
        data = make(groups)
        rng.shuffle(data["observations"])
        out = analyze(data, count=True)
        assert out["summary"]["groups"] == n
        for h, row in enumerate(out["rows"]):
            ys = list(values(pairs, h))
            assert row["wins"] == sum(x > 0 for x in ys)
            assert row["ties"] == ys.count(0)
            assert row["allocations"] == len(ys)
            assert row["always_wins"] == (min(ys) > 0)
            assert row["positive_mean"] == (sum(ys) > 0)
            assert row["can_win"] == (max(ys) > 0)
            assert row["low"] == float(min(ys))
            assert row["high"] == float(max(ys))
            assert row["mean"] == float(sum(ys) / len(ys))
            if n == 1 or h == n:
                assert row["drop_low"] is row["drop_high"] is row["drop_always_wins"] is None
            else:
                ds = [x for i in range(n) for x in values(pairs[:i] + pairs[i + 1 :], h)]
                assert row["drop_low"] == float(min(ds))
                assert row["drop_high"] == float(max(ds))
                assert row["drop_always_wins"] == (min(ds) > 0)


def test_exact_density_and_direction():
    d = make([[(0.1, -0.1)], [(0.2, -0.2)], [(-0.3, 0.3)]])
    r = analyze(d, count=True)
    assert r["rows"][0]["ties"] == 1
    d["direction"] = "max"
    v = analyze(d, count=True)
    for a, b in zip(r["rows"], v["rows"], strict=True):
        assert a["low"] == -b["high"]
        assert a["wins"] + b["wins"] + a["ties"] == a["allocations"]
    assert v["pin"] != r["pin"]


def test_shared_group_switch_and_ties():
    d = make([[(4, -4), (-4, 4)], [(0, 0)]])
    r = analyze(d, count=True)
    assert r["summary"]["groups"] == 2
    assert all(x["ties"] == x["allocations"] and x["high"] == 0 for x in r["rows"])
    assert not r["summary"]["all_deletions_win"]
    changed = deepcopy(d)
    changed["cases"][1]["group"] = "other"
    assert analyze(changed)["rows"][1]["low"] < 0


def test_no_count_needed_for_large_design():
    d = make([[(1, 2)]] * 36)
    with pytest.raises(ValueError, match="30 groups"):
        analyze(d, count=True)
    q = analyze(d)
    assert q["summary"]["all_coverage_wins"] and q["summary"]["all_deletions_win"]
    assert len(q["rows"]) == 37 and "ties" not in q["rows"][1]


@pytest.mark.parametrize(
    "field,val",
    [
        ("case", "other"),
        ("support", "a" * 64),
        ("enabled", 1),
        ("method", "other"),
        ("seed", True),
        ("seed", 3),
        ("test_read", 0),
        ("test_read", True),
        ("split", "test"),
        ("budget", "different"),
        ("score", True),
        ("score", None),
        ("score", float("inf")),
        ("score", float("nan")),
        ("extra", "value"),
    ],
)
def test_invalid_record(field, val):
    d = make([[(1, 2)]])
    d["observations"][0][field] = val
    with pytest.raises(ValueError):
        analyze(d)


@pytest.mark.parametrize(
    "change",
    [
        "duplicate",
        "missing",
        "repeated_case",
        "same",
        "schema",
        "direction",
        "no_cases",
        "bad_digest",
        "bad_group",
        "no_budget",
    ],
)
def test_invalid_cohort(change):
    d = make([[(1, 2)]])
    if change == "duplicate":
        d["observations"][2] = d["observations"][1]
    if change == "missing":
        d["observations"].pop()
    if change == "repeated_case":
        d["cases"] *= 2
    if change == "same":
        d["candidate"] = d["reference"]
    if change == "schema":
        d["schema"] = True
    if change == "direction":
        d["direction"] = "other"
    if change == "no_cases":
        d["cases"] = []
    if change == "bad_digest":
        d["cases"][0]["support"] = "z" * 64
    if change == "bad_group":
        d["cases"][0]["group"] = " "
    if change == "no_budget":
        del d["budget"]
    with pytest.raises(ValueError):
        analyze(d)


def test_command_and_export(tmp_path):
    folder = tmp_path / "report"
    assert main(["--lang", "zh", "allocation", str(DEMO), "--out", str(folder), "--count"]) == 0
    r = json.loads((folder / "allocation.json").read_bytes())
    assert r == analyze(json.loads(DEMO.read_bytes()), count=True)
    assert "覆盖组数" in (folder / "allocation.html").read_text("utf8")
    assert r["rows"][1]["wins"] == 2 and r["rows"][1]["low"] == float(Fraction(-2, 3))
    assert main(["allocation", str(DEMO), "--out", str(folder)]) == 2
    r["rows"][2]["low"] += 1
    with pytest.raises(ValueError, match="Changed"):
        export(r, tmp_path / "other")
    d = make([[(1, 2)]])
    d["question"] = "<img src=x onerror=alert(5)>"
    d["candidate"] = "<svg/>"
    for a in d["observations"]:
        if a["method"] == "level":
            a["method"] = d["candidate"]
    export(analyze(d), tmp_path / "escaped")
    page = (tmp_path / "escaped" / "allocation.html").read_text("utf8")
    assert "&lt;img" in page and "<img src=x" not in page and "<svg/>" not in page


def test_duplicate_json(tmp_path):
    path = tmp_path / "duplicate.json"
    path.write_text('{"schema":1,"schema":1}', encoding="utf8")
    assert main(["allocation", str(path), "--out", str(tmp_path / "unused")]) == 2
    assert not (tmp_path / "unused").exists()
