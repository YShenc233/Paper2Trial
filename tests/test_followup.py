"""Post-hoc questions cannot silently replace the registered comparison."""

from dataclasses import replace
import json
from pathlib import Path

import pytest

from paper2trial.bridge import bind, register, run_bound
from paper2trial.cli import main
from paper2trial.feedback import compare
from paper2trial.followup import followup, profile
from paper2trial.trials import digest
from test_bridge import setup as fixture_data, observe


PROFILE = Path(__file__).resolve().parents[1] / "profiles" / "adaptation-followup.toml"


def recorded(tmp, direction="min", limit=8):
    plan, package, decisions, registry, project = fixture_data(tmp)
    plan = replace(
        plan,
        methods=[*plan.methods, "decoy", "naive"],
        directions=dict(mae=direction, risk="min"),
        tolerances=dict(risk=0.01),
    )
    for name, role in [("decoy", "negative"), ("naive", "ablation")]:
        registry[name] = dict(role=role, rationale=name, files=["trainer.py"])
    folder = tmp / "registered"
    register(bind(plan, package, decisions, registry, project), folder)

    def callback(job, budget):
        row = observe(job, budget)
        key = job["method"]
        value = {"base": 2, "gate": 1, "decoy": 1, "naive": 0.9}[key]
        row.update(
            selected=digest(1 if key != "base" else 0),
            supported=job["case"] == "a",
            metrics=dict(mae=value, risk=int(key == "gate")),
        )
        return row

    original = run_bound(folder, project, callback, max_jobs=limit)
    return folder, original


@pytest.mark.parametrize("direction,sgn", [("min", 1), ("max", -1)])
def test_compare_and_pin(tmp_path, direction, sgn):
    folder, report = recorded(tmp_path, direction)
    files = {p: p.read_bytes() for p in folder.iterdir() if p.is_file()}
    analysis = compare(folder, tmp_path, "gate", trace="selected")
    controls = {r["method"]: r for r in analysis["contrasts"]}
    assert controls["base"]["median_delta"] == sgn and controls["decoy"]["ties"] == 2
    assert controls["naive"]["median_delta"] == pytest.approx(-0.1 * sgn)
    cues = analysis["signals"]
    assert {"negative", "support", "overlap", "tradeoff"} <= cues.keys()
    assert ("ablation" in cues) == (sgn == 1)
    assert cues["support"] == [dict(case="b", seeds=[1])]
    assert analysis["registered"] == next(r for r in report["methods"] if r["method"] == "gate")
    assert analysis["registered"]["decision"] == "hold"
    assert files == {p: p.read_bytes() for p in folder.iterdir() if p.is_file()}


@pytest.mark.parametrize(
    "trace", ["bad-field", "train_id", "binding", "missing", "valid_id", "plan", "seed"]
)
def test_invalid_trace(tmp_path, trace):
    folder, _ = recorded(tmp_path)
    with pytest.raises(ValueError):
        compare(folder, tmp_path, "gate", trace=trace)


def test_incomplete_and_wrong_role(tmp_path):
    folder, _ = recorded(tmp_path, limit=5)
    with pytest.raises(ValueError, match="Incomplete"):
        compare(folder, tmp_path, "gate")
    with pytest.raises(ValueError, match="candidate"):
        compare(folder, tmp_path, "decoy")


@pytest.mark.parametrize(
    "patch",
    [{"test_read": True}, {"split": "test"}, {"binding": "other"}, {"selected": "x" * 64}, {"seed": 3}],
)
def test_invalid_records(tmp_path, patch):
    folder, _ = recorded(tmp_path)
    path = folder / "records.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    rows[-1].update(patch)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    with pytest.raises(ValueError):
        compare(folder, tmp_path, "gate", trace="selected")


def test_source_stale(tmp_path):
    folder, _ = recorded(tmp_path)
    (tmp_path / "trainer.py").write_text("new")
    with pytest.raises(ValueError, match="changed"):
        compare(folder, tmp_path, "gate")


@pytest.mark.parametrize(
    "opts", [dict(per_signal=0), dict(per_signal=17), dict(audit_limit=True), dict(audit_limit=101)]
)
def test_budget(tmp_path, opts):
    with pytest.raises(ValueError):
        followup(None, tmp_path, tmp_path, "gate", PROFILE, tmp_path / "dest", **opts)


@pytest.mark.parametrize(
    "key,value",
    [
        ("task", '"../outside.toml"'),
        ("years", "[true]"),
        ("years", "[]"),
        ("observations", '["test performance"]'),
        ("terms", "{}"),
        ("terms", '{mystery=["x"]}'),
        ("terms", "{negative=[]}"),
    ],
)
def test_profile_checks(tmp_path, key, value):
    cfg = {"task": '"p.toml"', "years": "[2026]", "terms": '{negative=["shortcut"]}'}
    cfg[key] = value
    (tmp_path / "p.toml").write_bytes((PROFILE.parent / "adaptation.toml").read_bytes())
    path = tmp_path / "cfg.toml"
    path.write_text("\n".join(f"{k}={v}" for k, v in cfg.items()))
    with pytest.raises(ValueError):
        profile(path)


def test_cli_from_signed_run(tmp_path):
    folder, _ = recorded(tmp_path)
    titles = [
        "Energy disaggregation by shifts",
        "Batch active learning for offline regression",
        "Batch active learning for cancer pathology",
        "Active learning for high cost sensors",
        "Gradient conflict for language models",
    ]
    file = tmp_path / "catalog.jsonl"
    rows = [
        dict(
            external=f"id{i}",
            venue="V",
            year=2026,
            status="journal",
            title=title,
            link="https://example.org/",
            code=f"https://github.com/example/demo{i}",
        )
        for i, title in enumerate(titles)
    ]
    file.write_text("".join(json.dumps(x) + "\n" for x in rows))
    opts = ["--home", str(tmp_path / "lib"), "--lang", "zh"]
    assert main([*opts, "index", "--add", str(file), "--years", "2026"]) == 0
    out = tmp_path / "result"
    cmd = [
        *opts,
        "followup",
        str(folder),
        str(PROFILE),
        "--project",
        str(tmp_path),
        "--method",
        "gate",
        "--trace",
        "selected",
        "--out",
        str(out),
    ]
    assert main(cmd) == 0
    assert main(cmd) == 2
    assert main([*opts, "check", str(out / "review")]) == 0

    def item(name):
        return json.loads((out / name).read_bytes())

    results = item("followup.json")
    papers = item("papers.json")
    assert results.pop("pin") == digest(results)
    assert results["search_sha"] == digest(papers)
    assert {r["title"] for r in papers["items"]} >= {titles[0], titles[1]}
    assert titles[-1] not in {r["title"] for r in papers["items"]}
    assert item("deferred.json") == papers["deferred"]
    assert {"prior", "support", "overlap"} <= results["routes"].keys()
    assert all((out / n).stat().st_size for n in ["NEXT.md", "followup.html", "papers.html"])
