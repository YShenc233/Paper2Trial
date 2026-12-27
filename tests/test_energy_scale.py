"""Exact, synthetic examples of cancellation, segment boundaries and ties."""

from copy import deepcopy
from fractions import Fraction
import json
from random import Random

import pytest

from paper2trial.energy_scale import analyze, export, lock, verify


def segment(name, start, a, b):
    assert len(a) == len(b)
    return dict(
        unit=name,
        start=start,
        target_w=[10] * len(a),
        predictions=[dict(method=m, watts=[10 + x for x in err]) for m, err in zip(("A", "B"), (a, b))],
    )


def case(*segments, widths=(1, 2, 4), period=8):
    rows = list(segments) or [segment("Room", 0, [-4, 4] * 2, [1] * 4)]
    plan = dict(
        period_s=period,
        methods=["A", "B"],
        block_ticks=list(widths),
        segments=[dict(unit=r["unit"], start=r["start"], count=len(r["target_w"])) for r in rows],
    )
    actual = dict(partition="valid", segments=rows)
    return plan, actual


def check(plan, actual):
    return analyze(plan, actual, pin=lock(plan)["policy_pin"])


def test_strict_reversal_and_no_mutation():
    p, r = case()
    backup = deepcopy((p, r))
    a = check(p, r)
    assert (p, r) == backup and verify(p, r, a, pin=lock(p)["policy_pin"])
    assert [k["gain_w"] for k in a["overall"]] == [3, -1, -1]
    assert a["summary"]["reversed_scales"] == 2
    vals = a["units"][0]["series"]
    assert vals[1]["first_cancelled_wh"] == 16 * 8 / 3600
    assert vals[2]["second_abs_wh"] == 4 * 8 / 3600
    a["summary"]["reversed_scales"] = 0
    with pytest.raises(ValueError):
        verify(p, r, a, pin=lock(p)["policy_pin"])


@pytest.mark.parametrize("period", [6, 8, 60])
def test_segments_never_cancel_across_boundaries_or_drop_a_tail(period):
    p, r = case(segment("u", 0, [2, 2, -1], [0, 0, 0]), segment("u", 4, [1], [0]), period=period)
    r["segments"].reverse()
    r["segments"][0]["predictions"].reverse()
    x = check(p, r)["units"][0]["series"]
    assert [s["blocks"] for s in x] == [4, 3, 2]
    assert [s["first_w"] for s in x] == [1.5, 1.5, 1]
    assert x[-1]["first_abs_wh"] == 4 * period / 3600


def test_equal_unit_weight_ties_and_different_segment_lengths():
    p, r = case(segment("short", 0, [6], [0]), segment("long", 0, [0] * 16, [3] * 16))
    assert check(p, r)["overall"][0]["gain_w"] == 1.5
    p, r = case(segment("tie", 0, [-4, 4], [4, 4]))
    a = check(p, r)
    assert a["overall"][0]["gain_w"] == 0 and a["overall"][1]["gain_w"] == -4
    assert a["summary"]["reversed_scales"] == 0


def test_exact_equivalence_to_direct_sums():
    rng = Random(42)
    for n in range(1, 39):
        a, b = [[rng.randint(-10, 12) for _ in range(n)] for _ in range(2)]
        p, r = case(segment("one", 1, a, b), widths=[1, 3, 6, 12, 36])
        report = check(p, r)["units"][0]["series"]
        for key, err in zip(("first", "second"), (a, b)):
            totals = []
            for line in report:
                k = line["ticks"]
                total = sum(abs(sum(err[i : i + k])) for i in range(0, n, k))
                totals.append(total)
                assert line[key + "_w"] == float(Fraction(total, n))
                assert line[key + "_abs_wh"] == float(Fraction(total * 8, 3600))
                assert line[key + "_cancelled_wh"] == float(Fraction((totals[0] - total) * 8, 3600))
            assert totals == sorted(totals, reverse=True)


@pytest.mark.parametrize("bad", [None, True, "1", float("nan"), float("inf"), -1, 10**380])
def test_bad_meter_values(bad):
    p, r = case()
    r["segments"][0]["predictions"][1]["watts"][0] = bad
    with pytest.raises(ValueError):
        check(p, r)


@pytest.mark.parametrize(
    "widths", [[2, 4], [1, 3, 4], [1, 2, 2], [1], [1, True], [0, 1], [1, -2], [1, 0], []]
)
def test_blocks_are_nested(widths):
    with pytest.raises(ValueError):
        lock(case(widths=widths)[0])


def test_no_holes_overlap_or_duplicate_ids():
    p, r = case()
    stale = lock(p)["policy_pin"]
    p["period_s"] = 6
    with pytest.raises(ValueError):
        analyze(p, r, pin=stale)
    p["segments"].append(dict(unit="Room", start=3, count=10))
    with pytest.raises(ValueError):
        lock(p)
    p["segments"][1]["start"] = 4
    with pytest.raises(ValueError):
        check(p, r)
    p, r = case()
    r["segments"].append(r["segments"][0])
    with pytest.raises(ValueError):
        check(p, r)
    p, r = case()
    r["segments"][0]["predictions"][0]["method"] = "B"
    with pytest.raises(ValueError):
        check(p, r)
    p["methods"] = ["é", "e\u0301"]
    with pytest.raises(ValueError):
        lock(p)


@pytest.mark.parametrize("bad", ["test", "TEST", None, True])
def test_only_development(bad):
    p, r = case()
    r["partition"] = bad
    with pytest.raises(ValueError):
        check(p, r)


def test_summary_export_escapes_identifiers_and_omits_traces(tmp_path):
    p, r = case(segment("<script>bad()</script>", 0, [0, 1], [-1, 0]))
    a = check(p, r)
    for lang in ("zh", "en"):
        root = tmp_path / lang
        export(a, root, lang)
        text = (root / "energy.html").read_text("utf8")
        assert "<script>bad()</script>" not in text
        assert "&lt;script&gt;" in text and "target_w" not in text
        assert json.loads((root / "energy.json").read_bytes()) == a
        assert "target_w" not in json.dumps(a)
        with pytest.raises(FileExistsError):
            export(a, root, lang)
