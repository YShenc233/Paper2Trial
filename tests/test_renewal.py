"""Review migration is explicit, auditable and cannot bless new evidence."""

import json
import copy
import pytest

from paper2trial.reviewer import evidence_digest, check_decisions
from paper2trial.renewal import reconcile, carry
from paper2trial.fetch import save_json
from paper2trial.cli import main


def packet(rows, task=None):
    task = task or {"unavailable": ["hidden labels"]}
    pin = evidence_digest(task, rows)
    return (
        dict(task=task, evidence=rows, input_digest=pin, schema=2),
        dict(input_digest=pin, cards=[dict(work=row["work"], decision="unreviewed") for row in rows]),
    )


def reviewed():
    rows = [
        dict(
            work="A",
            title="<img onerror=1>",
            repositories=[],
            signals=dict(neighbors=[1], methods=["state"]),
        ),
        dict(work="B", repositories=[], signals={}),
    ]
    package, decisions = packet(rows)
    decisions["cards"][0].update(
        decision="reimplement",
        transfer_mechanism="state",
        required_observations=["mains"],
        counterexample="long cycles",
        cheap_control="level",
        matched_ablation="constant",
        falsifier="active error increases",
        adapter="levels",
        source_line_references=["https://example.com"],
        nearest_prior_art=["A"],
    )
    decisions["cards"][1]["decision"] = "defer"
    return package, decisions


def test_rank_only_opt_in():
    old, records = reviewed()
    rows = copy.deepcopy(old["evidence"])
    rows[0]["signals"]["neighbors"] = [3]
    new, draft = packet(rows)
    waiting, a = reconcile(old, records, new, draft)
    assert a["counts"] == {"neighbors_changed": 1, "reused": 1}
    assert not check_decisions(new, waiting)
    ok, a = reconcile(old, records, new, draft, allow_rank_changes=True)
    assert a["counts"] == {"reused_after_rerank": 1, "reused": 1}
    assert check_decisions(new, ok)[0]["adapter"] == "levels"
    assert draft["cards"][0]["decision"] == "unreviewed"
    assert records["input_digest"] != ok["input_digest"]


@pytest.mark.parametrize("attr", ["license", "sources", "task", "title", "methods", "abstract", "revision"])
def test_relevant_changes_always_reset(attr):
    old, records = reviewed()
    rows = copy.deepcopy(old["evidence"])
    task = copy.deepcopy(old["task"])
    if attr == "task":
        task["unavailable"].append("mains")
    elif attr == "methods":
        rows[0]["signals"]["methods"] = ["different"]
    elif attr in {"license", "revision"}:
        rows[0]["repositories"] = [{attr: "changed"}]
    else:
        rows[0][attr] = "different"
    new, draft = packet(rows, task)
    result, _ = reconcile(old, records, new, draft, allow_rank_changes=True)
    assert not check_decisions(new, result)
    assert result["cards"][0] == draft["cards"][0]


def test_pending_removed_and_fresh_drafts():
    old, records = reviewed()
    rows = [old["evidence"][0], dict(work="C")]
    new, draft = packet(rows)
    draft["cards"][0]["cheap_control"] = "new notes"
    result, a = reconcile(old, records, new, draft)
    assert a["counts"] == {"draft_preserved": 1, "new": 1, "absent": 1}
    assert result == draft
    with pytest.raises(ValueError):
        reconcile(old, records, old, records)
    new["task"]["unavailable"] = []
    with pytest.raises(ValueError):
        reconcile(old, records, new, draft)


def test_unusable_past_record_does_not_block_others():
    old, decisions = reviewed()
    row = old["evidence"][0]
    row["repositories"] = [dict(repo="a/b", revision="0" * 40, checked=1, state="available")]
    old["input_digest"] = decisions["input_digest"] = evidence_digest(old["task"], old["evidence"])
    decisions["cards"][0].update(
        decision="adapt",
        repo="a/b",
        revision="0" * 40,
        license_review="approved",
        license_evidence="file",
        attribution="authors",
    )
    result, a = reconcile(old, decisions, *packet(old["evidence"]))
    assert a["counts"] == {"review_invalid": 1, "reused": 1}
    assert not check_decisions(old, result)


def test_cli_new_folder_and_escape(tmp_path):
    old, records = reviewed()
    now, draft = packet(old["evidence"])
    a, b, c = [tmp_path / k for k in "abc"]
    for folder, p, d in ((a, old, records), (b, now, draft)):
        save_json(folder / "evidence.json", p)
        save_json(folder / "decisions.json", d)
    assert main(["--lang", "zh", "carry", str(a), str(b), "--out", str(c)]) == 0
    assert "&lt;img" in (c / "review.html").read_text(encoding="utf8")
    decision = json.loads((c / "decisions.json").read_text(encoding="utf8"))
    assert decision == records
    assert json.loads((b / "decisions.json").read_text(encoding="utf8")) == draft
    assert not json.loads((c / "changes.json").read_text(encoding="utf8"))["executed"]
    with pytest.raises(ValueError):
        carry(a, b, c)
