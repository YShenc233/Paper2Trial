"""Receipts can cite several papers and several reviews of the same evidence."""

from copy import deepcopy
import json

import pytest

from paper2trial.bridge import bind, register
from paper2trial.cli import main
from paper2trial.fetch import save_json
from paper2trial.lineage import build, export
from paper2trial.reviewer import evidence_digest
from paper2trial.trials import Plan, digest


def dump_rows(path, rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf8")


@pytest.fixture
def study(tmp_path):
    obj = tmp_path / "private.py"
    obj.write_text('raise RuntimeError("never read by the archived index")', encoding="utf8")
    task = dict(unavailable=["test labels"])
    evidence = [
        dict(work=w, title="Survey <script>bad()</script> " + w, repositories=[]) for w in ("A", "B")
    ]
    pin = evidence_digest(task, evidence)
    package = dict(schema=2, task=task, evidence=evidence, input_digest=pin)
    notes = dict(
        input_digest=pin,
        cards=[
            dict(
                work=w,
                decision="reimplement",
                adapter="read-" + w,
                required_observations=["aggregate"],
                nearest_prior_art=["Review"],
                transfer_mechanism="A link",
                counterexample="wrong rank",
                cheap_control="constant",
                matched_ablation="mean",
                falsifier="no gain",
                source_line_references=["javascript:x()", "https://example.org/test"],
            )
            for w in ("A", "B")
        ],
    )
    plan = Plan(
        "Can we transfer?",
        "Label ranking",
        "No gain",
        "base",
        ["base", "candidate", "probe"],
        ["c1", "c2"],
        [1],
        "mae",
        {"mae": "min"},
        {"steps": 5},
        1,
        0,
        diagnostic_only=["probe"],
    )
    entries = {
        name: dict(
            role="control" if name == "base" else "candidate",
            works=[] if name == "base" else ["A", "B"],
            files=["private.py"],
            rationale="Same support",
        )
        for name in plan.methods
    }
    receipt = bind(plan, package, notes, entries, tmp_path)
    folder = tmp_path / "registered"
    register(receipt, folder)
    obj.unlink()
    save_json(tmp_path / "paper.json", package)
    save_json(tmp_path / "review.json", notes)
    save_json(folder / "review.json", {"obsolete": True})
    inventory = dict(
        schema=1,
        reviews=[dict(evidence="paper.json", decisions="review.json")],
        runs=[dict(id="r", folder="registered")],
    )
    rows = [
        dict(
            **job,
            binding=receipt["pin"],
            status="ok",
            seconds=1,
            test_read=False,
            train_id="a",
            valid_id="b",
            input="aggregate",
            target="meter",
            metrics={"mae": 8 if job["method"] == "base" else 5},
        )
        for job in plan.jobs()
    ]
    return inventory, notes, rows, folder


def test_registered_then_partial_then_complete(tmp_path, study):
    inv, _, rows, folder = study
    a = build(inv, tmp_path)
    r = a["runs"]["r"]
    assert r["state"] == "registered" and r["missing"] == 6 and r["methods"][1]["decision"] == "incomplete"
    dump_rows(folder / "records.jsonl", rows[:1])
    b = build(inv, tmp_path)
    assert b["summary"]["partial"] == 1 and b["runs"]["r"]["missing"] == 5
    # All pairs for the candidate do not complete the separate diagnostic.
    dump_rows(folder / "records.jsonl", [row for row in rows if row["method"] != "probe"])
    partial = build(inv, tmp_path)["runs"]["r"]["methods"][1]
    assert partial["decision"] == "incomplete" and partial["median_gain"] is None
    dump_rows(folder / "records.jsonl", rows)
    c = build(inv, tmp_path)
    assert len({o["pin"] for o in (a, b, c)}) == 3
    assert c["summary"]["received"] == 6 and c["summary"]["works"] == 2
    assert c["summary"]["cards"] == 2 and len(c["works"]["A"]) == 2
    mainrow = c["runs"]["r"]["methods"][1]
    assert mainrow["median_gain"] == 37.5 and mainrow["wins"] == 2
    assert mainrow["decision"] == "replicate"
    assert c["runs"]["r"]["methods"][2]["decision"] == "diagnostic"
    assert build(inv, tmp_path) == c


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_cli_and_escaped_views(tmp_path, study, lang):
    inv, _, rows, folder = study
    dump_rows(folder / "records.jsonl", rows)
    save_json(tmp_path / "map.json", inv)
    out = tmp_path / "output"
    args = ["--lang", lang, "lineage", str(tmp_path / "map.json"), "--out", str(out)]
    assert main(args) == 0
    assert main(args) == 2
    result = json.loads((out / "lineage.json").read_bytes())
    assert result == build(inv, tmp_path)
    assert str(tmp_path) not in json.dumps(result)
    for name in ("lineage.html", "lineage-papers.html"):
        page = (out / name).read_text(encoding="utf8")
        assert "bad()" in page and "<script>bad()" not in page
        assert 'href="javascript:' not in page and result["pin"] in page
    result["summary"]["complete"] = 42
    with pytest.raises(ValueError, match="Changed lineage"):
        export(result, tmp_path / "bad")


def test_review_variants_must_be_coherent(tmp_path, study):
    inv, notes, _, _ = study
    options = []
    for i in [0, 1]:
        newer = deepcopy(notes)
        newer["cards"][i]["counterexample"] = "Replacement review"
        save_json(tmp_path / f"v{i}.json", newer)
        options.append(dict(evidence="paper.json", decisions=f"v{i}.json"))
    original = inv["reviews"]
    inv["reviews"] = options
    with pytest.raises(ValueError, match="No single"):
        build(inv, tmp_path)
    inv["reviews"] += original
    data = build(inv, tmp_path)
    assert data["runs"]["r"]["consistent_reviews"] == [digest(notes)]
    inv["reviews"].reverse()
    assert build(inv, tmp_path) == data


@pytest.mark.parametrize("bad", ["test", "split", "pin", "pair", "duplicate", "budget", "nan"])
def test_reject_changed_or_contaminated_rows(tmp_path, study, bad):
    inv, _, rows, folder = study
    r = rows[-1]
    if bad == "test":
        r["test_read"] = True
    if bad == "split":
        r["split"] = "test"
    if bad == "pin":
        r["binding"] = "elsewhere"
    if bad == "pair":
        r["valid_id"] = "other"
    if bad == "duplicate":
        rows.append(r)
    if bad == "budget":
        r["budget_id"] = "amended"
    if bad == "nan":
        r["metrics"]["mae"] = float("nan")
    dump_rows(folder / "records.jsonl", rows)
    with pytest.raises(ValueError):
        build(inv, tmp_path)


@pytest.mark.parametrize("status", ["stopped", "failed"])
def test_failure_keeps_denominator(tmp_path, study, status):
    inv, _, rows, folder = study
    rows[1].update(status=status, reason="capacity")
    dump_rows(folder / "records.jsonl", rows)
    z = build(inv, tmp_path)
    assert z["summary"]["failed"] == 1
    assert z["summary"]["expected"] == z["summary"]["received"] == 6
    assert z["runs"]["r"]["methods"][1]["decision"] == "incomplete"


@pytest.mark.parametrize(
    "bad",
    [
        "wrong role",
        "candidate",
        "plan",
        "rationale",
        "duplicate work",
        "source",
        "adapter",
        "writer",
        "review",
        "unbound",
        "packet",
    ],
)
def test_receipt_and_paper_consistency(tmp_path, study, bad):
    inv, _, _, folder = study
    path = folder / "binding.json"
    r = json.loads(path.read_bytes())
    entry = r["definition"]["entries"]["candidate"]
    if bad == "wrong role":
        entry["role"] = "control"
    if bad == "candidate":
        entry["evidence"] = []
    if bad == "plan":
        save_json(folder / "plan.json", {})
    if bad == "rationale":
        entry["rationale"] = " "
    if bad == "duplicate work":
        entry["evidence"].append(entry["evidence"][0])
    if bad == "source":
        entry["sources"] = {"../ignored.py": "f" * 64}
    if bad == "adapter":
        entry["evidence"][0]["adapter"] = "tampered"
    if bad == "writer":
        (folder / ".writing").touch()
    if bad == "review":
        inv["reviews"] *= 2
    if bad == "unbound":
        entry["sources"] = {}
    if bad == "packet":
        payload = json.loads((tmp_path / "paper.json").read_bytes())
        payload["task"]["unavailable"] = []
        save_json(tmp_path / "paper.json", payload)
    r["pin"] = digest(r["definition"])
    save_json(path, r)
    with pytest.raises(ValueError):
        build(inv, tmp_path)


@pytest.mark.parametrize(
    "bad", ["/elsewhere", "../sibling", ".", "relative/./dir", "a//b", "Z:/example/mock", "x\\a"]
)
def test_relative_files_only(tmp_path, study, bad):
    inv, *_ = study
    inv["runs"][0]["folder"] = bad
    with pytest.raises(ValueError):
        build(inv, tmp_path)


def test_registry_identity_and_replacement(tmp_path, study):
    inv, _, _, folder = study
    inv["runs"][0]["superseded_by"] = "missing"
    with pytest.raises(ValueError, match="replacement"):
        build(inv, tmp_path)
    inv["runs"][0]["superseded_by"] = "r"
    with pytest.raises(ValueError, match="replacement"):
        build(inv, tmp_path)
    inv["runs"].append(dict(id="r", folder="registered"))
    with pytest.raises(ValueError, match="Duplicate run"):
        build(inv, tmp_path)
    inv["runs"][1].update(id="second")
    with pytest.raises(ValueError, match="Duplicate bound"):
        build(inv, tmp_path)
    receipt = json.loads((folder / "binding.json").read_bytes())
    original = deepcopy(receipt)
    receipt["definition"]["entries"]["candidate"]["rationale"] = "A distinct protocol"
    with pytest.raises(ValueError, match="Changed binding"):
        save_json(folder / "binding.json", receipt)
        build(inv, tmp_path)
    receipt["pin"] = digest(receipt["definition"])
    register(receipt, tmp_path / "revision")
    inv["runs"][1].update(folder="revision")
    inv["runs"][0].update(superseded_by="second")
    save_json(folder / "binding.json", original)
    data = build(inv, tmp_path)
    assert data["summary"]["superseded"] == 1
    old = data["runs"]["r"]["methods"][1]
    assert old["decision"] == "superseded" and old["archived_decision"] == "incomplete"


def test_interrupted_jobs_never_count_as_observations(tmp_path, study):
    inv, _, rows, folder = study
    job = {key: rows[0][key] for key in ("method", "case", "seed", "binding", "plan", "budget_id", "split")}
    dump_rows(folder / "interruptions.jsonl", [job, job])
    report = build(inv, tmp_path)
    assert report["summary"]["interruptions"] == 2 and report["summary"]["received"] == 0
    dump_rows(folder / "records.jsonl", rows)
    report = build(inv, tmp_path)
    assert report["runs"]["r"]["interruptions"] == 2 and report["summary"]["received"] == 6
    for key, value in (("case", "bad"), ("split", "test"), ("seed", True), ("method", "ghost")):
        dump_rows(folder / "interruptions.jsonl", [{**job, key: value}])
        with pytest.raises(ValueError, match="interrup"):
            build(inv, tmp_path)


def test_more_than_one_matching_revision(tmp_path, study):
    inv, notes, *_ = study
    newer = deepcopy(notes)
    newer["cards"].reverse()
    save_json(tmp_path / "other.json", newer)
    inv["reviews"].append(dict(evidence="paper.json", decisions="other.json"))
    z = build(inv, tmp_path)
    assert z["runs"]["r"]["consistent_reviews"] == sorted([digest(notes), digest(newer)])
    assert z["summary"]["cards"] == 2 and len(z["works"]["A"]) == 2


def test_duplicate_inventory_key_rejected(tmp_path, capsys):
    path = tmp_path / "duplicate.json"
    path.write_text('{"schema":1,"schema":1}', encoding="utf8")
    assert main(["lineage", str(path), "--out", str(tmp_path / "result")]) == 2
    assert "Repeated" in capsys.readouterr().err
    assert not (tmp_path / "result").exists()


def test_duplicate_observation_key(tmp_path, study):
    inv, _, _, folder = study
    (folder / "records.jsonl").write_text('{"plan":"one","plan":"two"}\n', encoding="utf8")
    with pytest.raises(ValueError, match="Repeated"):
        build(inv, tmp_path)


def test_partial_without_test_attestation_rejected(tmp_path, study):
    inv, _, rows, folder = study
    rows[1]["test_read"] = None
    dump_rows(folder / "records.jsonl", rows[:2])
    with pytest.raises(ValueError, match="attestation"):
        build(inv, tmp_path)
