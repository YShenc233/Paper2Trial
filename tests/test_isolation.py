from copy import deepcopy
import json

import pytest
from paper2trial import isolation as audit
from paper2trial.aliases import compare_modules
from paper2trial.cli import main


def design():
    return dict(
        protocol="locked",
        device="card",
        environment="synchronized step",
        split="train",
        data="fixed batches",
        seed=1,
        warmup=4,
        steps=16,
        initial_scope="two slopes",
        trace_scope="outputs + losses",
        cells=[dict(model="example", window=8, width=2)],
    )


def inputs():
    plan = audit.seal(design())
    rows = []
    for i, (phase, rank, start, end) in enumerate(
        [("before", 0, 0, 10), ("shared", 0, 10, 23), ("shared", 1, 12, 25), ("after", 0, 25, 45)]
    ):
        rows.append(
            dict(
                model="example",
                window=8,
                phase=phase,
                rank=rank,
                process=f"p{i}",
                device="card",
                seed=1,
                warmup=4,
                steps=16,
                data_sha="a" * 64,
                initial_sha="b" * 64,
                trace_sha="c" * 64,
                final_sha="d" * 64,
                start_ns=start,
                end_ns=end,
            )
        )
    return plan, dict(plan=plan["pin"], sessions=rows, interference=[])


def report(change=lambda x: None):
    p, d = inputs()
    change(d["sessions"])
    return audit.audit(p, d, pin=p["pin"])


def test_ratio_and_binding():
    result = report(lambda rows: rows.reverse())
    assert result["summary"] == dict(planned=1, complete=1, sessions=4, reused_processes=0)
    x = result["cells"][0]
    assert x["ratio"] == 2 and x["overlap_ns"] == 11 and x["shared_span_ns"] == 15
    assert x["serial_ns"] == [10, 20] and x["exact"]["trace"]["matches_last"] == 2
    p, d = inputs()
    with pytest.raises(ValueError):
        audit.audit(p, d, pin="bad")
    p["design"]["data"] = "other"
    with pytest.raises(ValueError):
        audit.audit(p, d, pin=p["pin"])


@pytest.mark.parametrize(
    "key,value",
    [
        ("split", "test"),
        ("seed", True),
        ("steps", 0),
        ("warmup", -1),
        ("trace_scope", " "),
        ("initial_scope", None),
        ("cells", []),
        ("extra", 3),
    ],
)
def test_bad_design(key, value):
    with pytest.raises(ValueError):
        audit.seal({**design(), key: value})


@pytest.mark.parametrize(
    "key,value",
    [
        ("phase", "other"),
        ("rank", 2),
        ("start_ns", 23),
        ("end_ns", 9),
        ("steps", 15),
        ("seed", True),
        ("warmup", 3),
        ("device", "elsewhere"),
        ("data_sha", "xx"),
        ("model", "extra"),
        ("process", ""),
        ("trace_sha", "a" * 63),
        ("window", 8.0),
    ],
)
def test_invalid(key, value):
    with pytest.raises(ValueError):
        report(lambda x: x[1].update({key: value}))


@pytest.mark.parametrize(
    "index,delta,flag",
    [
        (1, dict(process="p0"), "reused_process"),
        (1, dict(start_ns=9), "bad_bracket"),
        (3, dict(start_ns=24), "bad_bracket"),
        (2, dict(start_ns=23), "no_common_overlap"),
        (0, dict(initial_sha="e" * 64), "initial_drift"),
        (1, dict(data_sha="f" * 64), "data_drift"),
        (3, dict(trace_sha="1" * 64), "serial_trace_drift"),
        (3, dict(final_sha="a" * 64), "serial_final_drift"),
        (2, dict(trace_sha="0" * 64), "shared_trace_differs_from_first"),
        (1, dict(final_sha="a" * 64), "shared_final_differs_from_first"),
    ],
)
def test_withhold(index, delta, flag):
    x = report(lambda s: s[index].update(delta))["cells"][0]
    assert flag in x["flags"] and x["ratio"] is None


def test_missing_and_duplicate():
    assert report(lambda s: s.clear())["cells"][0]["flags"] == ["incomplete"]
    assert report(lambda s: s.pop(2))["cells"][0]["ratio"] is None
    with pytest.raises(ValueError):
        report(lambda s: s.append(dict(s[0])))
    spec = design()
    spec["cells"] *= 2
    with pytest.raises(ValueError):
        audit.seal(spec)


def test_cross_cell_reuse():
    p, d = inputs()
    x = design()
    x["cells"].append(dict(model="another", window=8, width=2))
    p = audit.seal(x)
    d["plan"] = p["pin"]
    d["sessions"] += [
        dict(s, model="another", start_ns=s["start_ns"] + 45, end_ns=s["end_ns"] + 45)
        for s in d["sessions"]
    ]
    r = audit.audit(p, d, pin=p["pin"])
    assert r["summary"]["reused_processes"] == 4
    assert all(y["flags"] == ["reused_process"] for y in r["cells"])
    for s in d["sessions"][4:]:
        s.update(process=s["process"] + "b", start_ns=s["start_ns"] - 1, end_ns=s["end_ns"] - 1)
    assert all(y["flags"] == ["interference"] for y in audit.audit(p, d, pin=p["pin"])["cells"])


def test_interference():
    p, d = inputs()
    d["interference"] = [
        dict(device="card", start_ns=45, end_ns=60),
        dict(device="other", start_ns=5, end_ns=65),
    ]
    assert audit.audit(p, d, pin=p["pin"])["summary"]["complete"] == 1
    d["interference"][0]["start_ns"] = 44
    assert audit.audit(p, d, pin=p["pin"])["summary"]["complete"] == 0


def test_cli(tmp_path):
    p, d = inputs()
    spec = tmp_path / "design.json"
    obs = tmp_path / "obs.json"
    spec.write_text(json.dumps(design()))
    obs.write_text(json.dumps(d))
    a, b = tmp_path / "a", tmp_path / "b"
    assert main(["isolation", str(spec), "--out", str(a)]) == 0
    assert audit.read(a / "plan.json") == p
    args = ["--lang", "zh", "isolation", str(a / "plan.json"), "--out", str(b), "--observations", str(obs)]
    assert main(args) == 2
    assert main(args + ["--pin", p["pin"]]) == 0
    assert audit.read(b / "isolation.json") == report()
    assert "重叠" in (b / "isolation.html").read_text(encoding="utf8")
    with pytest.raises(ValueError):
        audit.export(p, b)
    bad = deepcopy(report())
    bad["summary"]["complete"] = 0
    with pytest.raises(ValueError):
        audit.export(p, tmp_path / "bad", report=bad)
    spec.write_text('{"a":1,"a":1}')
    assert main(["isolation", str(spec), "--out", str(a)]) == 2


class Fake:
    def __init__(self, address, device="cpu"):
        self.address = address
        self.device = device

    def untyped_storage(self):
        return self

    def nbytes(self):
        return 8

    def data_ptr(self):
        return self.address


class Model:
    def __init__(self, p, b):
        self.p, self.b = p, b

    def named_parameters(self):
        return [("weight", self.p)]

    def named_buffers(self):
        return [("state", self.b)]


def test_same_object_and_buffer_alias():
    p = Fake(1)
    first = Model(p, Fake(2))
    second = Model(p, Fake(2))
    result = compare_modules(first, second)
    assert [x["reason"] for x in result["shared"]] == ["same_tensor", "shared_storage"]
    assert result["opaque"] == []
    assert not compare_modules(first, Model(Fake(1, "cuda"), Fake(3)))["shared"]
    with pytest.raises(ValueError):
        compare_modules(first, first)


def test_opaque_storage():
    a = object()
    result = compare_modules(Model(a, Fake(0)), Model(a, Fake(0)))
    assert len(result["opaque"]) == 4
    assert len(result["shared"]) == 1 and result["shared"][0]["reason"] == "same_tensor"
