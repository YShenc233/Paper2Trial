"""Enumerate all small fixed-quota samples as an independent oracle."""

from collections import Counter
from copy import deepcopy
from itertools import combinations, product
import json

import pytest

from paper2trial import support
from paper2trial.cli import main


def group(values, k):
    return dict(counts=[list(v) for v in sorted(Counter(values).items())], draw=k)


def make(left=(0, 1, 2), right=(0, 1), k=2, h=1, p=2, n=2):
    return dict(
        split="train",
        population_id="audio/demo",
        capacity=2,
        positive=p,
        negative=n,
        designs=[
            dict(name="quota", strata=[group(left, k), group(right, h)]),
            dict(name="uniform", strata=[group(left + right, k + h)]),
        ],
    )


@pytest.mark.parametrize(("na", "nb"), [(1, 2), (2, 2), (3, 2)])
def test_every_assignment(na, nb):
    """No independence assumptions about observations within a unit."""
    for raw in product(range(3), repeat=na + nb):
        first, second = raw[:na], raw[na:]
        for k, h in product(range(na + 1), range(nb + 1)):
            if not k + h:
                continue
            p, n = (k + 1, h + 1)
            options = make(first, second, k, h, p, n)
            result = support.audit(options)["designs"][0]
            rows = [a + b for a in combinations(first, k) for b in combinations(second, h)]
            totals = list(map(sum, rows))
            expect = {
                "no_activity": sum(y == 0 for y in totals),
                "positive_short": sum(y < p for y in totals),
                "negative_short": sum(2 * (k + h) - y < n for y in totals),
                "unsupported": sum(y < p or 2 * (k + h) - y < n for y in totals),
            }
            for key, count in expect.items():
                row = result[key]
                assert row["value"] == count / len(rows)
                assert row["impossible"] == (count == 0)
                assert row["certain"] == (count == len(rows))
            assert result["expected_active"] == pytest.approx(
                sum(v > 0 for s in rows for v in s) / len(rows)
            )
            assert result["expected_positives"] == pytest.approx(sum(totals) / len(rows))
            assert result["supported"]["value"] == pytest.approx(1 - result["unsupported"]["value"])


def test_large_design_reports_underflow_separately():
    data = make(p=1, n=0)
    data["designs"] = [dict(name="rare", strata=[dict(draw=4096, counts=[[0, 4096], [1, 4096]])])]
    r = support.audit(data)["designs"][0]
    assert r["unsupported"]["value"] == 0
    assert not r["unsupported"]["impossible"]
    assert r["unsupported"]["log10"] < -2000
    assert r["negative_short"]["impossible"] and not r["supported"]["certain"]


@pytest.mark.parametrize(
    "key,value",
    [
        ("split", "test"),
        ("split", "valid"),
        ("capacity", 0),
        ("capacity", True),
        ("positive", 0.5),
        ("negative", 129),
        ("population_id", ""),
        ("extra", 0),
        ("designs", []),
        ("designs", True),
    ],
)
def test_reject_schema(key, value):
    with pytest.raises(ValueError):
        support.audit(dict(make(), **{key: value}))


@pytest.mark.parametrize(
    "counts,k",
    [
        ([[0, 2], [0, 1]], 1),
        ([[3, 4]], 2),
        ([[0, 4]], 5),
        ([[0, 1]], False),
        ([[1, 0]], 0),
        ([[1, 1, 1]], 1),
        ([[1, 4.5]], 1),
        ([[0, 10_000_001]], 1),
        ([[0, 8]], 1),
        ([[1, 1]], 0),
    ],
)
def test_reject_strata(counts, k):
    v = make()
    v["designs"][0]["strata"][0] = dict(counts=counts, draw=k)
    with pytest.raises(ValueError):
        support.audit(v)


def test_equal_budget_and_fingerprint_required():
    v = make()
    v["designs"][0]["strata"][0]["draw"] = 1
    with pytest.raises(ValueError, match="equal"):
        support.audit(v)
    v = make()
    v["designs"][0]["name"] = "uniform"
    with pytest.raises(ValueError):
        support.audit(v)
    spec = make()
    result = support.audit(spec)
    assert support.verify(result, spec, pin=result["pin"]) == result
    changed = deepcopy(result)
    changed["designs"][0]["expected_active"] += 1
    with pytest.raises(ValueError):
        support.verify(changed, spec, pin=result["pin"])
    with pytest.raises(ValueError):
        support.verify(result, spec, pin="untrusted")
    spec["positive"] = 3
    with pytest.raises(ValueError):
        support.verify(result, spec, pin=result["pin"])


def test_cli_preserves_output(tmp_path):
    design = tmp_path / "inputs.json"
    target = tmp_path / "export"
    v = make(k=0, h=1, p=0, n=1)
    v["designs"][0]["name"] = "<img onerror=alert(1)>"
    design.write_text(json.dumps(v), encoding="utf8")
    args = ["--lang", "zh", "support", str(design), "--out", str(target)]
    assert main(args) == 0
    report = json.loads((target / "support.json").read_bytes())
    assert report["designs"][0]["zero_inclusion"] == 3
    body = (target / "support.html").read_text(encoding="utf8")
    assert "无正例" in body and "&lt;img" in body and "<img onerror" not in body
    assert main(args) == 2
