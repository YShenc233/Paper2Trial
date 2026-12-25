"""Use literal feasible allocations and every valid upper set as independent oracles."""

from copy import deepcopy
from fractions import Fraction
from itertools import product
import json
import random
import pytest

from paper2trial import ordinal
from paper2trial.cli import main
from paper2trial.trials import digest


def spec(sizes=(8, 7, 9, 10), budget=14, order="adjacent", finite=True):
    return dict(
        schema=1,
        budget=budget,
        order=order,
        finite=finite,
        strata=[dict(name="stratum " + str(i), size=n, lower=2, upper=n) for i, n in enumerate(sizes)],
    )


def literal(specification):
    rows = specification["strata"]
    sizes = [x["size"] for x in rows]
    n = len(sizes)
    radius = {"unknown": n, "ranked": 0, "adjacent": 1}[specification["order"]]
    sets = []
    for bits in product(range(2), repeat=n):
        if not any(bits) or any(
            a > b and j - i > radius for i, a in enumerate(bits) for j, b in enumerate(bits)
        ):
            continue
        sets.append([i for i, a in enumerate(bits) if a])
    best = None
    winners = []
    k = specification["budget"]
    for choice in product(*(range(x["lower"], x["upper"] + 1) for x in rows)):
        if sum(choice) != k:
            continue
        costs = [Fraction(q * q, c) - (q if specification["finite"] else 0) for q, c in zip(sizes, choice)]
        value = max(k * sum(costs[i] for i in ids) / sum(sizes[i] for i in ids) ** 2 for ids in sets)
        if best is None or value < best:
            best = value
            winners = []
        if value == best:
            winners.append(choice)
    return best, winners


@pytest.mark.parametrize("order", ["unknown", "ranked", "adjacent"])
@pytest.mark.parametrize("finite", [True, False])
def test_enumerate_integer_oracle(order, finite):
    rng = random.Random(1395)
    for i in range(36):
        sizes = [rng.randint(2, 7) for _ in range(1 + i % 5)]
        p = spec(sizes, order=order, finite=finite)
        for row in p["strata"]:
            row["lower"] = rng.randint(1, row["size"])
            row["upper"] = rng.randint(row["lower"], row["size"])
        p["budget"] = rng.randint(
            sum(x["lower"] for x in p["strata"]), sum(x["upper"] for x in p["strata"])
        )
        best, choices = literal(p)
        out = ordinal.design(p)
        assert ordinal.verify(p, out)
        assert Fraction(*out["fraction"]) == best
        assert tuple(t["sample"] for t in out["allocation"]) in choices


def test_tolerance_and_finite_correction():
    p = spec([100] * 4, 16)
    a = ordinal.design(dict(p, order="ranked"))
    b = ordinal.design(p)
    c = ordinal.design(dict(p, order="unknown"))
    assert a["normalized_bound"] < b["normalized_bound"] < c["normalized_bound"]
    assert [x["sample"] for x in b["allocation"]] == [2, 2, 6, 6]
    assert a["normalized_bound"] < ordinal.design(dict(p, order="ranked", finite=False))["normalized_bound"]
    assert ordinal.worst(p, [2, 2, 3, 9])[0] > Fraction(*b["fraction"])
    assert ordinal.worst(p, [2, 2, 3, 9])[1] == ["stratum 2"]
    assert ordinal.design(spec([4, 5, 8], 17))["fraction"] == [0, 1]


def test_saturation_and_ties():
    p = spec([18] * 8, 16)
    for order in ("unknown", "adjacent", "ranked"):
        out = ordinal.design(dict(p, order=order))
        assert [t["sample"] for t in out["allocation"]] == [2] * 8
    p = spec([100, 120], 9)
    assert ordinal.design(p)["fraction"] == ordinal.design(dict(p, order="unknown"))["fraction"]


def test_exact_multiple_uncertain_strata():
    p = spec([10**8 + 73, 10**8 + 27, 10**8 + 11, 10**8 + 31], 12)
    for row in p["strata"]:
        row["upper"] = 8
    out = ordinal.design(p)
    assert Fraction(*out["fraction"]) == literal(p)[0]


@pytest.mark.parametrize(
    "fault",
    [
        "size",
        "upper",
        "order",
        "budget",
        "small",
        "large",
        "zero",
        "empty",
        "schema",
        "finite",
        "name",
        "extra",
    ],
)
def test_reject_invalid(fault):
    p = spec()
    v = p["strata"][0]
    if fault == "size":
        v["size"] = True
    if fault == "upper":
        v["upper"] = v["size"] + 1
    if fault == "order":
        p["order"] = "shuffled"
    if fault == "budget":
        p["budget"] = 10.1
    if fault == "small":
        p["budget"] = 7
    if fault == "large":
        p["budget"] = 35
    if fault == "zero":
        v["lower"] = 0
    if fault == "empty":
        p["strata"] = []
    if fault == "schema":
        p["schema"] = True
    if fault == "finite":
        p["finite"] = 1
    if fault == "name":
        v["name"] = p["strata"][1]["name"]
    if fault == "extra":
        v["outcome"] = 1
    with pytest.raises(ValueError):
        ordinal.design(p)


def test_reject_wrong_count_and_forged_witness():
    p = spec()
    for x in ([1, 5, 4, 4], [4] * 4, [True, 5, 4, 4], [7, 7], None):
        with pytest.raises(ValueError):
            ordinal.worst(p, x)
    real = ordinal.design(p)
    for fault in ("witness", "fraction", "ratio", "name", "pin", "swap"):
        r = deepcopy(real)
        if fault == "witness":
            r["witness"] = []
        if fault == "fraction":
            r["fraction"] = [0, 1]
        if fault == "ratio":
            r["normalized_bound"] += 1
        if fault == "name":
            r["allocation"][0]["name"] = "renamed"
        if fault == "swap":
            sample = [6, 2, 3, 3]
            for x, c in zip(r["allocation"], sample):
                x["sample"] = c
            value, r["witness"] = ordinal.worst(p, sample)
            r["fraction"] = [value.numerator, value.denominator]
        r.pop("pin")
        r["pin"] = "changed" if fault == "pin" else digest(r)
        with pytest.raises(ValueError):
            ordinal.verify(p, r)


def test_cli(tmp_path):
    p = spec()
    p["strata"][1]["name"] = "<script>alert(123)</script>"
    f = tmp_path / "bounds.json"
    f.write_text(json.dumps(p), encoding="utf8")
    for lang in ["en", "zh"]:
        root = tmp_path / lang
        assert main(["--lang", lang, "ordinal", str(f), "--out", str(root)]) == 0
        assert ordinal.verify(p, json.loads((root / "ordinal.json").read_bytes()))
        html = (root / "ordinal.html").read_text(encoding="utf8")
        assert p["strata"][1]["name"] not in html
    f.write_text('{"schema":1,"schema":1}', encoding="utf8")
    assert main(["ordinal", str(f), "--out", str(tmp_path / "fail")]) == 2
    assert not (tmp_path / "fail").exists()
