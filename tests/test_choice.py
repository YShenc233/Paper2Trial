"""Exact paired examples and independent enumeration of shuffled choices."""

from itertools import permutations, product
import json
from pathlib import Path
from random import Random
from statistics import mean

import pytest

from paper2trial.choice import analyze, lock
from paper2trial.cli import main

ROOT = Path(__file__).resolve().parents[1] / "examples"
PLAN = ROOT / "choice-policy.json"
DATA = ROOT / "choice-valid.json"
PIN = "e6130b27043340ff7604f8d9636fbb57b125d47e1e89285c13b81ad17bdeaace"


def example():
    return json.loads(PLAN.read_bytes()), json.loads(DATA.read_bytes())


def run(plan, data):
    return analyze(plan, data, pin=lock(plan)["policy_pin"])


def test_same_accuracy_opposite_conclusion():
    plan, data = example()
    assert lock(plan)["policy_pin"] == PIN
    report = run(plan, data)
    a, b = [item["common"] for item in report["panels"]]
    assert a["correct"] == b["correct"] == 3
    assert a["headroom"] == b["headroom"] == 1
    assert (a["regret"], b["regret"]) == (2, 0.25)
    assert (a["gain"], b["gain"]) == (-1, 0.75)
    assert a["gain_over_random"] == 0.25
    assert b["leave_one_out_min"] == pytest.approx(-1 / 3)
    assert (plan, data) == example()


def test_shuffling_and_deletion_against_explicit_assignments():
    rng = Random(13)
    plan, data = example()
    for row, group in zip(plan["units"], "xyxy"):
        row["group"] = group
    for _ in range(80):
        picks = [rng.randrange(2) for _ in range(4)]
        losses = [[rng.randrange(40), rng.randrange(40)] for _ in range(4)]
        for k, j in enumerate(picks):
            plan["units"][k]["pick"] = plan["methods"][j]
            data["rows"][k]["losses"][0] = losses[k]
        obs = run(plan, data)["panels"][0]["available"]
        randomized = []
        for x, y in product(permutations(picks[::2]), permutations(picks[1::2])):
            randomized.append(mean(r[j] for r, j in zip(losses, (x[0], y[0], x[1], y[1]))))
        assert obs["within_group_random"] == pytest.approx(mean(randomized))
        omitted = []
        for i in range(4):
            remain = [j for j in range(4) if j != i]
            base = min(mean(losses[j][k] for j in remain) for k in (0, 1))
            omitted.append(base - mean(losses[j][picks[j]] for j in remain))
        assert obs["leave_one_out_min"] == pytest.approx(min(omitted))
        assert obs["gain"] == pytest.approx(obs["headroom"] - obs["regret"])


def test_explicit_missing_ties_and_empty_denominators():
    plan, data = example()
    for row in data["rows"][1:]:
        row["losses"][0] = None
    data["rows"][0]["losses"][1] = [3, 3]
    a, b = run(plan, data)["panels"]
    assert a["available"]["leave_one_out_min"] is None and a["missing"] == ["B", "C", "D"]
    assert b["available"]["n"] == 4 and b["common"]["n"] == b["common"]["tied"] == 1
    assert b["common"]["correct"] == b["common"]["wrong"] == 0
    data["rows"][0]["losses"][0] = None
    a, b = run(plan, data)["panels"]
    assert a["available"] == a["common"] == b["common"] == {"n": 0}


@pytest.mark.parametrize("value", [True, -1, "3", None, float("nan"), float("inf"), 10**400, [], {}])
def test_malformed_or_one_sided(value):
    plan, data = example()
    data["rows"][0]["losses"][0][1] = value
    with pytest.raises(ValueError):
        run(plan, data)


def test_policy_or_order_changed():
    plan, data = example()
    plan["units"][0]["pick"] = "wide"
    with pytest.raises(ValueError, match="commitment"):
        analyze(plan, data, pin=PIN)
    for field in ("methods", "periods", "rows"):
        plan, data = example()
        if field == "rows":
            data[field].pop()
        else:
            data[field].reverse()
        with pytest.raises(ValueError):
            run(plan, data)
    plan, data = example()
    with pytest.raises(ValueError):
        run(plan, dict(data, split="test"))
    plan["units"][0]["unit"] = "é"
    plan["units"][1]["unit"] = "e\u0301"
    with pytest.raises(ValueError):
        lock(plan)


def test_extremes_are_never_reported_as_ties():
    plan, data = example()
    for row in data["rows"]:
        row["losses"][0] = [0, 0]
    data["rows"][2]["losses"][0] = [0, 5e-324]
    with pytest.raises(ValueError, match="underflow"):
        run(plan, data)
    data["rows"][2]["losses"][0] = [0, 1e-300]
    assert run(plan, data)["panels"][0]["common"]["gain"] < 0


@pytest.mark.parametrize(("lang", "title"), [("en", "wrong choice"), ("zh", "错选代价")])
def test_cli_requires_pin_before_opening_outcomes_and_never_overwrites(tmp_path, capsys, lang, title):
    assert main(["choice-lock", str(PLAN)]) == 0
    assert json.loads(capsys.readouterr().out)["policy_pin"] == PIN
    out = tmp_path / "out"
    assert main(["choice", str(PLAN), str(tmp_path / "absent"), "--pin", "wrong", "--out", str(out)]) == 2
    assert "commitment" in capsys.readouterr().err and not out.exists()
    args = ["--lang", lang, "choice", str(PLAN), str(DATA), "--pin", PIN, "--out", str(out)]
    assert main(args) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["pin"] == json.loads((out / "choice.json").read_bytes())["pin"]
    assert title in (out / "choice.html").read_text(encoding="utf-8")
    assert main(args) == 2
