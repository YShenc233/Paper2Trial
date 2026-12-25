"""Permanent tests of full inclusion and grouping, including malformed schedules."""

from copy import deepcopy
from itertools import permutations
import json
import math
from statistics import mean

import pytest

from paper2trial import exposure
from paper2trial.cli import main


def population():
    return [
        dict(split="train", sample=name, group="AB"[i >= 3], value=2 * i, activity=int(i == 4))
        for i, name in enumerate("abcde")
    ]


def trace(arms):
    return [
        dict(arm=key, epoch=e, sample=x)
        for key, runs in arms.items()
        for e, order in enumerate(runs, start=1)
        for x in order
    ]


def check(arms, *, epochs=1, batch=2, tail=1):
    return exposure.audit(population(), trace(arms), batch_size=batch, epochs=epochs, tail_steps=tail)


def test_composition_order_and_tail_separately():
    arms = {"old": ["abcde"], "within": ["badce"], "batch": ["cdabe"], "fresh": ["eadcb"]}
    result = check(arms)
    assert result["group_shares"] == {"A": 0.6, "B": 0.4}
    assert result["final_size"] == 1 and result["final_to_full_ratio"] == 2
    assert result["value"] == 4 and result["activity"] == 0.2
    a, b, c, d = [result["details"][key][0] for key in arms]
    assert len({x["order_sha"] for x in [a, b, c, d]}) == 4
    assert a["batch_order_sha"] == b["batch_order_sha"] != c["batch_order_sha"]
    assert a["partition_sha"] == b["partition_sha"] == c["partition_sha"] != d["partition_sha"]
    assert a["final_batch_sha"] == b["final_batch_sha"] == c["final_batch_sha"] != d["final_batch_sha"]
    assert a["tail_top"] == "B" and a["tail_tv"] == pytest.approx(0.6)
    assert a["step_mean"] == pytest.approx(14 / 3)
    assert a["step_activity"] == pytest.approx(1 / 3)
    assert a["step_tv"] == pytest.approx(0.1)
    assert a["empty_steps"] == 2


def test_all_small_orders_against_direct_weights():
    runs = ["".join(a) for a in permutations("abcde")]
    for size in range(1, 7):
        steps = math.ceil(5 / size)
        x = check({"all": runs}, epochs=len(runs), batch=size, tail=steps)
        assert x["arms"][0]["unique_orders"] == 120 and x["arms"][0]["single_group_tails"] == 0
        if steps == 1:
            assert x["final_to_full_ratio"] is None
        for order, entry in zip(runs, x["details"]["all"], strict=True):
            batches = [order[i : i + size] for i in range(0, 5, size)]
            frac = mean(sum(s in "de" for s in b) / len(b) for b in batches)
            assert entry["step_group_shares"]["B"] == pytest.approx(frac)
            assert entry["step_tv"] == pytest.approx(abs(frac - 0.4))
            assert entry["tail_tv"] == pytest.approx(0.0)
            assert entry["tail_mean"] == pytest.approx(entry["step_mean"])


def test_replay_and_tampering():
    p = population()
    t = trace({"z": ["abcde", "edcba"], "a": ["abcde", "abcde"]})
    kw = dict(epochs=2, batch_size=2, arms=["z", "a"])
    result = exposure.audit(p, t, **kw)
    pin = result["pin"]
    assert exposure.verify(result, p[::-1], t, pin=pin)
    assert result["arms"][0]["unique_orders"] == 1
    assert result["arms"][1]["unique_final_batches"] == 2
    for changed in (t[::-1], t[:-1], t[10:], t[:5] + t[10:] + t[5:10], [t[1], t[0]] + t[2:]):
        with pytest.raises(ValueError):
            exposure.verify(result, p, changed, pin=pin)
    with pytest.raises(ValueError):
        exposure.verify(result, p, t, pin="0" * 64)
    copy = deepcopy(result)
    copy["details"]["a"][0]["empty_steps"] = 0
    with pytest.raises(ValueError):
        exposure.verify(copy, p, t, pin=pin)


@pytest.mark.parametrize("bad", ["", "abcd", "abcda", "abcdx", "abcdeq"])
def test_incomplete_or_duplicate(bad):
    with pytest.raises(ValueError):
        check({"a": [bad]})


@pytest.mark.parametrize(
    "field,value",
    [
        ("split", "valid"),
        ("split", "test"),
        ("id", 1),
        ("group", ""),
        ("sample", "b"),
        ("activity", 1.01),
        ("activity", True),
        ("activity", float("nan")),
        ("value", "inf"),
        ("value", 10**170),
    ],
)
def test_invalid_population(field, value):
    p = population()
    p[0][field] = value
    with pytest.raises(ValueError):
        exposure.audit(p, trace({"arm": ["abcde"]}), epochs=1, batch_size=3)


@pytest.mark.parametrize(
    "kw",
    [
        {"arms": ["a", "b"]},
        {"arms": ["a", "a"]},
        {"arms": "a"},
        {"batch_size": 0},
        {"epochs": False},
        {"tail_steps": 4},
        {"tail_steps": 0},
        {"batch_size": 2.5},
    ],
)
def test_invalid_declarations(kw):
    with pytest.raises(ValueError):
        exposure.audit(population(), trace({"a": ["abcde"]}), **({"epochs": 1, "batch_size": 2} | kw))


def test_cli_export_and_invalid_header(tmp_path, capsys):
    p = tmp_path / "pool.csv"
    t = tmp_path / "steps.csv"
    p.write_text(
        "split,sample,group,value,activity\ntrain,x,<b>,7,0\ntrain,y,z,9,1\n", encoding="utf-8-sig"
    )
    t.write_text("arm,epoch,sample\n<q>,1,x\n<q>,1,y\n", encoding="utf8")
    for lang in ("zh", "en"):
        dst = tmp_path / lang
        argv = [
            "--lang",
            lang,
            "exposure",
            str(p),
            str(t),
            "--out",
            str(dst),
            "--arm",
            "<q>",
            "--epochs",
            "1",
            "--batch-size",
            "2",
        ]
        assert main(argv) == 0
        result = json.loads(capsys.readouterr().out)
        assert result["arms"] == 1 and result["final_size"] == 2
        assert result["pin"] == json.loads((dst / "exposure.json").read_bytes())["pin"]
        html = (dst / "exposure.html").read_text(encoding="utf8")
        assert (
            "&lt;q&gt;" in html
            and "&lt;b&gt;" in html
            and ("末批" if lang == "zh" else "Final size") in html
        )
        assert main(argv) == 2
    t.write_text("arm,epoch,sample,sample\na,1,x,x\n")
    with pytest.raises(ValueError):
        exposure.audit_files(p, t, batch_size=2, epochs=1)
