import json

import pytest

from paper2trial.cli import main
from paper2trial.trials import Plan, digest, review


def protocol(direction="min", component_checks=None):
    return Plan(
        question="Does the registered component help?",
        hypothesis="The complete candidate beats its named ablation",
        falsifier="The ablation ties or beats the complete candidate",
        control="reference",
        methods=["reference", "candidate", "without_gate"],
        cases=["site-a", "site-b"],
        seeds=[7],
        primary="score",
        directions={"score": direction},
        budget={"steps": 20},
        min_wins=2,
        min_gain_pct=1,
        component_checks=component_checks or {},
    )


def evidence(plan, values=None):
    values = values or {"reference": 10.0, "candidate": 8.0, "without_gate": 9.0}
    for job in plan.jobs():
        yield {
            **job,
            "train_id": "train-fixed",
            "valid_id": job["case"],
            "input": "signal",
            "target": "label",
            "test_read": False,
            "seconds": 1.0,
            "status": "ok",
            "metrics": {"score": values[job["method"]]},
        }


def result_for(report, method):
    return next(item for item in report["methods"] if item["method"] == method)


def check_for(report, candidate="candidate", component="without_gate"):
    method = result_for(report, candidate)
    return next(
        item
        for item in method["component_checks"]
        if item["candidate"] == candidate and item["component"] == component
    )


def test_positive_component_check_allows_replicate_and_is_reported():
    plan = protocol(component_checks={"candidate": ["without_gate"]})
    report = review(plan, evidence(plan))

    assert result_for(report, "candidate")["decision"] == "replicate"
    check = check_for(report)
    assert check["status"] == "passed"
    assert check["completed"] == check["expected"] == 2
    assert check["aggregate_improvement"] == pytest.approx(1.0)


def test_max_metric_uses_the_declared_direction():
    plan = protocol("max", {"candidate": ["without_gate"]})
    rows = evidence(plan, {"reference": 0.7, "candidate": 0.9, "without_gate": 0.8})

    report = review(plan, rows)
    assert result_for(report, "candidate")["decision"] == "replicate"
    assert check_for(report)["aggregate_improvement"] == pytest.approx(0.1)


def test_mixed_pair_improvements_report_losses_but_use_registered_mean():
    plan = protocol(component_checks={"candidate": ["without_gate"]})
    rows = list(evidence(plan, {"reference": 12.0, "candidate": 6.0, "without_gate": 9.0}))
    candidate_b = next(
        row for row in rows if row["method"] == "candidate" and row["case"] == "site-b"
    )
    candidate_b["metrics"]["score"] = 10.0

    report = review(plan, rows)
    check = check_for(report)
    assert result_for(report, "candidate")["decision"] == "replicate"
    assert check["status"] == "passed"
    assert check["aggregate_improvement"] == pytest.approx(1.0)
    assert check["worst_improvement"] == pytest.approx(-1.0)
    assert check["strict_wins"] == 1 and check["losses"] == 1


@pytest.mark.parametrize(
    ("candidate", "component"),
    [
        (8.0, 8.0),
        (9.0, 8.0),
    ],
)
def test_tie_or_harmful_component_cannot_advance(candidate, component):
    plan = protocol(component_checks={"candidate": ["without_gate"]})
    rows = evidence(plan, {"reference": 10.0, "candidate": candidate, "without_gate": component})

    report = review(plan, rows)
    assert result_for(report, "candidate")["decision"] == "hold"
    assert check_for(report)["status"] == "no_positive_contribution"
    assert check_for(report)["aggregate_improvement"] <= 0


@pytest.mark.parametrize("mode", ["absent", "failed", "unavailable"])
def test_missing_component_measurement_is_incomplete(mode):
    plan = protocol(component_checks={"candidate": ["without_gate"]})
    rows = list(evidence(plan))
    component = next(row for row in rows if row["method"] == "without_gate")
    if mode == "absent":
        rows.remove(component)
    elif mode == "failed":
        component.update(status="failed", reason="interrupted")
        for key in ("metrics", "seconds", "train_id", "valid_id", "input", "target"):
            component.pop(key, None)
    else:
        component["metrics"]["score"] = None
        component["unavailable"] = {"score": "not measured"}

    report = review(plan, rows)
    assert result_for(report, "candidate")["decision"] == "incomplete"
    check = check_for(report)
    assert check["status"] == "incomplete" and check["completed"] < check["expected"]


def test_component_comparison_requires_identical_pairing_evidence():
    plan = protocol(component_checks={"candidate": ["without_gate"]})
    rows = list(evidence(plan))
    component = next(row for row in rows if row["method"] == "without_gate")
    component["train_id"] = "different-training-data"

    with pytest.raises(ValueError, match="[Uu]npaired|pair"):
        review(plan, rows)


@pytest.mark.parametrize(
    "checks",
    [
        {"candidate": []},
        {"candidate": ["without_gate", "without_gate"]},
        {"candidate": ["candidate"]},
        {"reference": ["without_gate"]},
        {"candidate": ["reference"]},
        {"unknown": ["without_gate"]},
        {"candidate": ["unknown"]},
        {"candidate": ["without_gate"], "without_gate": ["reference"]},
    ],
)
def test_invalid_or_conflicting_component_roles_are_rejected(checks):
    with pytest.raises(ValueError):
        protocol(component_checks=checks)


def test_empty_default_preserves_the_legacy_definition_and_pin():
    plan = protocol()

    assert "component_checks" not in plan.definition()
    assert plan.pin == "e5647dacaa064d3c2d9e46e042f07c29da90c5928f6b30c6af4bef3685421f74"


def test_cli_reads_and_enforces_registered_component_checks(tmp_path):
    plan = protocol(component_checks={"candidate": ["without_gate"]})
    plan_path = tmp_path / "plan.json"
    rows_path = tmp_path / "records.jsonl"
    out = tmp_path / "review"
    plan_path.write_text(json.dumps(plan.definition()), encoding="utf8")
    rows_path.write_text(
        "".join(json.dumps(row) + "\n" for row in evidence(plan)),
        encoding="utf8",
    )

    assert main(["review", str(plan_path), str(rows_path), "--out", str(out)]) == 0
    report = json.loads((out / "review.json").read_text(encoding="utf8"))
    assert result_for(report, "candidate")["decision"] == "replicate"
    assert check_for(report)["status"] == "passed"


def test_bridge_roles_are_checked_on_bind_and_on_re_pinned_receipt(tmp_path):
    from paper2trial.bridge import bind, verify
    from paper2trial.reviewer import evidence_digest

    (tmp_path / "trainer.py").write_text("# inert fixture\n", encoding="utf8")
    task = {"unavailable": ["test labels"]}
    source_evidence = [{"work": "A", "repositories": []}]
    input_digest = evidence_digest(task, source_evidence)
    package = {
        "input_digest": input_digest,
        "task": task,
        "evidence": source_evidence,
        "schema": 2,
    }
    card = {
        "work": "A",
        "adapter": "local",
        "decision": "reimplement",
        "transfer_mechanism": "gate",
        "counterexample": "constant input",
        "cheap_control": "constant",
        "matched_ablation": "without gate",
        "falsifier": "no improvement",
        "required_observations": ["signal"],
        "nearest_prior_art": ["A"],
        "source_line_references": ["A section 1"],
    }
    decisions = {"input_digest": input_digest, "cards": [card]}
    plan = protocol(component_checks={"candidate": ["without_gate"]})
    registry = {
        "reference": {"role": "control", "rationale": "baseline", "files": ["trainer.py"]},
        "candidate": {
            "role": "candidate",
            "rationale": "complete method",
            "files": ["trainer.py"],
            "works": ["A"],
        },
        "without_gate": {
            "role": "ablation",
            "rationale": "registered removal",
            "files": ["trainer.py"],
        },
    }
    wrong = json.loads(json.dumps(registry))
    wrong["candidate"]["role"] = "ablation"
    wrong["without_gate"]["role"] = "candidate"
    wrong["without_gate"]["works"] = ["A"]
    with pytest.raises(ValueError):
        bind(plan, package, decisions, wrong, tmp_path)

    receipt = bind(plan, package, decisions, registry, tmp_path)
    receipt["definition"]["entries"]["candidate"]["role"] = "ablation"
    receipt["definition"]["entries"]["without_gate"]["role"] = "candidate"
    receipt["pin"] = digest(receipt["definition"])
    with pytest.raises(ValueError):
        verify(receipt, tmp_path)
