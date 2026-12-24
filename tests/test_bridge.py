from dataclasses import asdict
import json

import pytest
from paper2trial.bridge import bind, register, run_bound, verify
from paper2trial.cli import main
from paper2trial.reviewer import evidence_digest
from paper2trial.trials import Plan
from paper2trial.fetch import save_json


def setup(tmp):
    source = tmp / "trainer.py"
    source.write_text('raise RuntimeError("Never import this file")', encoding="utf8")
    task = dict(unavailable=["test labels"])
    evidence = [dict(work="A", repositories=[])]
    pin = evidence_digest(task, evidence)
    package = dict(input_digest=pin, task=task, evidence=evidence, schema=2)
    card = dict(
        work="A",
        adapter="conditional",
        decision="reimplement",
        transfer_mechanism="state head",
        counterexample="steady loads",
        cheap_control="constant",
        matched_ablation="gate only",
        falsifier="loss of recall",
        required_observations=["aggregate"],
        nearest_prior_art=["A"],
        source_line_references=["A sec 2"],
    )
    decisions = dict(input_digest=pin, cards=[card])
    plan = Plan(
        "Does activity help?",
        "Conditional mean",
        "Worse MAE",
        "base",
        ["base", "gate"],
        ["a", "b"],
        [1],
        "mae",
        {"mae": "min"},
        {"steps": 10},
        1,
        0,
    )
    registry = {
        "base": dict(role="control", rationale="direct", files=["trainer.py"]),
        "gate": dict(role="candidate", rationale="conditional", files=["trainer.py"], works=["A"]),
    }
    return plan, package, decisions, registry, tmp


def observe(job, budget):
    assert budget == {"steps": 10}
    budget.clear()
    return dict(
        status="ok",
        test_read=False,
        train_id="t",
        valid_id="v",
        input="x",
        target="y",
        metrics=dict(mae=1 if job["method"] == "gate" else 2),
        seconds=0.1,
    )


def test_bind_and_resume(tmp_path):
    plan, package, decisions, registry, project = setup(tmp_path)
    for name, value in [
        ("plan", asdict(plan)),
        ("evidence", package),
        ("decisions", decisions),
        ("registry", registry),
    ]:
        save_json(project / f"{name}.json", value)
    target = project / "results"
    assert (
        main(
            [
                "bind",
                str(project / "plan.json"),
                str(project),
                str(project / "registry.json"),
                "--project",
                str(project),
                "--out",
                str(target),
            ]
        )
        == 0
    )
    assert not (target / "records.jsonl").exists()
    first = run_bound(target, project, observe, max_jobs=2)
    assert first["received"] == 2 and first["expected"] == 4
    (target / "STOP").touch()
    assert run_bound(target, project, observe, max_jobs=2)["received"] == 2
    (target / "STOP").unlink()
    result = run_bound(target, project, observe, max_jobs=4)
    assert result["methods"][0]["wins"] == 2 and result["received"] == 4
    assert (target / "review.html").exists()
    receipt = json.loads((target / "binding.json").read_text(encoding="utf8"))
    assert verify(receipt, project) == plan
    (project / "trainer.py").write_text("changed", encoding="utf8")
    with pytest.raises(ValueError, match="Implementation changed"):
        run_bound(target, project, observe, max_jobs=5)


def test_unreviewed_and_escape(tmp_path):
    plan, p, d, r, pr = setup(tmp_path)
    r["base"]["files"] = ["../trainer.py"]
    with pytest.raises(ValueError, match="relative"):
        bind(plan, p, d, r, pr)
    r["base"]["files"] = ["trainer.py"]
    d["cards"][0]["decision"] = "defer"
    with pytest.raises(ValueError, match="reviewed"):
        bind(plan, p, d, r, pr)


@pytest.mark.parametrize(
    "bad", [dict(split="test"), dict(test_read=True), dict(binding="manual"), dict(train_id="other")]
)
def test_keep_prior_rows_on_invalid_observation(tmp_path, bad):
    target = tmp_path / "bound"
    register(bind(*setup(tmp_path)), target)
    run_bound(target, tmp_path, observe, max_jobs=1)
    prior = (target / "records.jsonl").read_bytes()
    with pytest.raises(ValueError):
        run_bound(target, tmp_path, lambda j, b: {**observe(j, b), **bad}, max_jobs=1)
    assert (target / "records.jsonl").read_bytes() == prior
    assert not (target / ".writing").exists()


def test_failure_is_terminal_and_visible(tmp_path):
    target = tmp_path / "bound"
    register(bind(*setup(tmp_path)), target)
    result = run_bound(
        target, tmp_path, lambda *_: dict(status="failed", test_read=False, reason="OOM"), max_jobs=9
    )
    assert result["received"] == 1 and result["failures"][0]["reason"] == "OOM"
    assert run_bound(target, tmp_path, observe, max_jobs=10)["methods"][0]["decision"] == "incomplete"


def test_interruption_is_audited_without_inventing_attestations(tmp_path):
    target = tmp_path / "bound"
    register(bind(*setup(tmp_path)), target)

    def interrupt(job, budget):
        raise RuntimeError("private exception text")

    with pytest.raises(RuntimeError):
        run_bound(target, tmp_path, interrupt, max_jobs=1)
    text = (target / "interruptions.jsonl").read_text(encoding="utf8")
    assert "private" not in text and "test_read" not in text
    event = json.loads(text)
    assert event["exception"] == "RuntimeError" and event["method"] == "base"
    assert not (target / "records.jsonl").exists()
    assert run_bound(target, tmp_path, observe, max_jobs=1)["received"] == 1


def test_atomic_batch_ingestion(tmp_path):
    from paper2trial.bridge import ingest_bound

    plan, *args = setup(tmp_path)
    receipt = bind(plan, *args)
    folder = tmp_path / "registered"
    register(receipt, folder)
    items = [dict(**job, **observe(job, dict(plan.budget)), binding=receipt["pin"]) for job in plan.jobs()]
    ingested = ingest_bound(folder, tmp_path, items[:1])
    assert ingested["received"] == 1
    records = folder / "records.jsonl"
    first = records.read_bytes()
    for change in [
        dict(binding="other"),
        dict(train_id="different"),
        dict(test_read=True),
        dict(case="unregistered"),
    ]:
        with pytest.raises(ValueError):
            ingest_bound(folder, tmp_path, [*items[1:3], dict(items[3], **change)])
        assert first == records.read_bytes()
    with pytest.raises(ValueError):
        ingest_bound(folder, tmp_path, items)
    assert records.read_bytes() == first
    stream = tmp_path / "batch.jsonl"
    stream.write_text("".join(json.dumps(item) + "\n" for item in items[1:]), encoding="utf8")
    assert main(["ingest", str(folder), str(stream), "--project", str(tmp_path)]) == 0
    assert len(records.read_text("utf8").splitlines()) == 4
    assert main(["ingest", str(folder), str(stream), "--project", str(tmp_path)]) == 2
    complete = ingest_bound(folder, tmp_path, [])
    assert complete["methods"][0]["decision"] == "replicate"
    assert complete["received"] == 4


def test_recheck_shared_sources_once_each_time(tmp_path, monkeypatch):
    from paper2trial import bridge

    receipt = bind(*setup(tmp_path))
    calls = []
    original = bridge.checksum

    def count(file):
        calls.append(file)
        return original(file)

    monkeypatch.setattr(bridge, "checksum", count)
    verify(receipt, tmp_path)
    assert len(calls) == 1
    (tmp_path / "trainer.py").write_text("changed", encoding="utf8")
    with pytest.raises(ValueError, match="Implementation changed"):
        verify(receipt, tmp_path)
    assert len(calls) == 2


def test_external_source_change_mid_batch(tmp_path):
    from paper2trial.bridge import ingest_bound

    plan, *args = setup(tmp_path)
    receipt = bind(plan, *args)
    folder = tmp_path / "registered"
    register(receipt, folder)

    def rows():
        for job in plan.jobs():
            yield dict(**job, **observe(job, dict(plan.budget)), binding=receipt["pin"])
        (tmp_path / "trainer.py").write_text("drift", encoding="utf8")

    with pytest.raises(ValueError, match="Implementation changed"):
        ingest_bound(folder, tmp_path, rows())
    assert not (folder / "records.jsonl").exists()
