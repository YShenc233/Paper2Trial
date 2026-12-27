"""Independent enumeration and public composition contracts."""

from copy import deepcopy
from fractions import Fraction as F
from itertools import product
import json
from pathlib import Path
import subprocess
import sys

import pytest

from paper2trial.cli import main
from paper2trial.composition import analyze
from paper2trial.composition_report import export
from paper2trial.trials import digest

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "composition.json"


def example():
    return json.loads(EXAMPLE.read_bytes())


def row(unit, group, active, off, on):
    return dict(
        unit=unit,
        group=group,
        count=4,
        active=active,
        candidate=[max(-off, 0), max(-on, 0)],
        control=[max(off, 0), max(on, 0)],
    )


def test_hand_calculation_and_tie_certificate():
    spec = example()
    before = deepcopy(spec)
    r = analyze(spec)
    assert before == spec
    assert digest(spec) == r["input_sha256"]
    assert r.pop("pin") == digest(r)
    assert r["observed"] == 0.95
    assert r["standardized"] == dict(
        gain=0.25, budget=0.1, lower=0.25, upper=0.95, includes_tie=False, both_rankings=False
    )
    assert r["unrestricted"]["lower"] == -0.45
    assert r["unrestricted"]["upper"] == 0.95
    assert r["unrestricted"]["both_rankings"]
    assert F(r["tie_budget_exact"]) == F(19, 140)
    assert [F(x["tie_rate_exact"]) for x in r["rows"]] == [F(3, 7), F(4, 7)]
    assert [x["includes_tie"] for x in r["bounds"]] == [False] * 4 + [True] * 2


def test_exhaustive_allocations_with_unequal_weights_and_one_budget():
    spec = example()
    spec["rows"] = [
        row("A", "x", 1, 3, 1),
        row("A", "y", 3, -1, 4),
        row("B", "x", 3, 0, 2),
        row("C", "y", 1, -1, 2),
    ]
    spec["budgets"] = [0, 0.125, 0.25, 1]
    report = analyze(spec)
    original = [1, 3, 6, 2]
    weights = [4, 4, 8, 8]
    feasible = []
    for active in product(range(1, 4), range(1, 4), range(2, 7), range(2, 7)):
        a, b, c, d = active
        if a + c != 7 or b + d != 5:
            continue
        cost = sum(abs(x - y) for x, y in zip(active, original)) / 48
        gain = 0
        for x, w, pair in zip(active, weights, spec["rows"]):
            (c0, c1), (r0, r1) = pair["candidate"], pair["control"]
            gain += x * (r1 - c1) + (w - x) * (r0 - c0)
        feasible.append((cost, gain / 24))
    for point in report["bounds"]:
        values = [v for b, v in feasible if b <= point["budget"]]
        assert point["lower"] == min(values)
        assert point["upper"] == max(values)
    assert report["rows"][0]["weight"] == 1 / 6
    assert report["rows"][2]["weight"] == 1 / 3
    assert report["rows"][0]["common_rate"] == 7 / 12
    assert report["rows"][1]["common_rate"] == 5 / 12
    assert report["standardized"]["budget"] == 1 / 9


def test_symmetry_and_permutation():
    spec = example()
    spec["rows"].append(row("U3", "M", 2, -1, 3))
    r = analyze(spec)
    spec["rows"].reverse()
    s = analyze(spec)
    assert s["rows"] == r["rows"]
    assert s["bounds"] == r["bounds"]
    assert s["input_sha256"] != r["input_sha256"]
    for pair in spec["rows"]:
        pair["control"], pair["candidate"] = pair["candidate"], pair["control"]
    reverse = analyze(spec)
    assert r["observed"] == -reverse["observed"]
    assert r["tie_budget_exact"] == reverse["tie_budget_exact"]
    for a, b in zip(r["bounds"], reverse["bounds"]):
        assert (a["lower"], a["upper"]) == (-b["upper"], -b["lower"])


@pytest.mark.parametrize(
    "rows",
    [
        [row("a", "x", 1, 1, -1)],
        [row("a", "x", 1, 1, -1), row("b", "y", 3, 0, 2)],
        [row("a", "x", 1, 1, -1), row("b", "x", 1, 0, 2)],
        [row("a", "x", 1, 0, 2), row("b", "x", 3, 0, 2)],
    ],
)
def test_no_legal_or_useful_reallocation(rows):
    r = analyze(dict(example(), rows=rows))
    assert r["unrestricted"]["lower"] == r["unrestricted"]["upper"] == r["observed"]
    assert r["tie_budget"] is None and r["tie_budget_exact"] is None
    assert all(x["tie_rate"] is None for x in r["rows"])


def test_tie_only_at_endpoint_and_initial_tie():
    rows = [row("a", "x", 3, -1, 3), row("b", "x", 1, 0, 0)]
    r = analyze(dict(example(), rows=rows))
    assert r["tie_budget"] == 0.25
    assert r["unrestricted"]["includes_tie"]
    assert not r["unrestricted"]["both_rankings"]
    r = analyze(dict(example(), rows=[row("a", "x", 1, 0, 0)]))
    assert r["tie_budget"] == 0 and r["rows"][0]["tie_rate_exact"] == "1/4"
    assert not r["unrestricted"]["both_rankings"]


@pytest.mark.parametrize("bad", [[], [True], [0, -0.1], [1.1], [1, 0.1], [0, 0], [float("nan")], "a"])
def test_reject_invalid_budget(bad):
    with pytest.raises(ValueError):
        analyze(dict(example(), budgets=bad))


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("count", True),
        ("active", 0),
        ("active", 10),
        ("active", -1),
        ("unit", ""),
        ("group", " id"),
        ("candidate", ["1", 2]),
        ("candidate", [True, 2]),
        ("control", [1, -2]),
        ("control", [1, float("inf")]),
        ("control", [1]),
        ("extra", True),
    ],
)
def test_reject_invalid_rows(key, value):
    spec = example()
    spec["rows"][0][key] = value
    with pytest.raises(ValueError):
        analyze(spec)


def test_duplicate_normalized_keys_and_missing_support():
    spec = example()
    spec["rows"][0]["unit"] = "é"
    spec["rows"][1]["unit"] = "e\u0301"
    with pytest.raises(ValueError, match="Duplicate"):
        analyze(spec)
    with pytest.raises(ValueError):
        analyze(dict(example(), rows=[]))
    with pytest.raises(ValueError):
        analyze(dict(example(), control="Pulse"))


@pytest.mark.parametrize(("lang", "heading"), [("en", "Least mass to tie"), ("zh", "持平所需最小份额")])
def test_cli(tmp_path, capsys, lang, heading):
    assert main(["--lang", lang, "composition", str(EXAMPLE), "--out", str(tmp_path)]) == 0
    short = json.loads(capsys.readouterr().out)
    full = json.loads((tmp_path / "composition.json").read_bytes())
    assert short == {k: v for k, v in full.items() if k not in ("rows", "bounds")}
    assert heading in (tmp_path / "composition.html").read_text("utf8")


def test_escaped_html_and_repeated_keys(tmp_path, capsys):
    report = analyze(dict(example(), candidate="<script>unsafe</script>"))
    export(report, tmp_path)
    page = (tmp_path / "composition.html").read_text("utf8")
    assert "<script>unsafe" not in page and "&lt;script&gt;unsafe" in page
    bad = tmp_path / "spec.json"
    bad.write_text('{"rows":[],"rows":[]}', encoding="utf8")
    folder = tmp_path / "failed"
    assert main(["composition", str(bad), "--out", str(folder)]) == 2
    assert "Repeated" in capsys.readouterr().err
    assert not folder.exists()


def test_offline_imports_do_not_require_network_dependencies():
    code = """
import sys,json
sys.path.insert(0,sys.argv[1])
from paper2trial.composition import analyze
from paper2trial.composition_report import export
with open(sys.argv[2],encoding="utf8") as handle:
    assert analyze(json.load(handle))['tie_budget_exact']=='19/140'
assert "requests" not in sys.modules
"""
    subprocess.run(
        [sys.executable, "-I", "-B", "-S", "-c", code, str(EXAMPLE.parents[1] / "src"), str(EXAMPLE)],
        check=True,
    )
