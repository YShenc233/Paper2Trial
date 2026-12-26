"""Theoretical counts against every legal starting time in small calendars."""

from copy import deepcopy
import json
import random

import pytest
from paper2trial import cli, continuity as c
from paper2trial.trials import digest


def basic():
    return dict(
        study="Audit",
        split="DEVELOPMENT",
        width=4,
        phase=0,
        cases=[
            dict(
                case="House A",
                periods=[
                    dict(period="first", start=0, stop=10, minimum=1),
                    dict(period="later", start=12, stop=20, minimum=1),
                ],
                channels=[
                    dict(channel="x", available=[[0, 20]]),
                    dict(channel="y", available=[[0, 2], [2, 4], [13, 17]]),
                ],
            )
        ],
    )


def test_offset_conflict():
    r = c.assess(basic())
    a = r["cases"][0]
    assert r["summary"]["common_offsets"] == 0
    assert a["verdict"] == "no_common_offset" and a["feasible_offsets"] == 0
    assert [v["meets"] for v in a["periods"]] == [True, False]
    assert all(v["best_shared_grid"] == 1 and v["feasible_offsets"] == 1 for v in a["periods"])


def test_all_verdicts_with_gaps():
    d = basic()
    for name, intervals in [
        ("B", [[1, 5], [13, 17]]),
        ("C", [[0, 4], [12, 16]]),
        ("D", [[0, 3], [4, 7], [8, 11], [12, 15], [16, 19]]),
    ]:
        z = deepcopy(d["cases"][0])
        z["case"] = name
        z["channels"][1]["available"] = intervals
        d["cases"].append(z)
    r = c.assess(d)
    assert r["summary"] == dict(
        cases=4, common_offsets=0, fixed=1, insufficient_disjoint=1, no_common_offset=1, fixed_shortfall=1
    )
    assert r["cases"][-1]["periods"][0]["complete"] == 8
    assert r["cases"][-1]["periods"][0]["longest"] == 3
    d["cases"] = d["cases"][1:3]
    assert all(a["feasible_offsets"] == 1 for a in c.assess(d)["cases"])
    assert c.assess(d)["summary"]["common_offsets"] == 0


def test_sweep_against_every_start():
    rng = random.Random(265)
    for _ in range(1750):
        w = rng.randint(1, 12)
        mod = rng.randrange(w)
        k = rng.randint(1, 5)
        masks = [[rng.random() < rng.random() ** 0.15 for _ in range(52)] for _ in range(2)]
        d = basic()
        d.update(width=w, phase=mod)
        case = d["cases"][0]
        case["periods"] = [dict(period="full", start=1, stop=50, minimum=k)]
        for mask, v in zip(masks, case["channels"]):
            v["available"] = [[i, i + 1] for i, b in enumerate(mask) if b]
        truth = [all(x) for x in zip(*masks)]
        starts = [a for a in range(1, 51 - w) if all(truth[a : a + w])]
        counts = [sum(t % w == j for t in starts) for j in range(w)]
        last = 0
        free = 0
        for a in starts:
            if a >= last:
                free += 1
                last = a + w
        report = c.assess(d)
        z = report["cases"][0]["periods"][0]
        assert z["complete"] == sum(truth[1:50])
        assert z["feasible_offsets"] == sum(v >= k for v in counts) == report["summary"]["common_offsets"]
        assert z["sliding"] == len(starts)
        assert z["disjoint"] == free and z["best_shared_grid"] == max(counts)
        assert z["fixed"] == counts[mod] and z["meets"] == (counts[mod] >= k)


def test_huge_and_empty():
    size = 2**61 + 1
    row, cells = c._count([(2, size + 4)], size, size - 1, 1)
    assert row["sliding"] == 3 and row["fixed"] == 0 and cells == [(2, 5)]
    spec = basic()
    spec["cases"][0]["channels"][0]["available"] = []
    assert c.assess(spec)["summary"]["insufficient_disjoint"] == 1


@pytest.mark.parametrize(
    "field,value",
    [
        ("width", 0),
        ("phase", 4),
        ("phase", -1),
        ("phase", False),
        ("width", 4.0),
        ("cases", []),
        ("split", "TEST"),
        ("study", "b\nc"),
        ("labels", []),
    ],
)
def test_bad_metadata(field, value):
    with pytest.raises(ValueError):
        c.assess({**basic(), field: value})


@pytest.mark.parametrize(
    "runs",
    [
        [[0, 0]],
        [[2, 1]],
        [[2, 3], [1, 2]],
        [[0, 2], [1, 3]],
        [[1, 2, 7]],
        [[1.0, 2]],
        [[0, True]],
        None,
        "raw",
    ],
)
def test_bad_intervals(runs):
    d = basic()
    d["cases"][0]["channels"][0]["available"] = runs
    with pytest.raises(ValueError):
        c.assess(d)


@pytest.mark.parametrize("bad", ["case", "channel", "period", "overlap", "zero", "missing", "labels"])
def test_bad_cases(bad):
    d = basic()
    a = d["cases"][0]
    if bad == "case":
        d["cases"].append(a)
    elif bad == "channel":
        a["channels"][1]["channel"] = "x"
    elif bad == "period":
        a["periods"][0]["period"] = "later"
    elif bad == "overlap":
        a["periods"][1]["start"] = 9
    elif bad == "zero":
        a["periods"][0]["minimum"] = 0
    elif bad == "missing":
        a["channels"] = []
    else:
        a["channels"][0]["values"] = [1]
    with pytest.raises(ValueError):
        c.assess(d)


def test_recompute_from_availability(tmp_path):
    d = basic()
    r = c.assess(d)
    assert c.verify(r, d, pin=r["pin"]) == r
    with pytest.raises(ValueError):
        c.verify(r, d, pin="wrong")
    r["summary"]["fixed"] = 1
    r["pin"] = digest({k: v for k, v in r.items() if k != "pin"})
    with pytest.raises(ValueError):
        c.export(r, tmp_path, spec=d, pin=r["pin"])
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("language", ["en", "zh"])
def test_cli(tmp_path, capsys, language):
    d = basic()
    d["study"] = "<script>bad</script>"
    src = tmp_path / "input.json"
    src.write_text(json.dumps(d), encoding="utf8")
    path = tmp_path / "out"
    argv = ["--lang", language, "continuity", str(src), "--out", str(path)]
    assert cli.main(argv) == 0
    r = json.loads((path / "continuity.json").read_bytes())
    assert r == c.assess(d) and r["pin"] == json.loads(capsys.readouterr().out)["pin"]
    html = (path / "continuity.html").read_text(encoding="utf8")
    assert ("无统一偏移" if language == "zh" else "no common offset") in html
    assert "<script>bad" not in html and "<script>bad" in r["study"]
    assert "available" not in r["cases"][0] and "channels" in r["cases"][0]
    assert cli.main(argv) == 2
    src.write_text('{"p":1,"p":2}', encoding="utf8")
    assert cli.main(argv) == 2
