from dataclasses import asdict, replace
import json

import pytest

from paper2trial.cli import main
from paper2trial.contrast import Contrast, compare
from paper2trial.trials import Plan


def trial(**changes):
    p = Plan(
        "Useful transfer?",
        "Gain persists",
        "Fails a stratum",
        "base",
        ["base", "swap", "candidate"],
        ["X", "Y", "Z"],
        [1],
        "proxy",
        {"mae": "min", "proxy": "max", "safety": "max"},
        {"epochs": 4, "valid_percent": [0, 20], "pin": "a"},
        2,
        1,
        tolerances={"safety": 0.01},
    )
    p = replace(p, **changes)
    q = replace(p, budget=dict(p.budget, valid_percent=[20, 40], pin="b"))
    return prepare(p, q)


def prepare(*plans):
    def rows(p):
        for j in p.jobs():
            candidate = j["method"] == "candidate"
            yield dict(
                j,
                seconds=1.2,
                test_read=False,
                status="ok",
                train_id="same",
                valid_id=p.pin + j["case"],
                input="raw",
                target="intensity",
                metrics=dict(mae=5 if candidate else 7, proxy=0.9 if candidate else 0.8, safety=0.95),
            )

    policy = Contrast("candidate", "mae", [p.pin for p in plans], 2, 1, 2, ["swap"], "proxy")
    return policy, [(p, list(rows(p))) for p in plans]


def test_joint_wins_require_identical_tasks():
    policy, pairs = trial()
    assert compare(policy, pairs)["decision"] == "check_fresh_data"
    pairs[0][1][2]["metrics"]["mae"] = 8
    pairs[1][1][-1]["metrics"]["mae"] = 8
    r = compare(policy, pairs)
    assert r["joint_wins"] == ["Y"] and r["decision"] == "hold"
    assert all(len(p["contrasts"][0]["endpoint"]["wins"]) == 2 for p in r["periods"])


def test_surrogate_and_control_are_separate():
    policy, pairs = trial()
    for row in pairs[0][1]:
        if row["method"] == "swap":
            row["metrics"]["mae"] = 4
    r = compare(policy, pairs)
    assert r["decision"] == "hold"
    assert [x["median_improvement"] for x in r["periods"][0]["contrasts"]] == ["both", "proxy"]
    assert r["periods"][0]["primary_review"]["decision"] == "replicate"


def test_missing_jobs_zeros_and_diagnostics_cannot_advance():
    policy, pairs = trial(diagnostic_only=["candidate"])
    assert compare(policy, pairs)["decision"] == "hold"
    policy, pairs = trial()
    pairs[1][1][1]["metrics"]["mae"] = 0.0
    assert compare(policy, pairs)["decision"] == "incomplete"
    pairs[1][1].pop(1)
    assert compare(policy, pairs)["decision"] == "incomplete"
    policy, pairs = trial()
    pairs[0][1][2].update(status="failed", reason="bad fit")
    assert compare(policy, pairs)["decision"] == "incomplete"


@pytest.mark.parametrize(
    "change",
    [
        {"epochs": 42},
        {"valid_percent": [15, 40]},
        {"valid_percent": [40, 40]},
        {"valid_percent": [True, 40]},
        {"valid_percent": [20, 101]},
    ],
)
def test_interval_and_budget(change):
    _, [(p, _), (q, _)] = trial()
    with pytest.raises(ValueError):
        compare(*prepare(p, replace(q, budget=dict(q.budget, **change))))


def test_reused_and_unpaired_data():
    policy, pairs = trial()
    with pytest.raises(ValueError, match="plans"):
        compare(policy, pairs[::-1])
    for a, b in zip(pairs[0][1], pairs[1][1]):
        b["valid_id"] = a["valid_id"]
    with pytest.raises(ValueError, match="Reused"):
        compare(policy, pairs)
    policy, pairs = trial()
    for b in pairs[1][1]:
        b["train_id"] = "new"
    with pytest.raises(ValueError, match="TRAIN"):
        compare(policy, pairs)
    policy, pairs = trial()
    pairs[0][1][2]["test_read"] = True
    with pytest.raises(ValueError, match="exposure"):
        compare(policy, pairs)


@pytest.mark.parametrize(
    "change",
    [
        {"rivals": ["base"]},
        {"rivals": ["missing"]},
        {"proxy": "mae"},
        {"min_gain_pct": -2},
        {"min_wins": True},
        {"min_repeat_wins": 4},
        {"endpoint": "other"},
    ],
)
def test_policy_typo(change):
    policy, pairs = trial()
    with pytest.raises(ValueError):
        compare(replace(policy, **change), pairs)


def test_seed_means_and_hold():
    policy, pairs = trial(stage="confirmation", seeds=[1, 2, 3])
    assert compare(policy, pairs)["expected"] == 3
    for p, r in pairs:
        for row in r:
            if row["method"] == "candidate" and row["seed"] == 3:
                row["metrics"]["mae"] = 20
    assert compare(policy, pairs)["decision"] == "hold"
    policy, pairs = trial()
    one = replace(policy, plans=policy.plans[:1], proxy="")
    assert compare(one, pairs[:1])["decision"] == "hold"


def test_cli(tmp_path):
    policy, pairs = trial()
    f = tmp_path / "p.json"
    f.write_text(json.dumps(asdict(policy)))
    folders = []
    for i, (p, rows) in enumerate(pairs):
        root = tmp_path / str(i)
        root.mkdir()
        folders.append(str(root))
        (root / "plan.json").write_text(json.dumps(p.definition()))
        (root / "records.jsonl").write_text("\n".join(map(json.dumps, rows)))
    out = tmp_path / "out"
    assert main(["--lang", "zh", "contrast", str(f), *folders, "--out", str(out)]) == 0
    assert "值得在新数据复核" in (out / "contrast.md").read_text(encoding="utf8")
    assert json.loads((out / "contrast.json").read_text(encoding="utf8"))["joint_wins"] == ["X", "Y", "Z"]
