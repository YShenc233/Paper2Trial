"""Permanent, synthetic regressions for freezing and scoring finite quotas."""

from copy import deepcopy
from fractions import Fraction
from itertools import combinations, product
import json
from pathlib import Path
import random

import pytest

from paper2trial.cli import main
from paper2trial.populations import read
from paper2trial.quota_replay import evaluate, export, freeze, save_plan

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def example():
    return read(EXAMPLES / "quota-design.json"), read(EXAMPLES / "quota-outcomes.json")


def test_two_step_preserves_missing_cost_and_ties():
    design, panel = example()
    original = deepcopy(design), deepcopy(panel)
    plan = freeze(design)
    assert [r["probability"] for r in plan["rates"]] == ["2/3", "0", "1/3", "1/2", "1/2"]
    assert panel["plan_pin"] == plan["pin"]
    result = evaluate(plan, panel, count=True)
    metrics = result["summary"]
    assert metrics["units"] == 5 and metrics["observed"] == 4 and metrics["slots"] == 2
    assert metrics["missing_priority"] == 1 and metrics["observed_slots"] == pytest.approx(5 / 3)
    assert metrics["expected"] == pytest.approx(125 / 24)
    assert metrics["uniform"] == pytest.approx(109 / 24)
    assert metrics["gain"] == pytest.approx(-2 / 3)
    assert (metrics["best_score"], metrics["worst_score"]) == (3.25, 5.5)
    assert metrics["leave_one_high"] < 0
    assert result["enumeration"] == dict(draws=6, better=2, tied=0, worse=4)
    assert result["rows"][2]["expected"] is None
    assert (design, panel) == original


def test_freeze_excludes_future_and_is_insensitive_to_order():
    design, panel = example()
    plan = freeze(design)
    design["units"].reverse()
    design["strata"].reverse()
    assert freeze(design) == plan
    for r in panel["rows"]:
        r["extended"], r["base"] = r["base"], r["extended"]
    assert evaluate(plan, panel)["summary"]["gain"] == pytest.approx(2 / 3)
    assert freeze(design) == plan
    design["units"][0]["extended"] = 999
    with pytest.raises(ValueError):
        freeze(design)


@pytest.mark.parametrize(
    "change",
    [
        "duplicate",
        "unknown",
        "support",
        "partial",
        "test",
        "omitted",
        "pin",
        "nan",
        "bool",
        "extra",
        "empty",
        "schema",
        "empty_support",
        "one_missing",
        "zero_instead_of_null",
    ],
)
def test_damaged_scoreboards_are_rejected(change):
    design, p = example()
    row = p["rows"][0]
    if change == "duplicate":
        p["rows"].append(row)
    if change == "unknown":
        row["id"] = "other"
    if change == "support":
        row["extended_support"] = "b" * 64
    if change == "partial":
        row["extended"] = None
    if change == "test":
        p["split"] = "test"
    if change == "omitted":
        p["rows"].pop(2)
    if change == "pin":
        p["plan_pin"] = "0" * 64
    if change == "nan":
        row["base"] = float("nan")
    if change == "bool":
        row["base"] = False
    if change == "extra":
        row["prediction"] = 10
    if change == "empty":
        for r in p["rows"]:
            for k in ("base", "extended", "base_support", "extended_support"):
                r[k] = None
    if change == "schema":
        p["schema"] = True
    if change == "empty_support":
        row["base_support"] = row["extended_support"] = ""
    if change == "one_missing":
        p["rows"][2]["base_support"] = "a" * 64
    if change == "zero_instead_of_null":
        p["rows"][2]["base"] = 0
    with pytest.raises(ValueError):
        evaluate(freeze(design), p)


@pytest.mark.parametrize(
    "change",
    [
        "unit",
        "negative",
        "float",
        "bool",
        "overflow",
        "stratum",
        "blank",
        "missing",
        "future",
        "invalid",
        "control",
        "repeated_tag",
        "zero_seed",
        "too_many",
    ],
)
def test_eligibility_must_be_explicit(change):
    d, _ = example()
    if change == "unit":
        d["units"].append(d["units"][0])
    if change == "negative":
        d["strata"][0]["slots"] = -1
    if change == "float":
        d["strata"][0]["slots"] = 1.0
    if change == "bool":
        d["units"][0]["priority"] = True
    if change == "overflow":
        d["units"][0]["priority"] = float("inf")
    if change == "stratum":
        d["units"][0]["stratum"] = "Unknown"
    if change == "blank":
        d["units"][0]["id"] = " "
    if change == "missing":
        d["strata"].append(dict(id="Other", slots=0))
    if change == "future":
        d["outcomes"] = []
    if change == "invalid":
        d["direction"] = "best"
    if change == "control":
        d["units"][0]["id"] = "a\nb"
    if change == "repeated_tag":
        d["strata"].append(d["strata"][0])
    if change == "zero_seed":
        d["seed"] = False
    if change == "too_many":
        d["strata"][1]["slots"] = 3
    with pytest.raises(ValueError):
        freeze(d)


def test_foreign_probability_and_seed_edits_refused():
    for mutate in ("rates", "design", "pin"):
        d, p = example()
        plan = freeze(d)
        if mutate == "rates":
            plan["rates"][0]["probability"] = "1"
        elif mutate == "design":
            plan["design"]["seed"] = 2
        else:
            plan["pin"] = "x"
        with pytest.raises(ValueError):
            evaluate(plan, p)


@pytest.mark.parametrize("direction", ["min", "max"])
def test_small_complete_enumeration_and_exact_ties(direction):
    rng = random.Random(17)
    d, p = example()
    d["direction"] = direction
    sign = 1 if direction == "max" else -1
    for a, b in product(range(4), range(3)):
        d["strata"][0]["slots"] = a
        d["strata"][1]["slots"] = b
        for _ in range(6):
            for u in d["units"]:
                u["priority"] = rng.choice([None, 2, 2, 7])
            plan = freeze(d)
            p["plan_pin"] = plan["pin"]
            rates = [Fraction(row["probability"]) for row in plan["rates"]]
            assert sum(rates[:3]) == a and sum(rates[3:]) == b
            assert all(0 <= v <= 1 for v in rates)
            result = evaluate(plan, p, count=True)
            draws = []
            for left, right in product(combinations(range(3), a), combinations(range(3, 5), b)):
                values = [
                    r["extended" if i in left + right else "base"]
                    for i, r in enumerate(p["rows"])
                    if r["base"] is not None
                ]
                draws.append(Fraction(sum(values), len(values)))
            candidate = (
                sum(
                    w * r["extended"] + (1 - w) * r["base"]
                    for w, r in zip(rates, p["rows"])
                    if r["base"] is not None
                )
                / 4
            )
            info = result["summary"]
            assert info["expected"] == float(candidate)
            assert info["uniform"] == float(sum(draws) / len(draws))
            assert info["best_score"] == float(max(draws, key=lambda v: sign * v))
            assert info["worst_score"] == float(min(draws, key=lambda v: sign * v))
            assert result["enumeration"] == dict(
                draws=len(draws),
                better=sum(sign * (candidate - v) > 0 for v in draws),
                tied=draws.count(candidate),
                worse=sum(sign * (candidate - v) < 0 for v in draws),
            )


def test_observed_slots_move_while_total_stays_fixed():
    d, p = example()
    d["units"][2]["priority"] = 100
    plan = freeze(d)
    p["plan_pin"] = plan["pin"]
    result = evaluate(plan, p)
    s = result["summary"]
    assert (
        s["observed_slots"] == 1 and s["slots"] == 2 and s["uniform_observed_slots"] == pytest.approx(5 / 3)
    )
    assert result["enumeration"] is None
    for row in p["rows"][1:]:
        for k in ("base", "extended", "base_support", "extended_support"):
            row[k] = None
    s = evaluate(plan, p, count=True)
    assert s["summary"]["leave_one_high"] is None
    assert s["strata"][1]["gain"] is None
    assert s["summary"]["observed"] == 1


def test_large_group_has_analytic_bounds_but_no_enumeration():
    d, p = example()
    d["strata"] = [dict(id="X", slots=12)]
    d["units"] = [dict(id=str(i), priority=i, stratum="X") for i in range(24)]
    plan = freeze(d)
    p["plan_pin"] = plan["pin"]
    p["rows"] = [dict(p["rows"][0], id=str(i)) for i in range(24)]
    with pytest.raises(ValueError, match="count"):
        evaluate(plan, p, count=True)
    assert evaluate(plan, p)["summary"]["gain"] == 0


def test_cli_report_uses_separate_steps_and_refuses_overwrite(tmp_path):
    early = tmp_path / "early"
    late = tmp_path / "late"
    assert main(["quota-plan", str(EXAMPLES / "quota-design.json"), "--out", str(early)]) == 0
    spec = early / "plan.json"
    panel = EXAMPLES / "quota-outcomes.json"
    assert main(["--lang", "zh", "quota-score", str(spec), str(panel), "--count", "--out", str(late)]) == 0
    original = (late / "replay.json").read_bytes()
    assert json.loads(original)["enumeration"]["draws"] == 6
    assert "同预算抽签" in (late / "replay.html").read_text(encoding="utf8")
    with pytest.raises(ValueError):
        save_plan(read(spec), early)
    with pytest.raises(ValueError):
        export(json.loads(original), late)
    bad = json.loads(original)
    bad["rows"] = []
    with pytest.raises(ValueError):
        export(bad, tmp_path / "invalid")
    assert (late / "replay.json").read_bytes() == original


def test_html_escapes_untrusted_names(tmp_path):
    design, panel = example()
    design["units"][0]["id"] = panel["rows"][0]["id"] = "<script>alert(1)</script>"
    plan = freeze(design)
    panel["plan_pin"] = plan["pin"]
    export(evaluate(plan, panel), tmp_path)
    page = (tmp_path / "replay.html").read_text(encoding="utf8")
    assert "<script>alert" not in page and "&lt;script&gt;" in page
