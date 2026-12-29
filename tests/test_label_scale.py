"""Synthetic audit of a closed band at two time scales."""

from copy import deepcopy
from fractions import Fraction
import itertools
import json
from pathlib import Path

import pytest

from paper2trial import label_scale as labels
from paper2trial.cli import main

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
POLICY = EXAMPLES / "label-policy.json"
VALID = EXAMPLES / "label-valid.json"
PIN = "9e0838e19b1d09f5c1d7b67d5cfc3803b72cf83fbe73ecabf64fda53d592fed7"


def case(rows, width=4, band=(40, 120)):
    plan = dict(
        period_s=10,
        block_ticks=width,
        band_w=list(band),
        segments=[dict(unit="A", start=i * 8, count=len(r)) for i, r in enumerate(rows)],
    )
    data = dict(
        partition="valid", segments=[dict(unit="A", start=i * 8, target_w=r) for i, r in enumerate(rows)]
    )
    return plan, data


def run(plan, data):
    return labels.analyze(plan, data, pin=labels.lock(plan)["policy_pin"])


def test_anchor_example_and_missing_denominators():
    plan = json.loads(POLICY.read_bytes())
    data = json.loads(VALID.read_bytes())
    before = deepcopy(data)
    r = labels.analyze(plan, data, pin=PIN)
    assert data == before
    a, b = r["units"]
    assert (a["both"], a["any_only"], a["mean_only"], a["neither"]) == (1, 1, 1, 1)
    assert (a["full"], a["missing_blocks"], a["tail_ticks"]) == (4, 1, 1)
    assert a["planned_blocks"] == 5 and a["block_coverage"] == 4 / 5
    assert r["summary"]["planned_blocks"] == 6 and r["summary"]["block_coverage"] == 5 / 6
    assert a["full_wh"] == pytest.approx(740 / 360)
    assert a["mean_in_wh"] == pytest.approx(640 / 360)
    assert a["energy_fraction"] == pytest.approx(640 / 740)
    assert a["below"] == 2 and a["above"] == 0
    assert b["energy_fraction"] is None and b["full"] == 1
    assert r["summary"]["disagreements"] == 2
    assert r["summary"]["equal_unit_disagreement"] == 0.25
    assert r["summary"]["equal_unit_energy_fraction"] is None
    assert r["summary"]["units_with_energy"] == 1


def test_coverage_can_explain_a_smaller_disagreement():
    complete, partial = [run(*case([[v, 40, 80, 80]], width=2))["units"][0] for v in (0, None)]
    assert (complete["disagreement"], complete["block_coverage"]) == (0.5, 1)
    assert (partial["disagreement"], partial["block_coverage"]) == (0, 0.5)
    short = run(*case([[0], [20]], width=2))
    assert short["units"][0]["block_coverage"] is short["summary"]["block_coverage"] is None
    p, d = case([[0], [160]], width=2)
    p["segments"][1]["start"] = d["segments"][1]["start"] = 1
    assert run(p, d)["summary"]["planned_blocks"] == 0
    coarse = run(*case([[0, 160]], width=2))["units"][0]
    assert coarse["mean_only"] == coarse["energy_fraction"] == 1


def test_exhaustive_and_rounding():
    rows = list(map(list, itertools.product([None, 0, 40, 80, 120, 140], repeat=3)))
    stats = run(*case(rows, width=3))["units"][0]
    good = [v for v in rows if None not in v]
    counts = [0, 0, 0, 0]
    for block in good:
        avg = Fraction(sum(block), 3)
        counts[2 * int(any(40 <= x <= 120 for x in block)) + int(40 <= avg <= 120)] += 1
    assert [stats[k] for k in ("neither", "mean_only", "any_only", "both")] == counts
    assert stats["missing_blocks"] == len(rows) - len(good)
    # Float addition rounds the sum down, falsely placing this mean on the upper endpoint.
    q = run(*case([[1.0, 1.0000000000000002]], width=2, band=(0, 1)))["units"][0]
    assert q["above"] == 1 and q["any_only"] == 1


def test_segment_resets_and_nulls():
    r = run(*case([[40, 40], [40, 40], [40, None, 40, 40], [None]]))
    a = r["units"][0]
    assert (a["full"], a["missing_blocks"], a["tail_ticks"], a["missing_ticks"]) == (0, 1, 5, 2)
    assert a["disagreement"] is a["energy_fraction"] is None
    assert r["summary"]["equal_unit_disagreement"] is None
    assert r["summary"]["units_with_blocks"] == 0
    q = run(*case([[40, 120, 40, 120]]))["units"][0]
    assert q["both"] == 1 and q["mean_in_wh"] == q["full_wh"]


@pytest.mark.parametrize("value", [True, -1, "0", {}, float("inf"), float("nan")])
def test_malformed_readings_even_in_unused_tail(value):
    with pytest.raises(ValueError):
        run(*case([[None, value]]))


@pytest.mark.parametrize(
    "key,value",
    [
        ("block_ticks", True),
        ("block_ticks", 0),
        ("period_s", 0),
        ("band_w", [120, 40]),
        ("band_w", [40]),
        ("band_w", [40, False]),
        ("band_w", [-1, 0]),
        ("segments", []),
    ],
)
def test_bad_plan(key, value):
    p, _ = case([[1]])
    p[key] = value
    with pytest.raises(ValueError):
        labels.lock(p)


def test_support_is_frozen():
    p, d = case([[1, 2, 3, 4], [3, 2, 1, 0]])
    pin = labels.lock(p)["policy_pin"]
    with pytest.raises(ValueError):
        labels.analyze(p | {"period_s": 1}, d, pin=pin)
    with pytest.raises(ValueError):
        run(p, d | {"partition": "test"})
    with pytest.raises(ValueError):
        run(p, d | {"segments": d["segments"][:1]})
    with pytest.raises(ValueError):
        run(p, d | {"segments": d["segments"] * 2})
    with pytest.raises(ValueError):
        run(p, d | {"extra": True})
    bad = deepcopy(d)
    bad["segments"][0]["target_w"].append(None)
    with pytest.raises(ValueError):
        run(p, bad)
    p["segments"][1]["start"] = 3
    with pytest.raises(ValueError):
        labels.lock(p)


@pytest.mark.parametrize(("lang", "label"), [("en", "Coarse only"), ("zh", "仅均值")])
def test_cli_and_html(tmp_path, capsys, lang, label):
    assert main(["label-lock", str(POLICY)]) == 0
    assert json.loads(capsys.readouterr().out)["policy_pin"] == PIN
    out = tmp_path / "out"
    args = ["--lang", lang, "label-scale", str(POLICY), str(VALID), "--pin", PIN, "--out", str(out)]
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["full_blocks"] == 5
    assert label in (out / "labels.html").read_text(encoding="utf8")
    assert json.loads((out / "labels.json").read_bytes())["pin"] == PIN
    assert main(args) == 2
    source = tmp_path / "not-read.json"
    assert main(["label-scale", str(POLICY), str(source), "--pin", "stale", "--out", str(out)]) == 2
    assert "policy pin" in capsys.readouterr().err


def test_html_escapes_units(tmp_path):
    p, d = case([[22] * 4])
    p["segments"][0]["unit"] = d["segments"][0]["unit"] = "<script>oops</script>"
    result = run(p, d)
    labels.export(result, tmp_path / "html", "en")
    page = (tmp_path / "html/labels.html").read_text(encoding="utf-8")
    assert "<script>oops" not in page and "&lt;script&gt;oops" in page
