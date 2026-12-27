"""Decisions before outcomes, including small exhaustive checks."""

from copy import deepcopy
from fractions import Fraction
from itertools import product
from pathlib import Path

import pytest

from paper2trial.cli import main
from paper2trial.populations import read
from paper2trial.quota_feasibility import assess, export
from paper2trial.quota_replay import freeze

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def plan(values, slots):
    return freeze(
        dict(
            schema=1,
            question="Which machine?",
            metric="Error",
            direction="min",
            seed=1,
            strata=[dict(id="a", slots=slots)],
            units=[dict(id=str(i), stratum="a", priority=v) for i, v in enumerate(values)],
        )
    )


@pytest.mark.parametrize(
    ("values", "slots", "reason", "changed", "shift", "limit"),
    [
        ([4], 0, "fixed_quota", 0, "0", "0"),
        ([1, 2, 3], 3, "fixed_quota", 0, "0", "0"),
        ([None, None], 1, "insufficient_priorities", 0, "0", "0"),
        ([2, None, None, None], 1, "insufficient_priorities", 0, "0", "0"),
        ([7, 7, 7, None], 1, "tied", 0, "0", "1/2"),
        ([1, 1, 0, 0], 1, "partial", 4, "1/2", "3/4"),
        ([5, 4, 3, None], 3, "saturated", 3, "1/2", "1/2"),
        ([5, 4, 3, None], 2, "saturated", 2, "1/2", "1/2"),
        ([-1, -2, None], 1, "saturated", 2, "1/3", "1/3"),
    ],
)
def test_cases(values, slots, reason, changed, shift, limit):
    frozen = plan(values, slots)
    snap = deepcopy(frozen)
    report = assess(frozen)
    assert frozen == snap
    assert report["uses_outcomes"] is False and report["plan_pin"] == frozen["pin"]
    g = report["strata"][0]
    assert (g["reason"], g["changed"]) == (reason, changed)
    assert (g["exact"]["shift"], g["exact"]["ceiling"]) == (shift, limit)
    assert g["exact"]["mean_bound"] == ("0" if shift == "0" else None)


def test_extreme_assignments_match_capacity():
    # At most one coordinate is fractional at a vertex. Symmetry lets it go last.
    for n in range(1, 7):
        for k in range(n + 1):
            uniform = Fraction(k, n)
            for m in range(n + 1):
                left = m * uniform
                candidates = []
                for binary in product((0, 1), repeat=max(0, m - 1)):
                    tail = left - sum(binary)
                    if 0 <= tail <= 1:
                        rates = (*binary, tail) if m else ()
                        candidates.append(sum((abs(p - uniform) for p in rates), Fraction()) / 2)
                case = plan(list(range(m)) + [None] * (n - m), k)
                summary = assess(case)["summary"]
                assert Fraction(summary["exact"]["shift"]) == max(candidates)
                assert summary["exact"]["shift"] == summary["exact"]["ceiling"]
                assert Fraction(summary["exact"]["unrestricted"]) == k * (1 - uniform)


def test_gain_span_is_tight_on_full_cohort():
    for slots in range(6):
        frozen = plan([3, 3, None, 2, 1], slots)
        deltas = [Fraction(x["probability"]) - Fraction(x["uniform"]) for x in frozen["rates"]]
        report = assess(frozen, gain_span=2.5)
        advantages = [
            sum(d * g for d, g in zip(deltas, gains)) / 5
            for gains in product((Fraction(-7), Fraction(-9, 2)), repeat=5)
        ]
        limit = Fraction(report["summary"]["exact"]["mean_bound"])
        assert min(advantages) == -limit and max(advantages) == limit
        assert assess(frozen, gain_span=0)["summary"]["mean_bound"] == 0


@pytest.mark.parametrize("bad", [-1, True, float("inf"), float("nan"), 1e101, "3"])
def test_reject_bad_span(bad):
    with pytest.raises(ValueError):
        assess(plan([1, None, 2], 1), gain_span=bad)


def test_reject_changed_plan_or_outcome_input():
    frozen = plan([None, 4, 3], 2)
    with pytest.raises(ValueError):
        assess({**frozen, "outcomes": []})
    frozen["rates"][0]["probability"] = "1"
    with pytest.raises(ValueError, match="Changed"):
        assess(frozen)


def test_cli_reports_exact_limits_before_scoring(tmp_path):
    folder = tmp_path / "plan"
    assert main(["quota-plan", str(EXAMPLES / "quota-design.json"), "--out", str(folder)]) == 0
    out = tmp_path / "report"
    assert (
        main(
            [
                "--lang",
                "zh",
                "quota-feasibility",
                str(folder / "plan.json"),
                "--gain-span",
                "5",
                "--out",
                str(out),
            ]
        )
        == 0
    )
    result = read(out / "feasibility.json")
    assert result["summary"]["exact"] == dict(
        shift="1/3", ceiling="5/6", unrestricted="7/6", mean_bound="1/3"
    )
    page = (out / "feasibility.html").read_text(encoding="utf8")
    assert "同分使概率不变" in page and "5/6" in page and result["pin"] in page
    with pytest.raises(ValueError, match="empty"):
        export(result, out)
    result["strata"][0]["reason"] = "tied"
    with pytest.raises(ValueError, match="changed"):
        export(result, tmp_path / "changed")


def test_escape_and_unknown_range(tmp_path):
    spec = read(EXAMPLES / "quota-design.json")
    spec["question"] = "<script>external()</script>"
    spec["strata"][0]["id"] = "<tag>"
    for u in spec["units"]:
        if u["stratum"] == "East":
            u["stratum"] = "<tag>"
    data = assess(freeze(spec))
    assert data["summary"]["mean_bound"] is None
    export(data, tmp_path)
    page = (tmp_path / "feasibility.html").read_text(encoding="utf8")
    assert "&lt;tag&gt;" in page and "&lt;script&gt;" in page and spec["question"] not in page
