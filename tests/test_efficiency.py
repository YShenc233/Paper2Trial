from copy import deepcopy
import json
import pytest
from paper2trial import efficiency as e
from paper2trial.cli import main


def design():
    return dict(
        protocol="sample",
        device="gpu0",
        environment="v1",
        data="meter TRAIN only",
        split="train",
        scope="single_gpu",
        clock="serial sync, resident inputs, no transfer",
        precision="fp32",
        rounds=2,
        cells=[
            dict(
                model="<conv>",
                window=512,
                output="sequence",
                operations=[
                    dict(name="forward", batch=4, warmup=2, calls=20),
                    dict(name="update", batch=1, warmup=0, calls=1),
                ],
            )
        ],
    )


def sessions(plan):
    return dict(
        plan=plan["pin"],
        sessions=[
            dict(
                model="<conv>",
                window=512,
                round=r,
                device="gpu0",
                processes=[1, 1],
                start_ns=(r - 1) * 10**9,
                end_ns=r * 10**9,
                timings_ms=dict(forward=[r * i for i in range(1, 21)], update=[1.5 * r]),
            )
            for r in (1, 2)
        ],
        interference=[],
    )


@pytest.fixture
def pair():
    p = e.seal(design())
    return p, sessions(p)


def run(pair):
    p, r = pair
    original = deepcopy(r)
    out = e.audit(p, r, pin=p["pin"])
    assert r == original
    return out


def test_round_stats_and_boundaries(pair):
    q = run(pair)
    assert q["summary"] == dict(complete=1, planned=1, expected=2, received=2, flags={})
    a, b = q["cells"][0]["operations"]
    assert a["summary"]["median_ms"] == 15.75
    assert a["summary"]["median_p95_ms"] == 28.5
    assert a["summary"]["median_items_per_s"] == pytest.approx((4000 / 10.5 + 4000 / 21) / 2)
    assert b["summary"]["median_p95_ms"] is None
    assert b["summary"]["min_ms"] == 1.5 and b["summary"]["max_ms"] == 3


def test_complete_or_no_summary(pair):
    p, r = pair
    r["sessions"].pop()
    q = run(pair)
    x = q["cells"][0]
    assert x["valid"] == 1 and x["rounds"][1]["flags"] == ["missing"]
    assert all(s["summary"] is None for s in x["operations"])


def test_no_gpu_probes_on_shared_cpu():
    d = design()
    d.update(scope="shared_cpu", device="host")
    p = e.seal(d)
    r = sessions(p)
    for v in r["sessions"]:
        v["device"] = "host"
        del v["processes"]
    assert run((p, r))["summary"]["complete"] == 1


def test_overlap_rejects_both_contenders(pair):
    q = pair[1]["sessions"]
    q[-1]["start_ns"] -= 1
    r = run(pair)
    assert r["summary"]["flags"] == {"overlap": 2}
    assert r["cells"][0]["valid"] == 0
    assert all("scores" not in s for s in r["cells"][0]["rounds"])


def test_contaminated_long_interval_and_different_devices(pair):
    events = pair[1]["interference"]
    events.append(dict(start_ns=0, end_ns=4 * 10**9, device="gpu9"))
    assert run(pair)["summary"]["complete"] == 1
    events.append(dict(start_ns=1, end_ns=4 * 10**9, device="gpu0"))
    for left in [10, 40]:
        events.append(dict(start_ns=left, end_ns=left + 1, device="gpu0"))
    assert run(pair)["summary"]["flags"] == {"overlap": 2}


def test_repeated_cell_across_shapes(pair):
    d = design()
    d["cells"].append({**d["cells"][0], "window": 256})
    p = e.seal(d)
    obs = sessions(p)
    obs["sessions"][0]["processes"] = [1, 3, 1]
    q = run((p, obs))
    assert q["summary"]["flags"] == {"process_count": 1, "missing": 2}
    assert q["summary"]["complete"] == 0


@pytest.mark.parametrize(
    "field,value",
    [
        ("round", True),
        ("round", 0),
        ("round", 3),
        ("round", 2),
        ("device", "gpu2"),
        ("window", 2048),
        ("end_ns", 200),
        ("start_ns", -1),
        ("processes", [1]),
        ("processes", [1, True]),
        ("processes", []),
        ("timings_ms", {"update": [2]}),
        ("processes", 1),
        ("test_score", 0),
    ],
)
def test_bad_session(pair, field, value):
    pair[1]["sessions"][0][field] = value
    with pytest.raises(ValueError):
        run(pair)


@pytest.mark.parametrize("value", [0, -1, True, float("nan"), float("inf"), "1", None])
def test_bad_samples(pair, value):
    pair[1]["sessions"][0]["timings_ms"]["update"] = [value]
    with pytest.raises(ValueError):
        run(pair)


@pytest.mark.parametrize(
    "field,value",
    [
        ("scope", "mixed"),
        ("split", "test"),
        ("device", " "),
        ("precision", ""),
        ("rounds", True),
        ("rounds", 0),
        ("cells", []),
        ("cells", [dict()]),
        ("claim", "best"),
    ],
)
def test_bad_plan(field, value):
    spec = design()
    spec[field] = value
    with pytest.raises(ValueError):
        e.seal(spec)


def test_duplicate_op_and_cell():
    d = design()
    d["cells"].append(deepcopy(d["cells"][0]))
    with pytest.raises(ValueError, match="cell"):
        e.seal(d)
    v = d["cells"].pop()
    d["cells"][0]["operations"] += v["operations"]
    with pytest.raises(ValueError, match="operation"):
        e.seal(d)


def test_pin_and_record(pair):
    p, r = pair
    with pytest.raises(ValueError):
        e.audit(p, r, pin="another")
    r["plan"] = "different"
    with pytest.raises(ValueError):
        run(pair)
    r["plan"] = p["pin"]
    p["design"]["cells"][0]["output"] = "sum"
    with pytest.raises(ValueError):
        run(pair)


def test_export_and_cli(pair, tmp_path):
    p, r = pair
    inp = tmp_path / "input.json"
    inp.write_text(json.dumps(p["design"]))
    plan = tmp_path / "frozen"
    out = tmp_path / "answer"
    assert main(["efficiency", str(inp), "--out", str(plan)]) == 0
    args = ["--lang", "zh", "efficiency", str(plan / "plan.json"), "--out", str(out), "--pin", p["pin"]]
    assert main(args) == 2 and not out.exists()
    f = tmp_path / "raw.json"
    f.write_text(json.dumps(r))
    args += ["--observations", str(f)]
    assert main(args) == 0 and main(args) == 2
    assert json.loads((out / "efficiency.json").read_bytes()) == run(pair)
    html = (out / "efficiency.html").read_text("utf-8")
    assert "<conv>" not in html and "&lt;conv&gt;" in html and "中位" in html
    result = run(pair)
    result["summary"]["complete"] = 0
    with pytest.raises(ValueError):
        e.export(p, tmp_path / "forged", report=result)
    f.write_text('{"key":0,"key":1}')
    with pytest.raises(ValueError, match="Repeated"):
        e.read(f)


def test_malformed_duration_length_and_unexpected_fields(pair):
    t = pair[1]["sessions"][0]["timings_ms"]
    t["update"] = [1.0, 2.0]
    with pytest.raises(ValueError):
        run(pair)
    t["update"] = [1.0]
    t["score"] = [1.0]
    with pytest.raises(ValueError):
        run(pair)
