"""Permanent synthetic tests for the two-component group audit."""

from copy import deepcopy
from fractions import Fraction
import json
from pathlib import Path
import random

import pytest

from paper2trial.cli import main
from paper2trial.cost_window import analyze, export
from paper2trial.populations import read

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "cost-window.json"


def example():
    return read(EXAMPLE)


def paired(differences):
    s = example()
    s["cases"] = s["cases"][: len(differences)]
    s["observations"] = s["observations"][: 2 * len(differences)]
    for i, (a, b) in enumerate(differences):
        x, y = s["observations"][2 * i : 2 * i + 2]
        x.update(base=max(0, -a), extra=max(0, -b))
        y.update(base=max(0, a), extra=max(0, b))
    return s


def test_winner_disappears_without_one_group():
    source = example()
    r = analyze(source)
    assert source == example()
    assert r["summary"]["gain"] == 0.5
    assert r["summary"]["minimum"] == pytest.approx(-1 / 3)
    assert (r["summary"]["wins"], r["summary"]["losses"]) == (2, 2)
    assert r["full"] == dict(lower="0", include_lower=True, upper="3", include_upper=False)
    assert r["robust"] is None and not r["summary"]["strict_at_ratio"]
    assert r["rows"][1]["group"] == "B" and r["rows"][1]["omitted_window"] is None
    source["ratio"] = 3
    assert analyze(source)["summary"]["gain"] == 0


def test_strict_endpoints_zero_unbounded_tie_and_decimal():
    r = analyze(paired([(-1, 3), (5, -2)]))
    assert r["robust"] == dict(lower="1/3", include_lower=False, upper="5/2", include_upper=False)
    assert r["summary"]["strict_at_ratio"]
    for data, lo, closed in [([(0, 2), (1, 0)], "0", False), ([(1, 0), (1, 1)], "0", True)]:
        assert analyze(paired(data))["robust"] == dict(
            lower=lo, include_lower=closed, upper=None, include_upper=False
        )
    tied = analyze(paired([(1, -1), (-1, 1)]))
    assert tied["full"] is None and tied["robust"] is None and tied["summary"]["ties"] == 2
    assert analyze(paired([(-0.3, 0.1), (0.1, 0)]))["robust"]["lower"] == "3"
    assert analyze(paired([(1, -2), (-1, 2), (3, 0)]))["robust"] is None
    assert analyze(paired([(1, -1), (-1, 1), (0, 0)]))["full"] is None
    assert analyze(paired([(0, -1), (0, -1)]))["robust"] is None


def test_groups_have_equal_weight_under_uneven_case_counts():
    s = paired([(8, 0), (2, 0), (-1, 0)])
    s["cases"][1]["group"] = "A"
    r = analyze(s)
    assert r["summary"]["groups"] == 2 and r["summary"]["gain"] == 2
    assert [v["gain"] for v in r["rows"]] == [5, -1]
    s["observations"].reverse()
    s["cases"].reverse()
    assert analyze(s)["rows"] == r["rows"]
    s["cases"][2]["group"] = s["cases"][1]["group"] = s["cases"][0]["group"]
    with pytest.raises(ValueError):
        analyze(s)


def contains(span, x):
    if span is None:
        return False
    left = Fraction(span["lower"])
    return (left < x or (left == x and span["include_lower"])) and (
        span["upper"] is None or x < Fraction(span["upper"])
    )


def test_compare_against_direct_recalculation_at_every_knot_and_in_between():
    randomizer = random.Random(71)
    for _ in range(75):
        rows = [(randomizer.randint(-5, 5), randomizer.randint(-5, 5)) for _ in range(4)]
        report = analyze(paired(rows))
        sets = [rows] + [rows[:i] + rows[i + 1 :] for i in range(len(rows))]
        knots = {Fraction(0)}
        for subset in sets:
            a, b = map(sum, zip(*subset))
            if b and -Fraction(a, b) > 0:
                knots.add(-Fraction(a, b))
        sorted_points = sorted(knots)
        points = knots | {max(knots) + 1} | {(x + y) / 2 for x, y in zip(sorted_points, sorted_points[1:])}
        for x in points:
            wins = [sum(a + b * x for a, b in subset) > 0 for subset in sets]
            assert contains(report["full"], x) == wins[0]
            assert contains(report["robust"], x) == all(wins)
            assert [contains(d["omitted_window"], x) for d in report["rows"]] == wins[1:]


@pytest.mark.parametrize(
    "k,v",
    [
        ("schema", True),
        ("ratio", -1),
        ("ratio", False),
        ("ratio", float("nan")),
        ("seed", False),
        ("extra", "idle"),
        ("reference", "adjusted"),
        ("cases", {}),
        ("observations", []),
    ],
)
def test_bad_spec(k, v):
    with pytest.raises(ValueError):
        analyze({**example(), k: v})


@pytest.mark.parametrize(
    "k,v",
    [
        ("support", "b" * 64),
        ("case", "other"),
        ("method", "alien"),
        ("method", "baseline"),
        ("budget", "changed"),
        ("test_read", 0),
        ("test_read", True),
        ("split", "test"),
        ("seed", 2),
        ("base", -1),
        ("extra", "0"),
        ("extra", float("inf")),
        ("extra", 1e102),
        ("unexpected", "x"),
    ],
)
def test_incomparable_or_malformed(k, v):
    s = example()
    s["observations"][0][k] = v
    with pytest.raises(ValueError):
        analyze(s)


def test_duplicate_missing_invalid_and_changed_reports(tmp_path):
    source = example()
    for change in ("duplicate", "missing", "support"):
        s = deepcopy(source)
        if change == "missing":
            s["observations"].pop()
        elif change == "duplicate":
            s["cases"].append(s["cases"][1])
        else:
            s["cases"][0]["support"] = ""
        with pytest.raises(ValueError):
            analyze(s)
    r = analyze(source)
    r["summary"]["gain"] = 0
    with pytest.raises(ValueError):
        export(r, tmp_path)
    assert not list(tmp_path.iterdir())


def test_cli(tmp_path, capsys):
    args = ["--lang", "zh", "cost-window", str(EXAMPLE), "--out", str(tmp_path)]
    assert main(args) == 0
    brief = json.loads(capsys.readouterr().out)
    saved = read(tmp_path / "cost-window.json")
    assert saved == analyze(example()) and brief["pin"] == saved["pin"]
    page = (tmp_path / "cost-window.html").read_text(encoding="utf8")
    assert "[0, 3)" in page and "∅" in page and "组内收益" in page
    assert main(args) == 2
    assert read(tmp_path / "cost-window.json") == saved


def test_html_escapes_untrusted_labels(tmp_path):
    s = example()
    s["question"] = "<b>abc</b>"
    s["cases"][0]["group"] = "<u>X</u>"
    export(analyze(s), tmp_path)
    html = (tmp_path / "cost-window.html").read_text(encoding="utf8")
    assert "<b>abc</b>" not in html and "<u>X</u>" not in html
    assert "&lt;u&gt;X" in html
