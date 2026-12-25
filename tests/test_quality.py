import json
from itertools import product
import math

import pytest

from paper2trial.cli import main
from paper2trial.quality import audit_draw, plateaus, sample_file, signal_file


def run(before, after, excluded=()):
    return audit_draw(before, after, excluded, split="train")


def test_sampling_turnover_and_support():
    report = run({"a": 1, "b": 2, "c": 1}, {"b": 2, "d": 2, "e": 0}, {"a"})
    assert report["removed"] == report["displaced"] == report["shared"] == 1
    assert report["new"] == 2 and report["jaccard"] == 0.2
    assert report["before"]["effective_count"] == pytest.approx(16 / 6)
    assert report["after"]["nonzero"] == 2
    assert report["removed_mass"] == report["displaced_mass"] == 0.25
    assert report["common_mass"] == report["total_variation"] == 0.5


def test_zeros_keep_ids_and_normalization_is_scale_invariant():
    a = {"a": 1, "b": 1}
    x = run(a, {"a": 0, "b": 1})
    assert x["same_ids"] and x["total_variation"] == 0.5 and x["removed"] == 0
    assert run(a, {"a": 17, "b": 17})["common_mass"] == 1
    assert run(a, {"x": 1})["total_variation"] == 1


@pytest.mark.parametrize("bad", [{}, {"x": -1}, {"x": 0}, {"x": math.nan}, {"a": True}, {"x": math.inf}])
def test_invalid_draw(bad):
    with pytest.raises(ValueError):
        run(bad, {"a": 1})


def test_excluded_or_exposed():
    with pytest.raises(ValueError):
        run({"a": 1}, {"a": 1}, ["a"])
    with pytest.raises(ValueError):
        audit_draw({"a": 1}, {"a": 1}, [], split="valid")


def detect(rows, **kw):
    params = dict(step=2, duration=4, floor=1, split="train")
    return list(plateaus(rows, **{**params, **kw}))


def test_edges_gaps_constant_zero_and_exact_duration():
    assert detect([(2, 7), (4, 7), (8, 7), (10, 7)]) == [
        dict(start=2, stop=6, value=7, bins=2),
        dict(start=8, stop=12, value=7, bins=2),
    ]
    assert detect([(2, 0), (4, 0)]) == []
    assert detect([(2, 0), (4, 0)], floor=0)[0]["value"] == 0
    assert not detect([])
    assert detect([(0, 1), (2, 1)], duration=5) == []


def test_exhaustive_binary_grid():
    for n in range(1, 8):
        for seq in product((0, 1), repeat=n):
            expected = {i for k in range(n - 1) if seq[k] and seq[k + 1] for i in (k, k + 1)}
            got = detect([(2 * k, v) for k, v in enumerate(seq)])
            assert {x // 2 for r in got for x in range(r["start"], r["stop"], 2)} == expected


@pytest.mark.parametrize(
    "bad", [[(2, 1), (3, 1)], [(4, 1), (2, 1)], [(2, 1), (5, 1)], [(3, math.nan)], [None]]
)
def test_plateaus_invalid(bad):
    with pytest.raises(ValueError):
        detect(bad)
    with pytest.raises(ValueError):
        detect([], split="test")


def test_files_and_cli(tmp_path):
    p = tmp_path / "samples.csv"
    header = "split,series,tick,before,after,eligible\n"
    lines = "train,a,1,1,,0\ntrain,a,2,1,1,1\ntrain,b,1,,1,1\ntrain,b,2,0,0,1\n"
    p.write_text(header + lines)
    assert sample_file(p)["shared"] == 2
    assert main(["--lang", "zh", "sampling", str(p), "--out", str(tmp_path / "draw")]) == 0
    assert "仍有资格" in (tmp_path / "draw" / "sampling.md").read_text(encoding="utf8")
    for x in (
        header + lines * 2,
        header + lines.replace("train", "valid"),
        header + lines.replace(",0\n", ",x\n"),
    ):
        p.write_text(x)
        with pytest.raises(ValueError):
            sample_file(p)
    p.write_text("series,split,tick,value\nA,train,0,2\nA,train,2,2\nB,train,4,2\n")
    args = [
        "plateaus",
        str(p),
        "--step",
        "2",
        "--duration",
        "4",
        "--floor",
        "2",
        "--out",
        str(tmp_path / "raw"),
    ]
    assert main(args) == 0
    assert main(args) == 2
    assert json.loads((tmp_path / "raw" / "plateaus.json").read_text(encoding="utf8"))["flagged_bins"] == 2
    with p.open("a") as f:
        f.write("A,train,4,2\n")
    with pytest.raises(ValueError):
        signal_file(p, 2, 4, 2)
