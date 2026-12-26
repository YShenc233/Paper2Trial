"""Chronology is about label availability, including delivery latency."""

from copy import deepcopy
import json
from pathlib import Path
from random import Random

import pytest

from paper2trial.chronology import audit_chronology
from paper2trial.cli import main


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "chronology.json"


def row(name="A", group="G", receipt=3, cutoff=4):
    return {"id": name, "group": group, "available_at": receipt, "predict_at": cutoff}


def payload(*rows):
    return {"version": 1, "series": list(rows)}


def test_example_via_cli(capsys):
    assert main(["chronology", str(EXAMPLE)]) == 0
    captured = capsys.readouterr()
    assert not captured.err
    result = json.loads(captured.out)
    assert result["possible_edges"] == 10
    assert result["excluded_edges"] == 2
    assert result["n_groups"] == 2
    assert result["n_series"] == 4
    first, second, third, fourth = result["targets"]
    assert first["allowed"] == second["allowed"] == ["h1", "h2"]
    assert first["excluded"] == second["excluded"] == ["h3"]
    assert first["latest_available"] == 19
    assert third["allowed"] == ["h1", "h2", "h3"]
    assert fourth["allowed"] == ["x1"]
    assert third["excluded"] == fourth["excluded"] == []


def test_duplicate_json_keys_cannot_hide_a_late_arrival(tmp_path, capsys):
    source = tmp_path / "in.json"
    source.write_text(
        '{"version":1,"series":[{"id":"a","group":"a","available_at":6,"available_at":2,"predict_at":3}]}',
        encoding="utf8",
    )
    assert main(["chronology", str(source)]) == 2
    result = capsys.readouterr()
    assert "ValueError" in result.err and not result.out


@pytest.mark.parametrize(
    "bad",
    [
        None,
        [],
        {},
        {"series": [], "version": True},
        {"series": [row()], "version": 1.0},
        {"series": [row()], "version": 2},
        {"series": (row(),), "version": 1},
        dict(payload(row()), scope="guess"),
        payload(),
        payload(None),
        payload({}),
        payload(row(), row()),
        payload(row(), row(group="other")),
        payload(dict(row(), period=10)),
        payload(row("h3", receipt=5, cutoff=4)),
        payload(*(row(str(i)) for i in range(1001))),
    ],
)
def test_reject_ambiguous_declarations(bad):
    with pytest.raises(ValueError):
        audit_chronology(bad)


@pytest.mark.parametrize("field", ["id", "group"])
@pytest.mark.parametrize(
    "bad", [False, 1, None, "", " a", "x\n", ".a", "_bad", "a/b", "a:b", "x" * 121, "α"]
)
def test_identifiers(field, bad):
    with pytest.raises(ValueError):
        audit_chronology(payload(dict(row(), **{field: bad})))


@pytest.mark.parametrize("field", ["available_at", "predict_at"])
@pytest.mark.parametrize("bad", [False, True, -1, 1.0, 2**63, None, "2", {}, float("nan"), float("inf")])
def test_timestamps(field, bad):
    with pytest.raises(ValueError):
        audit_chronology(payload(dict(row(), **{field: bad})))


def test_order_invariance_and_reference_enumeration():
    r = Random(372)
    for n in range(1, 38):
        series = []
        for i in range(n):
            t = r.randrange(7)
            series.append(row(str(i), str(r.randrange(3)), t, t + r.randrange(5)))
        spec = payload(*series)
        orig = deepcopy(spec)
        result = audit_chronology(spec)
        assert spec == orig and result == json.loads(json.dumps(result))
        r.shuffle(series)
        assert result == audit_chronology(payload(*series))
        possible = excluded = 0
        for tick in result["targets"]:
            peers = [x for x in series if x["group"] == tick["group"]]
            eligible = [x for x in peers if x["available_at"] <= tick["predict_at"]]
            late = [x for x in peers if x not in eligible]
            possible += len(peers)
            excluded += len(late)
            assert tick["id"] in tick["allowed"]
            assert tick["latest_available"] == max(x["available_at"] for x in eligible)
            assert tick["allowed"] == sorted(x["id"] for x in eligible)
            assert tick["excluded"] == sorted(x["id"] for x in late)
        assert result["possible_edges"] == possible and result["excluded_edges"] == excluded


def test_upper_limit_and_simultaneous_receipts():
    maximum = 2**63 - 1
    keys = [row(f"x{i}", f"g{i}", maximum, maximum) for i in range(999)]
    result = audit_chronology(payload(row("a" * 120, receipt=0, cutoff=0), *keys))
    assert result["possible_edges"] == 1000
    assert result["n_series"] == 1000
    assert result["excluded_edges"] == 0
    assert result["targets"][0]["latest_available"] == 0
