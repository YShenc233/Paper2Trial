from dataclasses import replace
import json

import pytest

from paper2trial.cli import main, years
from paper2trial.reviewer import reflect, check_decisions, evidence_digest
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
    task = {"unavailable": ["labels"]}
    fingerprint = evidence_digest(task, evidence)
    packet = {"input_digest": fingerprint, "evidence": evidence, "task": task, "schema": 2}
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
    decisions = {"input_digest": fingerprint, "cards": [card]}
    assert check_decisions(packet, decisions) == [card]
    with pytest.raises(ValueError, match="task"):
        check_decisions({**packet, "task": {"unavailable": []}}, decisions)
    with pytest.raises(ValueError, match="missing"):
        check_decisions(packet, {**decisions, "cards": []})
    legacy = {"input_digest": digest(evidence), "task": task, "evidence": evidence}
    old_review = {"input_digest": digest(evidence), "cards": [card]}
    with pytest.raises(ValueError, match="legacy"):
        check_decisions(legacy, old_review)
    assert check_decisions(legacy, dict(old_review, cards=[dict(card, decision="defer")])) == []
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


def test_missing_null_measurement_is_incomplete():
    plan = protocol()
    rows = list(evidence(plan))
    for item in rows[:2]:
        item["metrics"]["null"] = None
        item["unavailable"] = {"null": "missing measurement"}
    result = review(plan, rows)["methods"][0]
    assert result["decision"] == "incomplete" and "incomplete null predictor" in result["reasons"]


def test_license_and_revision_review():
    import time

    revision = "a" * 40
    repo = dict(repo="Team/Repo", revision=revision, state="available", checked=int(time.time()))
    task = {"unavailable": ["future sensor"]}
    evidence = [dict(work="1", repositories=[repo])]
    package = dict(task=task, evidence=evidence, schema=2, input_digest=evidence_digest(task, evidence))
    card = dict(
        work="1",
        decision="adapt",
        adapter="x",
        transfer_mechanism="gates",
        counterexample="always off",
        cheap_control="zero",
        matched_ablation="no gate",
        falsifier="worse error",
        required_observations=["signal"],
        training_only=["label"],
        nearest_prior_art=["article"],
        source_line_references=["model.py#L5"],
        license_review="approved",
        license_evidence="LICENSE at " + revision,
        attribution="Team/Repo",
        repo="team/repo",
        revision=revision,
    )
    decisions = dict(input_digest=package["input_digest"], cards=[card])
    assert check_decisions(package, decisions) == [card]
    for change in [
        dict(license_evidence=" "),
        dict(revision="b" * 40),
        dict(source_line_references=[" "]),
        dict(required_observations="signal"),
        dict(license_review="pending"),
    ]:
        with pytest.raises(ValueError):
            check_decisions(package, dict(decisions, cards=[dict(card, **change)]))


def test_existing_decisions_are_untouched(tmp_path):
    from paper2trial.reviewer import packet

    path = tmp_path / "decisions.json"
    path.write_text("saved", encoding="utf8")
    with pytest.raises(ValueError, match="fresh"):
        packet(None, None, {"items": []}, tmp_path)
    assert path.read_text(encoding="utf8") == "saved" and not (tmp_path / "evidence.json").exists()


def test_earlier_plan_pins_still_valid():
    assert protocol().pin == "1e3f478fd3511e3b2fc78005c563b8aa7b18f6ef7e1faa0bb030c880f72e2cb8"


def test_joint_support_rejects_disjoint_groups(tmp_path):
    from paper2trial.views import export_review

    p = replace(protocol(), safeguards=[dict(name="events", min_cases=1, bounds=dict(recall=0.8, rmse=17))])
    assert p.pin != protocol().pin
    rows = list(evidence(p))
    assert review(p, rows)["methods"][0]["decision"] == "replicate"
    for r in rows:
        if r["method"] == "method":
            if r["case"] == "home1":
                r["metrics"]["recall"] = 0.79
            else:
                r["metrics"]["rmse"] = 17.1
    report = review(p, rows)
    m = report["methods"][0]
    assert m["reasons"] == ["failed safeguard events"]
    assert m["decision"] == "hold" and m["safeguards"][0]["passed"] == []
    assert set(m["safeguards"][0]["problems"]) == set(p.cases)
    export_review(report, tmp_path, lang="zh")
    assert "events 0/2" in (tmp_path / "review.html").read_text("utf8")


def test_joint_seed_average_incomplete_even_when_enough_pass():
    p = replace(
        protocol(),
        seeds=[1, 42],
        stage="confirmation",
        relative_tolerances={},
        safeguards=[dict(name="risk", min_cases=1, gain_pct=dict(rmse=-1))],
    )
    rows = list(evidence(p))
    for r in rows:
        if r["method"] == "method" and r["seed"] == 42:
            r["metrics"]["rmse"] = 17.3
    assert review(p, rows)["methods"][0]["safeguards"][0]["passed"] == p.cases
    rows[0]["metrics"]["rmse"] = 0
    other = next(r for r in rows if r["method"] == p.control and r["case"] == "home1" and r["seed"] == 42)
    other["metrics"]["rmse"] = 0
    m = review(p, rows)["methods"][0]
    assert m["decision"] == "incomplete"
    assert m["safeguards"][0]["incomplete"] == ["home1"]
    assert m["safeguards"][0]["passed"] == ["home2"]
    other["metrics"]["rmse"] = None
    other["unavailable"] = {"rmse": "empty stratum"}
    assert review(p, rows)["methods"][0]["decision"] == "incomplete"


@pytest.mark.parametrize(
    "invalid",
    [
        {"safeguards": [{}]},
        {"safeguards": [dict(name="R", min_cases=1)]},
        {"safeguards": [dict(name="R", min_cases=True, bounds=dict(recall=1))]},
        {"safeguards": [dict(name="R", min_cases=3, bounds=dict(recall=1))]},
        {"safeguards": [dict(name="R", min_cases=1, bounds=dict(unknown=1))]},
        {"safeguards": [dict(name="R", min_cases=1, bounds=dict(recall=float("nan")))]},
        {"safeguards": [dict(name="R", min_cases=1, bounds=dict(recall=1))] * 2},
        {"safeguards": [dict(name="R", min_cases=1, bounds=dict(recall=1), gain_pcnt={"mae": 1})]},
        {"diagnostic_only": ["reference"]},
        {"diagnostic_only": ["method", "method"]},
    ],
)
def test_invalid_guard(invalid):
    with pytest.raises(ValueError):
        replace(protocol(), **invalid)


def test_diagnostic_cannot_advance():
    p = replace(protocol(), diagnostic_only=["method"])
    item = review(p, evidence(p))["methods"][0]
    assert item["wins"] == 2 and item["decision"] == "hold" and item["reasons"] == ["diagnostic only"]
