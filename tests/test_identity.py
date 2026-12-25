"""Permanent checks for recorded trace identity across methods, cases and seeds."""

from copy import deepcopy
from dataclasses import replace
import json

import pytest

from paper2trial import identity
from paper2trial.bridge import bind, register, run_bound
from paper2trial.cli import main
from paper2trial.trials import digest
from test_bridge import setup as fixture_data, observe


def experiment(tmp, limit=12):
    plan, package, decisions, registry, project = fixture_data(tmp)
    plan = replace(plan, methods=["base", "gate", "<alt>"], seeds=[1, 42], stage="confirmation")
    registry["<alt>"] = dict(role="negative", rationale="reverse", files=["trainer.py"])
    folder = tmp / "bound"
    register(bind(plan, package, decisions, registry, project), folder)

    def measure(job, budget):
        row = observe(job, budget)
        base = job["method"] == "base"
        one = job["case"] == "a" or job["seed"] == 1
        row["selection"] = digest(job["method"] == "<alt>")
        row["signal"] = digest((job["case"], job["seed"], base and not one))
        row["metrics"]["mae"] = 1
        return row

    run_bound(folder, project, measure, max_jobs=limit)
    return folder


def test_equivalence_classes_and_direction(tmp_path):
    folder = experiment(tmp_path)
    old = {p: p.read_bytes() for p in folder.glob("*") if p.is_file()}
    x = identity.compare(folder, tmp_path, trace="signal", upstream="selection", kind="predictions")
    assert x["summary"] == dict(
        arms=3,
        cases=2,
        seeds=2,
        cells=4,
        records=12,
        distinct_per_cell_sum=5,
        patterns=2,
        mismatched_score_pairs=0,
        inspect_metrics=False,
    )
    assert x["classes"] == [["base"], ["gate", "<alt>"]]
    assert x["upstream_classes"] == [["base", "gate"], ["<alt>"]]
    a = x["contrasts"][0]
    assert a["matching"] == 4 and a["flow"]["up_diff_out_same"] == 4
    b = next(r for r in x["contrasts"] if r["left"] == "base" and r["right"] == "gate")
    assert b["all_seeds"] == b["mixed_seeds"] == b["flow"]["up_same_out_diff"] == b["tied_score_only"] == 1
    assert b["matching"] == 3 and b["different"] == 1
    assert identity.verify(x, folder, tmp_path, pin=x["pin"])
    assert all(file.read_bytes() == v for file, v in old.items())
    fake = deepcopy(x)
    fake["summary"]["cases"] = 3
    with pytest.raises(ValueError):
        identity.verify(fake, folder, tmp_path, pin=x["pin"])
    with pytest.raises(ValueError):
        identity.export(fake, tmp_path / "tampered")
    with pytest.raises(ValueError):
        identity.verify(x, folder, tmp_path, pin=digest(None))
    (tmp_path / "trainer.py").write_text("changed")
    with pytest.raises(ValueError):
        identity.compare(folder, tmp_path, trace="signal")


def edit(folder, key, value):
    path = folder / "records.jsonl"
    records = list(map(json.loads, path.read_text().splitlines()))
    records[0][key] = value
    path.write_text("".join(json.dumps(r) + "\n" for r in records))


def test_prediction_conflict_and_missing(tmp_path):
    folder = experiment(tmp_path)
    edit(folder, "metrics", dict(mae=2))
    x = identity.compare(folder, tmp_path, trace="signal", kind="predictions")
    assert x["summary"]["inspect_metrics"] and x["summary"]["mismatched_score_pairs"] == 2
    assert not identity.compare(folder, tmp_path, trace="signal")["summary"]["inspect_metrics"]
    edit(folder, "metrics", dict(mae=None))
    edit(folder, "unavailable", dict(mae="no valid support"))
    y = identity.compare(folder, tmp_path, trace="signal")
    assert sum(u["unknown_score"] for u in y["contrasts"]) == 2
    assert y["summary"]["mismatched_score_pairs"] == 0


@pytest.mark.parametrize(
    "field",
    ["case", "test_read", "input", "train_id", "plan", "binding", "signal2", "a-b", "metrics", None, 5],
)
def test_unsuitable_field(tmp_path, field):
    with pytest.raises(ValueError):
        identity.compare(experiment(tmp_path), tmp_path, trace=field)


def test_unauditable_inputs(tmp_path):
    folder = experiment(tmp_path, limit=9)
    with pytest.raises(ValueError):
        identity.compare(folder, tmp_path, trace="signal")
    with pytest.raises(ValueError):
        identity.compare(folder, tmp_path, trace="signal", upstream="signal")
    with pytest.raises(ValueError):
        identity.compare(folder, tmp_path, trace="signal", kind="code")


@pytest.mark.parametrize(
    "field,value",
    [
        ("test_read", True),
        ("signal", "1" * 63),
        ("signal", None),
        ("binding", "1" * 64),
        ("valid_id", "other"),
        ("status", "stopped"),
    ],
)
def test_bad_record(tmp_path, field, value):
    folder = experiment(tmp_path)
    edit(folder, field, value)
    with pytest.raises(ValueError):
        identity.compare(folder, tmp_path, trace="signal")


def test_cli_bilingual(tmp_path, capsys):
    folder = experiment(tmp_path)
    for lang in ["en", "zh"]:
        dst = tmp_path / lang
        argv = [
            "--lang",
            lang,
            "identity",
            str(folder),
            "--project",
            str(tmp_path),
            "--kind",
            "predictions",
            "--trace",
            "signal",
            "--upstream",
            "selection",
            "--out",
            str(dst),
        ]
        assert main(argv) == 0
        r = json.loads(capsys.readouterr().out)
        assert r["patterns"] == 2 and r["records"] == 12
        report = json.loads((dst / "identity.json").read_bytes())
        assert report["pin"] == r["pin"]
        html = (dst / "identity.html").read_text(encoding="utf-8")
        assert "&lt;alt&gt;" in html and ("全表指纹组" if lang == "zh" else "Patterns") in html
        assert main(argv) == 2
