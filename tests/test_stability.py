from dataclasses import asdict, replace
import json

import pytest

from paper2trial.cli import main
from paper2trial.stability import Policy, audit, tau_b, membership
from paper2trial.trials import Plan


def setup():
    p = Plan(
        "Ranking",
        "Stable",
        "Frequent reversals",
        "reference",
        ["reference", "alt", "strong"],
        ["home1", "home2"],
        [1],
        "mae",
        {"mae": "min"},
        {"epochs": 4, "precision": "float"},
        1,
        0,
        null_metric="zero",
    )
    q = replace(p, budget=dict(p.budget, epochs=20))
    policy = Policy(p.methods, p.cases, p.control, p.primary, 2, 0.5, 0.5, 2, ["epochs"])
    return p, q, policy


def rows(p, values=(6, 4, 3)):
    for j in p.jobs():
        yield dict(
            j,
            train_id="same",
            valid_id=j["case"],
            input="raw",
            target="power",
            status="ok",
            test_read=False,
            seconds=1.0,
            metrics=dict(mae=values[p.methods.index(j["method"])], zero=8),
        )


def test_ties_in_kendall_and_cutoffs():
    assert tau_b([1, 1, 3], [1, 2, 3]) == pytest.approx(2 / (6**0.5))
    assert tau_b([1, 2, 3], [3, 2, 1]) == -1
    assert tau_b([1, 1], [1, 2]) is None
    assert membership([6, 6, 7, 4], 2) == [0.5, 0.5, 1.0, 0.0]


def test_decisions_are_complete_only():
    p, q, policy = setup()
    assert audit(policy, p, rows(p), q, rows(q))["decision"] == "screen"
    poor = audit(policy, p, rows(p, (2, 3, 4)), q, rows(q))
    assert poor["decision"] == "diagnostics_only" and poor["median_tau"] == -1
    assert poor["mean_selection_regret"] == 3
    untrained = audit(policy, p, rows(p, (9, 6, 5)), q, rows(q))
    assert untrained["short_reference_wins"] == 0 and untrained["decision"] == "diagnostics_only"
    gap = audit(policy, p, rows(p), q, list(rows(q))[1:])
    assert gap["decision"] == "incomplete" and gap["median_tau"] is None
    assert gap["expected"] == 2 and len(gap["missing"]) == 1


def test_validation_and_protocol_checks():
    p, q, policy = setup()
    for k, v in (("test_read", True), ("valid_id", "new"), ("input", "extra")):
        other = list(rows(q))
        other[1][k] = v
        with pytest.raises(ValueError):
            audit(policy, p, rows(p), q, other)
    other = list(rows(q))
    other[-1]["metrics"]["zero"] = 9
    with pytest.raises(ValueError, match="Null"):
        audit(policy, p, rows(p), q, other)
    for other in [
        replace(q, seeds=[2]),
        replace(q, cases=["home1"]),
        replace(q, directions={"mae": "max"}),
        replace(q, budget=dict(q.budget, precision="mixed")),
        p,
    ]:
        with pytest.raises(ValueError):
            audit(policy, p, rows(p), other, rows(other))


def test_command(tmp_path):
    p, q, policy = setup()
    for folder, plan in [("a", p), ("b", q)]:
        target = tmp_path / folder
        target.mkdir()
        (target / "plan.json").write_text(json.dumps(asdict(plan)))
        (target / "records.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows(plan)))
    contract = tmp_path / "policy.json"
    contract.write_text(json.dumps(asdict(policy)))
    out = tmp_path / "out"
    args = [
        "--lang",
        "zh",
        "stability",
        str(contract),
        str(tmp_path / "a"),
        str(tmp_path / "b"),
        "--out",
        str(out),
    ]
    assert main(args) == 0
    assert "重合度" in (out / "stability.md").read_text(encoding="utf8")
    assert main(args) == 2
