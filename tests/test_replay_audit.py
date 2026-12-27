"""Paired arithmetic, frozen predictors, invalid traces and local exports."""

from copy import deepcopy
from fractions import Fraction
import json
from pathlib import Path
from random import Random
from statistics import mean

import pytest

from paper2trial.cli import main
from paper2trial.replay_audit import analyze, lock, verify
from paper2trial.trials import digest

ROOT = Path(__file__).resolve().parents[1] / "examples"
PLAN = ROOT / "replay-policy.json"
DATA = ROOT / "replay-valid.json"
PIN = "e227e7f6c201882bfb4b0e4c746e5772c9d1a725dfcd06bf5307f0bbd3f37626"


def example():
    return json.loads(PLAN.read_bytes()), json.loads(DATA.read_bytes())


def test_hidden_training_cost_and_change_in_winner():
    plan, records = example()
    original = deepcopy((plan, records))
    assert lock(plan)["policy_pin"] == PIN
    r = analyze(plan, records, pin=PIN)
    assert original == (plan, records)
    assert verify(r, plan, records, pin=r["pin"])
    assert (r["fit_slots"], r["evaluations"]) == (4, 8)
    s = r["summary"]
    assert s["nn"] == s["ss"] == 9 and s["total"] == 0
    assert s["reporting"] == -1 and s["training"] == 1
    assert s["mean_abs_reporting"] == 2
    assert s["native_reporting"] == 1.5 and s["replay_training"] == -1.5
    assert s["optimistic"] == s["pessimistic"] == s["unit_reversals"] == 1
    assert s["tied"] == 0 and s["opposed"] and s["reversed"]
    assert s["deletion_min"] == -3 and s["deletion_max"] == 1
    assert not r["rows"][1]["reversed"]
    r["summary"]["n"] = 3
    with pytest.raises(ValueError):
        verify(r, plan, records, pin=r["pin"])


def test_order_does_not_change_estimates_but_changes_evidence_pin():
    plan, records = example()
    a = analyze(plan, records, pin=PIN)
    records["rows"].reverse()
    b = analyze(plan, records, pin=PIN)
    assert a["pin"] != b["pin"]
    assert a["summary"] == b["summary"] and a["rows"] == b["rows"]
    with pytest.raises(ValueError):
        verify(b, plan, records, pin=a["pin"])


def test_same_inputs_and_models_single_unit():
    plan, records = example()
    plan["units"].pop()
    records["policy_pin"] = pin = lock(plan)["policy_pin"]
    records["rows"] = rows = records["rows"][:4]
    for k in ("train_input", "model", "input", "loss", "prediction"):
        for r in rows:
            r[k] = rows[0][k]
    s = analyze(plan, records, pin=pin)["summary"]
    assert s["tied"] == 1 and s["total"] == 0 and not s["reversed"]
    assert s["deletion_min"] is s["deletion_max"] is None
    rows[1]["prediction"] = "0" * 64
    with pytest.raises(ValueError, match="predictions"):
        analyze(plan, records, pin=pin)
    rows[1]["prediction"] = rows[0]["prediction"]
    rows[1]["loss"] = 999
    with pytest.raises(ValueError, match="losses"):
        analyze(plan, records, pin=pin)


@pytest.mark.parametrize("name", "initial budget support order target train_input input model".split())
def test_changed_matching_trace(name):
    plan, records = example()
    records["rows"][2][name] = "f" * 64
    with pytest.raises(ValueError):
        analyze(plan, records, pin=PIN)


@pytest.mark.parametrize("value", [False, True, 1.0, "1", -1, 2**64, None])
def test_illegal_seeds(value):
    plan, records = example()
    records["rows"][1]["seed"] = value
    with pytest.raises(ValueError):
        analyze(plan, records, pin=PIN)
    plan["seeds"] = [value]
    with pytest.raises(ValueError):
        lock(plan)


@pytest.mark.parametrize("x", [-1, False, None, float("nan"), float("inf"), "0", 10**400])
def test_illegal_losses(x):
    plan, records = example()
    records["rows"][0]["loss"] = x
    with pytest.raises(ValueError):
        analyze(plan, records, pin=PIN)


def test_bad_pairings_and_split_are_not_silently_dropped():
    plan, src = example()
    rows = src["rows"]
    for records in (
        dict(src, test_read=0),
        dict(src, test_read=True),
        dict(src, split="test"),
        dict(src, policy_pin=PIN.upper()),
        dict(src, rows=rows[1:]),
        dict(src, rows=rows + [rows[0]]),
        dict(src, rows=[rows[1], *rows[1:]]),
        dict(src, extra=1),
    ):
        with pytest.raises(ValueError):
            analyze(plan, records, pin=PIN)
    for change in (
        {"train": "wrong"},
        {"unit": "other"},
        {"evaluate": "raw"},
        {"extra": 2},
        {"prediction": "ABC"},
        {"order": rows[0]["order"].upper()},
    ):
        records = deepcopy(src)
        records["rows"][0].update(change)
        with pytest.raises(ValueError):
            analyze(plan, records, pin=PIN)
    for units in ([], ["a", "a"], ["é", "e\u0301"], [" a"], ["a\n"]):
        with pytest.raises(ValueError):
            lock(dict(plan, units=units))


@pytest.mark.parametrize("axis", ["unit", "seed"])
def test_deterministic_inference_between_quartets(axis):
    plan, src = example()
    a = src["rows"][:4]
    b = deepcopy(a)
    if axis == "unit":
        for row in b:
            row["unit"] = plan["units"][1]
    else:
        plan.update(units=plan["units"][:1], seeds=[1, 2])
        for row in b:
            row["seed"] = 2
    pin = lock(plan)["policy_pin"]
    records = dict(src, policy_pin=pin, rows=a + b)
    assert analyze(plan, records, pin=pin)["fit_slots"] == 4
    b[0]["prediction"] = "f" * 64
    with pytest.raises(ValueError, match="predictions"):
        analyze(plan, records, pin=pin)
    b[0]["prediction"] = a[0]["prediction"]
    b[0]["loss"] += 1
    with pytest.raises(ValueError, match="losses"):
        analyze(plan, records, pin=pin)
    if axis == "unit":
        for row in b:
            row["target"] = "f" * 64
        assert analyze(plan, records, pin=pin)["summary"]["n"] == 2


def test_multiple_seeds_group_before_counting_reversals():
    plan, src = example()
    plan["seeds"] = [1, 2, 3]
    pin = lock(plan)["policy_pin"]
    records = dict(
        src, policy_pin=pin, rows=[dict(row, seed=s) for row in src["rows"] for s in plan["seeds"]]
    )
    for row in records["rows"]:
        for k in ("model", "prediction"):
            row[k] = digest([row[k], row["seed"]])
    rng = Random(501)
    for _ in range(75):
        values = {}
        for row in records["rows"]:
            number = rng.randrange(30)
            values[row["unit"], row["seed"], row["train"], row["evaluate"]] = row["loss"] = number
        rng.shuffle(records["rows"])
        got = analyze(plan, records, pin=pin)
        diffs = []
        reversals = 0
        for unit in plan["units"]:

            def v(t, e):
                return mean(Fraction(values[unit, s, t, e]) for s in plan["seeds"])

            nn, ns, sn, ss = (v(t, e) for t in ("native", "replay") for e in ("native", "replay"))
            diffs.append(ss - sn)
            reversals += int((sn - nn) * (ss - ns) < 0)
        assert got["summary"]["reporting"] == float(mean(diffs))
        assert got["summary"]["unit_reversals"] == reversals
    row = records["rows"][0]
    for iz in records["rows"]:
        if iz["unit"] == row["unit"] and iz["seed"] == row["seed"]:
            iz["target"] = "e" * 64
    with pytest.raises(ValueError, match="across seeds"):
        analyze(plan, records, pin=pin)


@pytest.mark.parametrize(("lang", "label"), [("en", "replay understate"), ("zh", "模拟输入")])
def test_commands(tmp_path, capsys, lang, label):
    root = tmp_path / "output"
    assert main(["replay-lock", str(PLAN)]) == 0
    assert json.loads(capsys.readouterr().out)["policy_pin"] == PIN
    args = ["--lang", lang, "replay-audit", str(PLAN), str(DATA), "--pin", PIN, "--out", str(root)]
    assert main(args) == 0
    assert (
        json.loads(capsys.readouterr().out)["pin"] == json.loads((root / "replay.json").read_bytes())["pin"]
    )
    assert label in (root / "replay.html").read_text("utf8")
    assert main(args) == 2
    assert (
        main(["replay-audit", str(PLAN), str(tmp_path / "absent"), "--pin", "wrong", "--out", str(root)])
        == 2
    )
    assert "policy pin" in capsys.readouterr().err


def test_duplicate_input_keys(tmp_path):
    plan = tmp_path / "bad.json"
    plan.write_text('{"metric":"MAE","metric":"RMSE","units":["u"],"seeds":[0]}', encoding="utf8")
    assert main(["replay-lock", str(plan)]) == 2
