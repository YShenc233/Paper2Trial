"""Negative controls for inflated unseen-unit claims and silently overlapping input ranges."""

import json
import random

import pytest
from paper2trial import cli
from paper2trial.populations import audit, export, read


def case(**extra):
    obj = dict(
        case="load",
        namespace="study",
        claim="describe",
        gap=0,
        fit=[["A", 0, 10]],
        evaluate=[["A", 10, 20]],
    )
    obj.update(extra)
    return obj


def spec(*cases):
    return dict(schema=1, cases=list(cases))


def one(**kw):
    return audit(spec(case(**kw)))["rows"][0]


@pytest.mark.parametrize(
    "interval,kind,gap,overlap",
    [
        ([["B", 0, 10]], "unseen", None, 0),
        ([["A", 10, 20]], "later", 0, 0),
        ([["A", 21, 31]], "later", 11, 0),
        ([["A", 8, 19]], "overlap", 0, 2),
        ([["A", 0, 10]], "overlap", 0, 10),
    ],
)
def test_position(interval, kind, gap, overlap):
    r = one(evaluate=interval)
    assert (r["observed"], r["nearest_gap"], r["shared_length"]) == (kind, gap, overlap)
    assert bool(r["issues"]) == bool(overlap)


def test_case_vs_unit_counts():
    r = audit(
        spec(
            case(claim="unseen"),
            case(case="two", evaluate=[["A", 10, 20], ["B", 20, 30]]),
            case(case="three", claim="later", namespace="elsewhere", evaluate=[["A", 10, 11]]),
        )
    )
    assert r["cases"] == 3 and r["case_units"] == 4 and r["distinct_evaluation_units"] == 3
    assert r["counts"] == {"later": 3, "unseen": 1} and r["mixed"] and r["flagged_cases"] == 1
    assert r["groups"][0]["flagged"] == 1
    assert r["groups"][2]["kinds"] == ["later", "unseen"]


def test_boundaries():
    assert one(claim="later", gap=1)["issues"] == ["gap"]
    assert one(claim="later", gap=1, evaluate=[["A", 11, 20]])["issues"] == []
    assert one(claim="unseen", evaluate=[["B", 1, 3]], gap=100)["issues"] == []
    assert one(claim="later", evaluate=[["B", 1, 3]])["issues"] == ["claim"]
    assert one(fit=[["A", 20, 25]], claim="later")["observed"] == "earlier"
    v = one(fit=[["A", 0, 5], ["A", 21, 25]], gap=2, claim="later")
    assert v["observed"] == "interleaved" and v["nearest_gap"] == 1 and v["issues"] == ["gap", "claim"]


def test_union_is_independent_of_windows():
    a = case(fit=[["A", 0, 5], ["A", 3, 10], ["A", 9, 10]], evaluate=[["A", 8, 15], ["A", 14, 20]])
    b = case(evaluate=[["A", 8, 20]])
    assert audit(spec(a)) == audit(spec(b))
    row = audit(spec(a))["rows"][0]
    assert (row["fit_length"], row["evaluation_length"], row["shared_length"]) == (10, 12, 2)
    changed = case(evaluate=[["A", 8, 20]], gap=1)
    assert audit(spec(a))["pin"] != audit(spec(changed))["pin"]


def test_support_matches_brute_force():
    rng = random.Random(47)
    for _ in range(300):

        def make():
            ranges = []
            union = set()
            for _ in range(rng.randint(1, 10)):
                a, b = sorted(rng.sample(range(42), 2))
                ranges.append(["A", a, b])
                union.update(range(a, b))
            return ranges, union

        a, left = make()
        b, right = make()
        r = one(fit=a, evaluate=b)
        assert r["shared_length"] == len(left & right)
        assert r["fit_length"] == len(left) and r["evaluation_length"] == len(right)
        assert r["nearest_gap"] == max(0, min(abs(i - j) for i in left for j in right) - 1)
        if left & right:
            assert r["observed"] == "overlap"
        elif max(left) < min(right):
            assert r["observed"] == "later"
        elif max(right) < min(left):
            assert r["observed"] == "earlier"
        else:
            assert r["observed"] == "interleaved"


@pytest.mark.parametrize(
    "override",
    [
        dict(case=""),
        dict(namespace=" x"),
        dict(case="a\nq"),
        dict(fit=[]),
        dict(fit=[["A", 1, 1]]),
        dict(fit=[["A", 4, 3]]),
        dict(fit=[["A", -1, 1]]),
        dict(fit=[["A", False, 2]]),
        dict(fit=[["A", 1, 2.5]]),
        dict(fit=[["A", 1, 2**80]]),
        dict(fit=[["A", 0]]),
        dict(fit=[[42, 0, 8]]),
        dict(fit=[[None, 0, 8]]),
        dict(fit=None),
        dict(evaluate=[]),
        dict(gap=-1),
        dict(gap=True),
        dict(gap=1.5),
        dict(claim="ahead"),
        dict(score=7),
        dict(answers=[0, 1]),
        dict(claim="LATER"),
    ],
)
def test_invalid_design(override):
    with pytest.raises(ValueError):
        one(**override)


def test_identity_and_keys(tmp_path):
    with pytest.raises(ValueError):
        audit(spec())
    with pytest.raises(ValueError):
        audit({"cases": [case()], "schema": True})
    with pytest.raises(ValueError):
        audit(spec(case(), case()))
    with pytest.raises(ValueError):
        audit(spec(case(case="é"), case(case="e\u0301")))
    r = one(fit=[["é", 0, 10]], evaluate=[["e\u0301", 9, 11]])
    assert r["observed"] == "overlap"
    path = tmp_path / "input.json"
    path.write_text('{"cases":[],"cases":[],"schema":1}', encoding="utf8")
    with pytest.raises(ValueError):
        read(path)


def test_cli_audits_and_writes_even_on_claim_failure(tmp_path):
    path = tmp_path / "units.json"
    out = tmp_path / "report"
    path.write_text(
        json.dumps(
            spec(
                case(case="<script>wrong()</script>", claim="unseen"),
                case(case="b", claim="unseen", evaluate=[["B", 0, 10]]),
            )
        ),
        encoding="utf8",
    )
    args = ["--home", str(tmp_path / "no-db"), "--lang", "zh", "populations", str(path), "--out", str(out)]
    assert cli.main(args) == 1
    html = (out / "populations.html").read_text(encoding="utf8")
    assert "<script>wrong()" not in html and "&lt;script&gt;" in html
    assert "同一对象后续时段" in html and "声明不符" in html and "未见对象" in html
    assert not (tmp_path / "no-db").exists()
    result = read(out / "populations.json")
    assert result == audit(read(path))
    result["rows"][0]["observed"] = "unseen"
    with pytest.raises(ValueError):
        export(result, tmp_path / "tampered")
    path.write_text(json.dumps(spec(case(claim="later"))), encoding="utf8")
    assert cli.main(args) == 0
    assert cli.main(["populations", str(path), "--out", str(out)]) == 0
    assert "Evaluation units" in (out / "populations.html").read_text(encoding="utf8")
