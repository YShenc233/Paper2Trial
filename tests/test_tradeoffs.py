from dataclasses import replace
import json

import pytest

from paper2trial.cli import main
from paper2trial.tradeoffs import audit, export, inspect
from paper2trial.trials import Plan, review


def trial(**kw):
    p = Plan(
        "Do wins overlap?",
        "Smaller error without giving up peaks",
        "A drop on activities refutes joint improvement",
        "base",
        ["base", "new", "negative"],
        ["one", "two", "three"],
        [1],
        "error",
        {"error": "min", "active": "min", "recall": "max"},
        {"updates": 5},
        2,
        2,
        tolerances={"recall": 0.0625},
        relative_tolerances={"active": 5},
        null_metric="null",
        min_null_wins=2,
        diagnostic_only=["negative"],
        safeguards=[
            {"name": "peaks", "min_cases": 2, "bounds": {"recall": 0.75}, "gain_pct": {"active": -5}}
        ],
    )
    p = replace(p, **kw)

    def create(j):
        m = j["method"]
        error, active, recall = (10, 20, 0.875)
        if m == "new":
            error, active, recall = {
                "one": (6, 20, 0.875),
                "two": (7, 22, 0.875),
                "three": (11, 21, 0.8125),
            }[j["case"]]
        if m == "negative":
            error, active, recall = (1, 10, 1.0)
        return dict(
            j,
            seconds=1,
            test_read=False,
            status="ok",
            train_id="train",
            valid_id=j["case"],
            input="aggregate",
            target="sequence",
            metrics=dict(error=error, active=active, recall=recall, null=15),
        )

    return p, [create(j) for j in p.jobs()]


def row(rows, case, method, seed=1):
    return next(r for r in rows if (r["case"], r["method"], r["seed"]) == (case, method, seed))


def test_counts_preserve_registered_decision_with_disjoint_passes():
    p, r = trial()
    a = audit(p, r, pin=p.pin)
    b = audit(p, reversed(r), pin=p.pin)
    assert a == b
    assert [m["registered"] for m in a["methods"]] == review(p, r)["methods"]
    new, neg = a["methods"]
    assert new["registered"]["decision"] == "replicate"
    assert new["counts"] == dict(no_win=1, unpaired=0, unavailable=0, costly=1, unresolved=0, aligned=1)
    assert neg["diagnostic_only"] and neg["registered"]["decision"] == "hold"
    assert neg["counts"]["aligned"] == 3
    assert a["cases"][1]["losses"] == ["active gain_pct", "peaks / active gain_pct"]
    assert a["cases"][2]["losses"] == []
    assert all(x["pass_median"] for x in new["thresholds"])


def test_maximize_and_seed_aggregation_use_signed_mean():
    p, r = trial(primary="recall", seeds=[1, 2], stage="confirmation", null_metric="", min_null_wins=0)
    row(r, "one", "new")["metrics"]["recall"] = 0.875
    row(r, "one", "new", 2)["metrics"]["recall"] = 1.0
    v = audit(p, r, pin=p.pin)["cases"][0]
    assert v["metrics"]["recall"]["candidate"]["mean"] == 0.9375
    assert v["status"] == "aligned" and v["gain_pct"] > 0 and v["weak_null"] is None


@pytest.mark.parametrize("null_wins,expected", [(0, "aligned"), (1, "costly")])
def test_null_equality_only_vetoes_when_required(null_wins, expected):
    p, r = trial(min_null_wins=null_wins)
    for x in r:
        if x["case"] == "one":
            x["metrics"]["null"] = 6
    v = audit(p, r, pin=p.pin)["cases"][0]
    assert v["weak_null"] and v["status"] == expected


def test_missing_failures_and_zero_reference_are_distinct():
    p, r = trial()
    r.remove(row(r, "one", "new"))
    row(r, "two", "new").update(status="stopped", reason="budget")
    row(r, "three", "base")["metrics"]["error"] = 0
    a = audit(p, r, pin=p.pin)
    assert a["missing"] == [["one", 1, "new"]] and a["failures"][0]["reason"] == "budget"
    first = a["methods"][0]
    assert first["counts"]["unpaired"] == 2 and first["counts"]["unavailable"] == 1
    assert first["registered"]["decision"] == "incomplete"
    assert all(v["median"] is None for v in first["thresholds"])


def test_missing_metric_preserves_denominator_and_known_loss():
    p, r = trial()
    for c in ("one", "two"):
        x = row(r, c, "new")
        x["metrics"]["recall"] = None
        x["unavailable"] = {"recall": "no event"}
    a = audit(p, r, pin=p.pin)
    assert a["cases"][0]["status"] == "unresolved"
    assert a["cases"][1]["status"] == "costly" and a["cases"][1]["unknown"]
    assert a["methods"][0]["thresholds"][0]["pass_median"] is None


def test_unknown_relative_reference_cannot_be_assumed_safe():
    p, r = trial()
    row(r, "one", "base")["metrics"]["active"] = 0
    a = audit(p, r, pin=p.pin)
    assert a["cases"][0]["status"] == "unresolved"
    assert a["cases"][0]["unknown"] == ["active gain_pct", "peaks / active gain_pct"]


@pytest.mark.parametrize("edit", ["test", "pair", "duplicate", "budget", "null", "pin"])
def test_integrity(edit):
    p, r = trial()
    x = row(r, "one", "new")
    if edit == "test":
        x["test_read"] = True
    if edit == "pair":
        x["valid_id"] = "other"
    if edit == "duplicate":
        r.append(x)
    if edit == "budget":
        x["budget_id"] = "wrong"
    if edit == "null":
        x["metrics"]["null"] = 2
    with pytest.raises(ValueError):
        audit(p, r, pin="bad" if edit == "pin" else p.pin)


def save(folder, p, r):
    (folder / "plan.json").write_text(json.dumps(p.definition()), encoding="utf8")
    (folder / "records.jsonl").write_text("".join(json.dumps(x) + "\n" for x in r), encoding="utf8")


def test_check_raw_and_binding(tmp_path):
    p, r = trial()
    save(tmp_path, p, r)
    report = inspect(tmp_path, pin=p.pin)
    assert report["source_pin"] is None and report["scope"] == "diagnostic_only"
    with pytest.raises((OSError, ValueError)):
        inspect(tmp_path, pin=p.pin, project=tmp_path)
    report["expected_cases"] = 1
    with pytest.raises(ValueError, match="fingerprint"):
        export(report, tmp_path / "edited")


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_cli_with_escaping(tmp_path, lang):
    p, r = trial(methods=["base", "new", "negative", "<script>oops()</script>"])
    save(tmp_path, p, r)
    out = tmp_path / "out"
    args = ["--lang", lang, "tradeoffs", str(tmp_path), "--pin", p.pin, "--out", str(out)]
    assert main(args) == 0
    assert json.loads((out / "tradeoffs.json").read_bytes()) == audit(p, r, pin=p.pin)
    for name, other in [("tradeoffs", "cases"), ("cases", "tradeoffs")]:
        s = (out / (name + ".html")).read_text(encoding="utf8")
        assert "&lt;script&gt;" in s and "<script>oops()" not in s
        assert f'href="{other}.html"' in s
    assert main(args) == 2
