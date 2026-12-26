"""Independent checks at every percentage point, missing support and evidence tampering."""

from copy import deepcopy
from fractions import Fraction
from itertools import product
from pathlib import Path
import json

import pytest
from paper2trial import cli, prevalence as p
from paper2trial.populations import read
from paper2trial.trials import digest


def example():
    return read(Path(__file__).parents[1] / "examples" / "prevalence.json")


def basic():
    d = example()
    d["cases"] = d["cases"][:1]
    return d


def test_known_crossings_and_equal_units():
    spec = example()
    old = deepcopy(spec)
    r = p.assess(spec)
    assert spec == old
    assert p.verify(r, spec, pin=r["pin"]) == r
    t = r["summary"]
    assert (t["wins"], t["units"], t["wins_with_event_loss"], t["range_reversal"]) == (3, 2, 1, 2)
    assert r["cases"][0]["break_even"] == dict(exact="1/10", prevalence=0.1, in_range=True)
    assert r["cases"][2]["break_even"]["exact"] == "1/11"
    assert r["cases"][0]["observed_gain"] == 0.009
    z = r["equal_unit"]
    assert z["background_gain"] == 0.00125 and z["event_gain"] == 0.0025
    assert z["observed_gain"] == pytest.approx(0.006765625)
    assert z["verdict"] == "win"
    spec["range_ppm"] = [0, 50000]
    out = p.assess(spec)
    assert out["summary"]["range_reversal"] == 0
    assert out["cases"][0]["break_even"]["in_range"] is False
    assert out["pin"] != r["pin"]
    with pytest.raises(ValueError):
        p.verify(r, spec, pin=r["pin"])


def test_signs_against_dense_integer_grid():
    d = basic()
    row = d["cases"][0]
    for a, b, low, high in product(range(-3, 4), range(-3, 4), (0, 13, 50), (50, 75, 100)):
        d["range_ppm"] = [low * 10000, high * 10000]
        for k, x in (("background", a), ("event", b)):
            row[k].update(reference=max(x, 0), candidate=max(-x, 0))
        r = p.assess(d)["cases"][0]
        gains = [(100 - i) * a + i * b for i in range(low, high + 1)]
        assert r["low_gain"] == gains[0] / 100 and r["high_gain"] == gains[-1] / 100
        v = r["verdict"]
        assert (v == "win") == (min(gains) > 0)
        assert (v == "loss") == (max(gains) < 0)
        assert (v == "tie") == (min(gains) == max(gains) == 0)
        assert (v == "touch") == (0 in (min(gains), max(gains)) and min(gains) != max(gains))
        assert (v == "reversal") == (min(gains) < 0 < max(gains))
        if r["break_even"] is not None:
            q = Fraction(r["break_even"]["exact"])
            assert (1 - q) * a + q * b == 0 and 0 <= q <= 1


def test_exact_decimal_tie_and_reversal():
    d = basic()
    r = d["cases"][0]
    r["event"] = dict(count=1, candidate=0.3, reference=0.2)
    r["background"] = dict(count=1, candidate=0.1, reference=0.2)
    d["range_ppm"] = [500000, 500000]
    z = p.assess(d)
    assert z["cases"][0]["observed_gain"] == 0 and z["summary"]["wins"] == 0
    assert z["cases"][0]["verdict"] == "tie"
    d["range_ppm"] = [500000, 500001]
    assert p.assess(d)["cases"][0]["verdict"] == "touch"


@pytest.mark.parametrize("missing,valid", [("event", 0), ("background", 1000000)])
def test_unsupported_strata_cannot_drop_units(missing, valid):
    d = example()
    d["cases"][0][missing] = dict(count=0, reference=None, candidate=None)
    z = p.assess(d)
    assert z["cases"][0]["observed_gain"] is not None
    assert z["summary"]["range_unsupported"] == 1
    assert z["equal_unit"]["verdict"] == "unsupported"
    d["range_ppm"] = [valid, valid]
    z = p.assess(d)
    assert z["summary"]["range_unsupported"] == 0
    assert z["equal_unit"]["verdict"] != "unsupported"
    assert z["cases"][0]["break_even"] is None


@pytest.mark.parametrize(
    "k,value",
    [
        ("split", "TEST"),
        ("split", "test"),
        ("cases", []),
        ("study", " "),
        ("range_ppm", [-1, 1]),
        ("range_ppm", [0, 1000001]),
        ("range_ppm", [10, 1]),
        ("range_ppm", [0.0, 1]),
        ("range_ppm", [True, 1]),
        ("range_ppm", [2]),
        ("extra", "unknown"),
    ],
)
def test_reject_protocol_changes(k, value):
    d = basic()
    d[k] = value
    with pytest.raises(ValueError):
        p.assess(d)


@pytest.mark.parametrize(
    "k,value",
    [
        ("reference", None),
        ("candidate", float("nan")),
        ("reference", -1),
        ("candidate", float("inf")),
        ("candidate", "0.1"),
        ("reference", True),
        ("count", False),
        ("count", 0.8),
        ("count", 0),
        ("count", -3),
        ("count", 2**64),
        ("test_loss", 4),
        ("reference", 10**200),
    ],
)
def test_unusable_evidence(k, value):
    d = basic()
    d["cases"][0]["event"][k] = value
    with pytest.raises(ValueError):
        p.assess(d)


def test_reject_empty_support_and_duplicates():
    d = basic()
    row = d["cases"][0]
    row["background"] = row["event"] = dict(count=0, reference=None, candidate=None)
    with pytest.raises(ValueError):
        p.assess(d)
    d = example()
    d["cases"][0]["case"] = "é"
    d["cases"][1]["case"] = "e\u0301"
    with pytest.raises(ValueError):
        p.assess(d)


def test_pin_and_evidence_recomputation(tmp_path):
    spec = basic()
    r = p.assess(spec)
    r["cases"][0]["event_gain"] = 0.0
    r["pin"] = digest({k: v for k, v in r.items() if k != "pin"})
    with pytest.raises(ValueError):
        p.export(r, tmp_path, spec=spec, pin=r["pin"])
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("lang", ["en", "zh"])
def test_cli(lang, tmp_path, capsys):
    spec = example()
    spec["event"] = "<script>bad()</script>"
    spec["cases"][2]["case"] = "<img src=x>"
    spec["cases"][1]["event"] = dict(count=0, reference=None, candidate=None)
    src = tmp_path / "input.json"
    src.write_text(json.dumps(spec), encoding="utf8")
    dst = tmp_path / "out"
    argv = ["--lang", lang, "prevalence", str(src), "--out", str(dst)]
    assert cli.main(argv) == 0
    r = read(dst / "prevalence.json")
    assert r == p.assess(spec) and json.loads(capsys.readouterr().out)["pin"] == r["pin"]
    html = (dst / "prevalence.html").read_text(encoding="utf8")
    assert '<input id="mix" type="range"' in html and "EVENT_VALUE" not in html
    assert "<img src=x>" not in html and "<script>bad()" not in html
    assert ("假设事件占比" if lang == "zh" else "Scenario event rate") in html
    assert cli.main(argv) == 2
    src.write_text('{"a":0,"a":1}', encoding="utf8")
    assert cli.main(argv) == 2
