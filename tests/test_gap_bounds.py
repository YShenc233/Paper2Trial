"""Small exhaustive witnesses for sharp paired loss bounds and additional erasures."""

from copy import deepcopy
from fractions import Fraction
import itertools
import json
from pathlib import Path
import random

import pytest

from paper2trial import gap_bounds as gap
from paper2trial.cli import main

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
PLAN = EXAMPLES / "gap-forecast.json"
VALID = EXAMPLES / "gap-valid.json"
PIN = "dbf88709691c7df4039423721f08654282a83889bb7a12d6c6a2324015e9d64e"


def make(rows):
    p = dict(partition="valid", period_s=30, methods=["old", "new"], segments=[])
    d = dict(partition="valid", segments=[])
    for t, a, b, y in rows:
        p["segments"].append(dict(unit="u", start=t, first_w=[a], second_w=[b]))
        d["segments"].append(dict(unit="u", start=t, target_w=[y]))
    return p, d


def analyze(rows):
    p, d = make(rows)
    return gap.analyze(p, d, pin=gap.lock(p)["policy_pin"])["units"][0]


def test_example():
    policy = json.loads(PLAN.read_bytes())
    actual = json.loads(VALID.read_bytes())
    old = deepcopy(policy)
    r = gap.analyze(policy, actual, pin=PIN)
    assert policy == old
    a, b = r["units"]
    assert (a["observed_gain_w"], a["lower_w"], a["upper_w"]) == (3, 2, 2.5)
    assert (a["additional_labels"], a["span_ticks"], a["span_start"], a["span_observed"]) == (2, 6, 0, 2)
    assert (b["observed_gain_w"], b["lower_w"], b["upper_w"]) == (2, -1.5, 3.5)
    assert b["additional_labels"] == b["span_ticks"] == 0 and b["span_start"] is None
    s = r["summary"]
    assert (s["lower_w"], s["upper_w"], s["certified_units"], s["certified"]) == (0.25, 3, 1, True)
    assert s["observed_gain_w"] == 2.5


def test_brute_force():
    rng = random.Random(7912)
    for trial in range(120):
        n = rng.randint(1, 8)
        rows = [
            (i * 3 + (i % 2), rng.randint(0, 8), rng.randint(0, 8), rng.choice([None, 0, 1, 2, 3, 7]))
            for i in range(n)
        ]
        rng.shuffle(rows)
        a = analyze(rows)

        def gain(y_fill):
            return sum(abs(x - y) - abs(z - y) for (t, x, z, r), y in zip(rows, y_fill))

        # The two endpoints are attained by setting each unknown to one of its forecasts.
        def worst(lost):
            return gain([x if r is None or t in lost else r for t, x, z, r in rows])

        best = gain([z if r is None else r for t, x, z, r in rows])
        lo = Fraction(worst(set()), n)
        assert Fraction(a["lower_w"]) <= lo and a["lower_w"] == pytest.approx(float(lo))
        assert Fraction(a["upper_w"]) >= Fraction(best, n)
        assert a["upper_w"] == pytest.approx(best / n)
        assert a["certified"] == (lo > 0)
        known = sorted(t for t, _, _, r in rows if r is not None)
        brute = min(
            size
            for size in range(len(known) + 1)
            if any(worst(s) <= 0 for s in itertools.combinations(known, size))
        )
        assert brute == a["additional_labels"]
        if brute:
            smallest = min(
                (e - b + 1, b, sum(b <= t <= e for t in known))
                for b in known
                for e in known
                if b <= e and worst({t for t in known if b <= t <= e}) <= 0
            )
            assert (a["span_ticks"], a["span_start"], a["span_observed"]) == smallest


def test_empty_truth_ties_precision_and_missing_rows():
    r = analyze([(4, 10, 10, None), (7, 1, 3, None)])
    assert r["observed_gain_w"] is None and r["lower_w"] == -1 and r["upper_w"] == 1
    assert not analyze([(0, 1, 1, 5)])["certified"]
    assert not analyze([(0, 3, 2, 0), (1, 0, 1, None)])["certified"]
    r = analyze([(0, 1e18, 0, 0), (3, 0, 1e18, 0), (5, 1, 0, 0)])
    assert r["certified"] and r["lower_w"] > 0
    with pytest.raises(ValueError):
        analyze([(0, 5e-324, 0, 0), (1, 0, 0, 0)])


@pytest.mark.parametrize("bad", [True, float("nan"), -1, "0", {}, float("inf")])
def test_bad_forecast_and_target(bad):
    with pytest.raises(ValueError):
        analyze([(0, 1, bad, None)])
    with pytest.raises(ValueError):
        analyze([(0, 1, 0, bad)])


def test_reject_pin_coverage_and_partition():
    p, d = make([(0, 1, 0, 0), (2, 1, 0, None)])
    pin = gap.lock(p)["policy_pin"]
    with pytest.raises(ValueError):
        gap.analyze(p | {"methods": ["x", "y"]}, d, pin=pin)
    with pytest.raises(ValueError):
        gap.lock(p | {"partition": "test"})
    with pytest.raises(ValueError):
        gap.lock(p | {"methods": ["a", "a"]})
    with pytest.raises(ValueError):
        gap.lock(p | {"period_s": True})
    with pytest.raises(ValueError):
        gap.lock(p | {"segments": p["segments"] * 2})
    with pytest.raises(ValueError):
        gap.analyze(p, d | {"partition": "train"}, pin=pin)
    with pytest.raises(ValueError):
        gap.analyze(p, d | {"segments": d["segments"][:1]}, pin=pin)
    with pytest.raises(ValueError):
        gap.analyze(p, d | {"segments": d["segments"] * 2}, pin=pin)
    p["segments"][0]["second_w"].append(0)
    with pytest.raises(ValueError):
        gap.lock(p)


@pytest.mark.parametrize(("lang", "text"), [("en", "Lower W"), ("zh", "下界 W")])
def test_cli(tmp_path, capsys, lang, text):
    assert main(["gap-lock", str(PLAN)]) == 0
    assert json.loads(capsys.readouterr().out)["policy_pin"] == PIN
    out = tmp_path / "report"
    args = ["--lang", lang, "gap-bound", str(PLAN), str(VALID), "--pin", PIN, "--out", str(out)]
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["certified_units"] == 1
    assert json.loads((out / "bounds.json").read_bytes())["pin"] == PIN
    assert text in (out / "bounds.html").read_text(encoding="utf-8")
    assert main(args) == 2
    assert (
        main(["gap-bound", str(PLAN), str(tmp_path / "absent"), "--out", str(out), "--pin", "stale"]) == 2
    )
    assert "policy pin" in capsys.readouterr().err
