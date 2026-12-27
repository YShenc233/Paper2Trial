"""Synthetic hand calculations and rejection cases for paired quota contrasts."""

from copy import deepcopy
from fractions import Fraction
import json

import pytest

from paper2trial.quota_contrast import compare
from paper2trial.quota_replay import freeze
from paper2trial.trials import digest


def plans(first_scores=(4, 3, 2, 1), second_scores=(2, 4, 1, 3), *, direction="min",
          regions=("G", "G", "G", "G"), slots=None):
    slots = slots or {"G": 2}
    design = dict(
        schema=1, question="Which fixed policy is better?", metric="error", direction=direction,
        seed=17, strata=[dict(id=tag, slots=k) for tag, k in slots.items()],
        units=[dict(id=key, stratum=tag, priority=score)
               for key, tag, score in zip("abcd", regions, first_scores)],
    )
    first = freeze(design)
    design["question"] = "Does the alternative improve the same outcome?"
    for row, score in zip(design["units"], second_scores):
        row["priority"] = score
    return first, freeze(design)


def panel(first, second, pairs=None):
    pairs = pairs or {"a": (10, 4), "b": (5, 3), "c": None, "d": None}
    rows = []
    for unit in first["design"]["units"]:
        key = unit["id"]
        pair = pairs[key]
        rows.append(dict(id=key, base=pair[0] if pair else None,
                         extended=pair[1] if pair else None,
                         base_support=digest(key) if pair else None,
                         extended_support=digest(key) if pair else None))
    return dict(schema=1, split="valid", first_pin=first["pin"], second_pin=second["pin"], rows=rows)


def test_hand_calculation_fixed_deletions_and_bound():
    first, second = plans()
    data = panel(first, second)
    originals = deepcopy((first, second, data))
    result = compare(first, second, data, bound=2)
    s = result["summary"]
    # First selects a,b; second selects b,d. Known contributions are 6 and 0.
    assert (s["units"], s["observed"], s["missing"], s["slots"]) == (4, 2, 2, 2)
    assert (s["observed_total"], s["observed_mean"]) == (6, 3)
    assert (s["leave_one_low"], s["leave_one_high"]) == (0, 6)
    assert s["missing_mass"] == 1
    assert (s["full_mean_low"], s["full_mean_high"]) == (1, 2)
    assert s["tie_bound"] == dict(status="finite", value=6.0, exact="6")
    assert s["identification"] == "bounded"
    assert result["rows"][2]["contribution"] is None
    assert (first, second, data) == originals
    json.dumps(result, allow_nan=False)
    assert result["pin"] == digest({k: v for k, v in result.items() if k != "pin"})


def test_unbounded_missing_and_exact_tipping_threshold():
    a, b = plans()
    p = panel(a, b)
    s = compare(a, b, p)["summary"]
    assert s["identification"] == "unknown" and s["full_mean_low"] is None
    assert s["full_mean_high"] is None
    assert compare(a, b, p, bound=6)["summary"]["exact"]["full_mean_low"] == "0"
    assert compare(a, b, p, bound=7)["summary"]["full_mean_low"] < 0
    assert compare(a, b, p, bound=0)["summary"]["full_mean_low"] == 1.5


def test_opposite_missing_deltas_do_not_cancel_uncertainty():
    a, b = plans(second_scores=(1, 2, 3, 4))
    p = panel(a, b, {"a": (10, 4), "b": None, "c": None, "d": (2, 2)})
    s = compare(a, b, p, bound=3)["summary"]
    # Missing b and c have +1 and -1 deltas. Their gains can be -3 and +3.
    assert s["missing_mass"] == 2
    assert (s["full_mean_low"], s["full_mean_high"]) == (0, 3)
    assert s["tie_bound"]["exact"] == "3"


def test_fully_missing_stratum_is_retained_without_imputation():
    a, b = plans(second_scores=(1, 2, 3, 4), regions=("X", "X", "Y", "Y"),
                 slots={"X": 1, "Y": 1})
    result = compare(a, b, panel(a, b), bound=2)
    x, y = result["strata"]
    assert x["observed_total"] == 4
    assert y["units"] == 2 and y["observed"] == 0 and y["slots"] == 1
    assert y["observed_total"] is None and y["observed_mean"] is None
    assert y["leave_one_low"] is None
    assert y["missing_mass"] == 2
    assert (y["full_mean_low"], y["full_mean_high"]) == (-2, 2)
    assert y["tie_bound"]["status"] == "already_tied"


def test_missing_zero_delta_is_identified_without_bound():
    a, b = plans(second_scores=(1, 4, 2, 3))
    p = panel(a, b, {"a": (10, 4), "b": (5, 3), "c": None, "d": (7, 4)})
    s = compare(a, b, p)["summary"]
    assert s["missing_mass"] == 0 and s["identification"] == "identified"
    assert s["full_mean_low"] == s["full_mean_high"] == 0.75
    assert s["tie_bound"] == dict(status="impossible", value=None, exact=None)


def test_maximization_reverses_contributions_and_range():
    a, b = plans(direction="max")
    s = compare(a, b, panel(a, b), bound=2)["summary"]
    assert (s["observed_total"], s["observed_mean"]) == (-6, -3)
    assert (s["leave_one_low"], s["leave_one_high"]) == (-6, 0)
    assert (s["full_mean_low"], s["full_mean_high"]) == (-2, -1)
    assert s["tie_bound"]["exact"] == "6"


def test_exact_decimal_tie_and_one_observed_unit():
    a, b = plans(second_scores=(1, 2, 3, 4))
    p = panel(a, b, {"a": (0.3, 0.1), "b": (0, 0), "c": (0.2, 0), "d": (0, 0)})
    s = compare(a, b, p)["summary"]
    assert s["exact"]["observed_total"] == "0"
    assert s["tie_bound"] == dict(status="already_tied", value=0.0, exact="0")
    p = panel(a, b, {"a": (1, 0), "b": None, "c": None, "d": None})
    s = compare(a, b, p)["summary"]
    assert s["observed"] == 1 and s["observed_mean"] == 1
    assert s["leave_one_low"] is None and s["leave_one_high"] is None


def test_ties_and_missing_priorities_preserve_rational_probabilities():
    a, b = plans(first_scores=(None, 1, 1, 0), second_scores=(1, 1, 1, 1))
    result = compare(a, b, panel(a, b))
    rates = [row["exact"]["first_probability"] for row in result["rows"]]
    assert rates == ["1/2", "3/4", "3/4", "0"]
    assert sum(map(Fraction, rates)) == 2
    assert result["summary"]["exact"]["observed_total"] == "1/2"


def test_identical_policies_and_order_invariant_panel_digest():
    a, b = plans(second_scores=(4, 3, 2, 1))
    data = panel(a, b)
    result = compare(a, b, data)
    assert result["summary"]["full_mean_low"] == result["summary"]["full_mean_high"] == 0
    assert result["summary"]["tie_bound"]["status"] == "already_tied"
    data["rows"].reverse()
    assert compare(a, b, data) == result


@pytest.mark.parametrize("field", ["metric", "direction", "seed", "strata", "units", "membership"])
def test_refrozen_incompatible_plans_rejected(field):
    a, b = plans(regions=("X", "X", "Y", "Y"), slots={"X": 1, "Y": 1})
    d = deepcopy(b["design"])
    if field == "metric":
        d[field] = "other"
    elif field == "direction":
        d[field] = "max"
    elif field == "seed":
        d[field] += 1
    elif field == "strata":
        # Same total cost still fails when regional quotas differ.
        d[field][0]["slots"], d[field][1]["slots"] = 0, 2
    elif field == "units":
        d[field][0]["id"] = "new"
    else:
        d["units"][0]["stratum"], d["units"][2]["stratum"] = "Y", "X"
    b = freeze(d)
    with pytest.raises(ValueError):
        compare(a, b, panel(a, b))


@pytest.mark.parametrize("field", ["pin", "rate", "priority", "schema", "bool_schema"])
def test_tampered_plan_rejected(field):
    a, b = plans()
    p = panel(a, b)
    if field == "pin":
        b["pin"] = "0" * 64
    elif field == "rate":
        b["rates"][0]["probability"] = "1/3"
    elif field == "priority":
        b["design"]["units"][0]["priority"] = 99
    else:
        b["design"]["schema"] = True if field == "bool_schema" else 2
    with pytest.raises(ValueError):
        compare(a, b, p)


@pytest.mark.parametrize("bad", [-1, True, False, float("nan"), float("inf"), "2", {}, 1e101])
def test_invalid_bounds_rejected(bad):
    a, b = plans()
    with pytest.raises(ValueError):
        compare(a, b, panel(a, b), bound=bad)


@pytest.mark.parametrize("change", ["first_pin", "second_pin", "support", "missing_unit", "extra_unit",
                                    "duplicate", "partial", "test", "schema", "bool_schema", "extra",
                                    "nan", "bool", "all_missing"])
def test_panel_contract_rejected(change):
    a, b = plans()
    p = panel(a, b)
    if change in ("first_pin", "second_pin"):
        p[change] = "0" * 64
    elif change == "support":
        p["rows"][0]["extended_support"] = "f" * 64
    elif change == "missing_unit":
        p["rows"].pop()
    elif change == "extra_unit":
        p["rows"].append(dict(p["rows"][0], id="new"))
    elif change == "duplicate":
        p["rows"].append(p["rows"][0])
    elif change == "partial":
        p["rows"][0]["extended"] = None
    elif change == "test":
        p["split"] = "test"
    elif change in ("schema", "bool_schema"):
        p["schema"] = True if change == "bool_schema" else 2
    elif change == "extra":
        p["unbound"] = 0
    elif change in ("nan", "bool"):
        p["rows"][0]["base"] = float("nan") if change == "nan" else True
    else:
        for row in p["rows"]:
            for key in ("base", "extended", "base_support", "extended_support"):
                row[key] = None
    with pytest.raises(ValueError):
        compare(a, b, p)


def test_changed_data_or_assumption_changes_report_pin():
    a, b = plans()
    p = panel(a, b)
    initial = compare(a, b, p)
    assert compare(a, b, p, bound=0)["pin"] != initial["pin"]
    p["rows"][0]["extended"] += 1
    changed = compare(a, b, p)
    assert changed["panel_sha"] != initial["panel_sha"] and changed["pin"] != initial["pin"]
