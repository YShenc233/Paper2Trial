from dataclasses import replace
import json

import pytest

from paper2trial.cli import main, years
from paper2trial.reviewer import reflect, check_decisions
from paper2trial.trials import Plan, digest, review


def protocol():
    return Plan(
        question="Sparse power",
        hypothesis="Edges reduce error",
        falsifier="No recall",
        control="reference",
        methods=["reference", "method"],
        cases=["home1", "home2"],
        seeds=[1],
        primary="mae",
        directions={"mae": "min", "recall": "max", "rmse": "min"},
        budget={"steps": 40},
        min_wins=2,
        min_gain_pct=1,
        tolerances={"recall": 0.02},
        relative_tolerances={"rmse": 2},
        null_metric="null",
        min_null_wins=2,
    )


def evidence(p):
    for job in p.jobs():
        value = 9 if job["method"] == "method" else 10
        yield {
            **job,
            "train_id": "train-A",
            "valid_id": job["case"],
            "input": "signal",
            "target": "power",
            "test_read": False,
            "seconds": 3.5,
            "status": "ok",
            "metrics": {"mae": value, "recall": 0.8, "rmse": 17, "null": 11},
        }


def test_all_control_pairs():
    p = protocol()
    r = review(p, evidence(p))
    assert r["methods"][0]["decision"] == "replicate"
    assert r["methods"][0]["median_gain"] == pytest.approx(10)
    assert r["methods"][0]["worst_gain"] == 10
    assert r["cases"][0]["metrics"]["mae"]["candidate"]["sd"] is None
    assert not reflect(r)["training_started"]


@pytest.mark.parametrize(
    "key,value",
    [
        ("split", "test"),
        ("test_read", True),
        ("test_read", None),
        ("seed", 42),
        ("plan", "altered"),
        ("train_id", "other"),
        ("budget_id", "unequal"),
        ("target", "mean"),
        ("input", "calendar"),
    ],
)
def test_leakage_and_mismatches(key, value):
    p = protocol()
    rows = list(evidence(p))
    rows[1][key] = value
    with pytest.raises(ValueError):
        review(p, rows)


def test_denominator_cannot_shrink():
    p = protocol()
    rows = list(evidence(p))
    with pytest.raises(ValueError):
        review(p, rows + rows[:1])
    r = review(p, rows[:-1])
    assert r["methods"][0]["decision"] == "incomplete"
    assert r["methods"][0]["expected"] == 2 and r["methods"][0]["median_gain"] is None
    rows[-1].update(status="failed", reason="out of memory")
    r = review(p, rows)
    assert r["failures"][0]["reason"] == "out of memory" and not r["missing"]


def test_veto_silent_model():
    p = protocol()
    rows = list(evidence(p))
    for r in rows:
        r["metrics"]["null"] = 9
        if r["method"] == "method":
            r["metrics"]["recall"] = 0
    report = review(p, rows)
    assert report["methods"][0]["wins"] == 2
    assert report["methods"][0]["decision"] == "hold"
    assert "weak against null predictor" in report["methods"][0]["reasons"]
    assert "Calibrate" in reflect(report)["actions"][0]["next"]


def test_missing_value_and_nonfinite():
    p = protocol()
    rows = list(evidence(p))
    rows[1]["metrics"]["mae"] = float("nan")
    with pytest.raises(ValueError):
        review(p, rows)
    rows[1]["metrics"]["mae"] = None
    with pytest.raises(ValueError):
        review(p, rows)
    rows[1]["unavailable"] = {"mae": "sensor failure"}
    assert review(p, rows)["methods"][0]["decision"] == "incomplete"


def test_seed_mean_and_std():
    with pytest.raises(ValueError):
        replace(protocol(), seeds=[1, 2])
    p = replace(protocol(), seeds=[1, 2], stage="confirmation")
    rows = list(evidence(p))
    rows[1]["metrics"]["mae"] = 7
    r = review(p, rows)
    assert r["cases"][0]["metrics"]["mae"]["candidate"]["sd"] == pytest.approx(2**0.5)
    assert r["cases"][0]["metrics"]["mae"]["candidate"]["mean"] == 8


def test_decisions_require_evidence():
    evidence = [{"work": "A", "repositories": []}]
    packet = {"input_digest": digest(evidence), "evidence": evidence, "task": {"unavailable": ["labels"]}}
    card = {
        "work": "A",
        "decision": "reimplement",
        "adapter": "local",
        "transfer_mechanism": "x",
        "counterexample": "y",
        "cheap_control": "z",
        "matched_ablation": "x",
        "falsifier": "a",
        "required_observations": ["signal"],
        "nearest_prior_art": ["title"],
        "source_line_references": ["section"],
    }
    decisions = {"input_digest": digest(evidence), "cards": [card]}
    assert check_decisions(packet, decisions) == [card]
    card["required_observations"] = ["labels"]
    with pytest.raises(ValueError):
        check_decisions(packet, decisions)
    card.update(required_observations=["input"], decision="adapt")
    with pytest.raises(ValueError):
        check_decisions(packet, decisions)
    card["decision"] = "reject"
    assert check_decisions(packet, decisions) == []


def test_demo_and_cli(tmp_path):
    folder = tmp_path / "offline"
    assert main(["--lang", "zh", "demo", "--out", str(folder)]) == 0
    assert main(["demo", "--out", str(folder)]) == 2
    out = tmp_path / "plan"
    assert main(["plan", str(folder / "plan.json"), "--out", str(out)]) == 0
    assert main(["plan", str(folder / "plan.json"), "--out", str(out)]) == 2
    assert (
        main(["review", str(folder / "plan.json"), str(folder / "records.jsonl"), "--out", str(out)]) == 0
    )
    assert json.loads((out / "review.json").read_text(encoding="utf8"))["received"] == 9
    assert years("2024:2025") == (2024, 2025)
