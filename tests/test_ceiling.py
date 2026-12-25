"""Structural limits under pairing, integer input bounds and exact comparisons."""

from fractions import Fraction
import json
from pathlib import Path
import pytest
from paper2trial import ceiling, cli
from paper2trial.trials import digest


def contract():
    return json.loads((Path(__file__).resolve().parents[1] / "examples" / "ceiling.json").read_bytes())


def singleton(**values):
    data = contract()
    data["bounds"] = data["bounds"][:1]
    data["bounds"][0].update(values)
    data["cases"] = ["A"]
    data["targets"].update(wins=1, null_wins=0)
    return data


def test_closed_form_against_integer_extrema():
    checked = 0
    for lo in range(1, 9):
        for hi in range(lo, 12):
            for floor in range(hi + 1):
                for change in range(14):
                    raw = max(
                        Fraction(a - b, a)
                        for a in range(max(lo, floor), hi + 1)
                        for b in range(max(a - change, floor), a + 1)
                    )
                    assert ceiling._cap(max(lo, floor), hi, change, floor) == raw
                    checked += 1
    assert checked > 5000


def test_peak_inside_interval():
    s = ceiling.assess(singleton(baseline_lower=80, baseline_upper=120, change_upper=20, loss_floor=80))
    u = s["rows"][0]
    assert u["gain_cap"] == dict(numerator=1, denominator=5, percent=20)
    assert u["candidate_lower"] == 80


def test_cohort_before_rounding():
    data = contract()
    r = ceiling.assess(data)
    s = r["summary"]
    assert s["median_gain_cap"]["denominator"] == 199
    assert s["excluded"] == ["median_gain_bp", "null_wins"] and s["verdict"] == "ruled_out"
    assert s["wins_cap"] == 3 and s["null_wins_cap"] == 1
    assert r["rows"][0]["candidate_lower"] == r["rows"][0]["null_upper"] == 99
    data["bounds"].reverse()
    assert ceiling.assess(data) == r and ceiling.verify(r) == r


def test_even_median_is_mean_of_case_caps():
    data = contract()
    data["cases"].pop()
    data["bounds"].pop()
    s = ceiling.assess(data)["summary"]
    assert s["median_gain_cap"]["numerator"] == 499
    assert s["median_gain_cap"]["denominator"] == 39800


@pytest.mark.parametrize("gap,blocked", [(0, False), (-1, True), (1, False)])
def test_one_tick_near_threshold(gap, blocked):
    unit = 10**18
    d = singleton(
        baseline_upper=unit,
        baseline_lower=unit,
        change_upper=unit // 50 + gap,
        loss_floor=0,
        null_upper=None,
    )
    r = ceiling.assess(d)["summary"]
    assert bool(r["excluded"]) == blocked
    assert r["null_wins_cap"] is None
    assert r["median_gain_cap"]["percent"] == 2.0


def test_no_changes():
    d = singleton(loss_floor=0, change_upper=0, null_upper=101)
    r = ceiling.assess(d)["summary"]
    assert r["wins_cap"] == 0 and r["null_wins_cap"] == 1 and "wins" in r["excluded"]
    d["targets"].update(wins=0, median_gain_bp=0)
    assert ceiling.assess(d)["summary"]["verdict"] == "inconclusive"


@pytest.mark.parametrize(
    "patch",
    [
        dict(baseline_lower=0),
        dict(baseline_lower=101),
        dict(baseline_upper=2**63),
        dict(loss_floor=101),
        dict(loss_floor=-1),
        dict(change_upper=True),
        dict(change_upper=4.0),
        dict(null_upper=False),
        dict(unit="s\tmin"),
        dict(case="A "),
        dict(case="missing"),
        dict(raw=[]),
    ],
)
def test_bad_case(patch):
    with pytest.raises(ValueError):
        ceiling.assess(singleton(**patch))


@pytest.mark.parametrize(
    "patch",
    [
        dict(timing="tuned"),
        dict(split="test"),
        dict(protocol="short"),
        dict(cases=[]),
        dict(cases=["A", "B", "A"]),
        dict(cases=["A", "B", "unused"]),
        dict(cases=["A", "á", "a\u0301"]),
        dict(bounds=[]),
        dict(created=""),
        dict(justification=""),
    ],
)
def test_bad_cohort(patch):
    with pytest.raises(ValueError):
        ceiling.assess({**contract(), **patch})


@pytest.mark.parametrize(
    "patch",
    [
        dict(wins=-1),
        dict(wins=4),
        dict(null_wins=4),
        dict(median_gain_bp=10001),
        dict(median_gain_bp=False),
    ],
)
def test_bad_criteria(patch):
    d = contract()
    d["targets"].update(patch)
    with pytest.raises(ValueError):
        ceiling.assess(d)


def test_all_or_none():
    d = contract()
    d["bounds"][0]["null_upper"] = None
    with pytest.raises(ValueError):
        ceiling.assess(d)
    for x in d["bounds"]:
        x["null_upper"] = None
    with pytest.raises(ValueError):
        ceiling.assess(d)
    d["targets"]["null_wins"] = 0
    assert ceiling.assess(d)["summary"]["null_wins_cap"] is None
    d["bounds"][1]["case"] = "A"
    with pytest.raises(ValueError):
        ceiling.assess(d)


def test_cannot_launder_report(tmp_path):
    r = ceiling.assess(contract())
    r["summary"]["verdict"] = "inconclusive"
    r["pin"] = digest({k: v for k, v in r.items() if k != "pin"})
    with pytest.raises(ValueError):
        ceiling.export(r, tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("language", ["en", "zh"])
def test_cli(language, tmp_path, capsys):
    d = contract()
    d.update(timing="after", study="<script>oops</script>")
    p = tmp_path / "input.json"
    p.write_text(json.dumps(d), encoding="utf8")
    out = tmp_path / "new"
    args = ["--lang", language, "ceiling", str(p), "--out", str(out)]
    assert cli.main(args) == 0
    expected = json.loads(capsys.readouterr().out)
    r = json.loads((out / "ceiling.json").read_bytes())
    assert expected["pin"] == r["pin"] and r == ceiling.assess(d)
    html = (out / "ceiling.html").read_text("utf8")
    assert ("看过候选后" if language == "zh" else "Retrospective") in html
    assert "<script>oops" not in html and "&lt;script&gt;" in html
    assert cli.main(args) == 2
    p.write_text('{"x":1,"x":2}', encoding="utf8")
    args[-1] = str(tmp_path / "other")
    assert cli.main(args) == 2 and not Path(args[-1]).exists()
