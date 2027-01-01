"""Independent hand calculations and malformed fleet observations."""

from datetime import datetime, timedelta
import json
from pathlib import Path

import pytest
from paper2trial.cli import main
from paper2trial.fleet import assess_fleet
from paper2trial.fleet_report import export

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "fleet.json"


@pytest.fixture
def spec():
    return json.loads(EXAMPLE.read_bytes())


def assess(spec, delay=0):
    now = datetime.fromisoformat("2030-01-02T03:04:05Z") + timedelta(seconds=delay)
    return assess_fleet(spec, now=now)


def test_parallel_wall_time_is_not_a_sum(spec):
    a = assess(spec)
    assert a["first_current_seconds"] == [36000, 43200, 54000]
    assert a["first_exhausted_seconds"] == [70 * 3600, 80 * 3600, 90 * 3600]
    assert a["last_credited_seconds"] == [80 * 3600, 90 * 3600, 100 * 3600]
    assert a["shortfall_seconds"] == 7200
    assert a["first_pools"] == [["beta"]] * 3
    assert a["ticket_count"] == 6
    assert a["all_listed_seconds"] == a["last_credited_seconds"]
    assert "alpha01" not in json.dumps(a)
    assert sum(r["workers_busy"] for r in a["pools"]) == 4
    assert a["resource_count"] == 2


def test_old_pool_ages_once_in_replay(spec):
    spec["pools"][1]["chain"]["observed"] = "2030-01-02T03:03:55Z"
    assert assess_fleet(spec, replay=True)["shortfall_seconds"] == 7210
    assert assess(spec, 3.2)["shortfall_seconds"] == 7214
    spec["pools"][1]["chain"]["observed"] = "2030-01-02T02:59:00Z"
    assert assess_fleet(spec, replay=True)["first_exhausted_seconds"] == [0] * 3


def test_same_fast_duration_then_different_order(spec):
    spec["pools"][0]["chain"]["stages"][1]["seconds"] = [216000, 230000, 290000]
    assert assess(spec)["first_pools"] == [["alpha", "beta"], ["alpha"], ["beta"]]


@pytest.mark.parametrize(
    "failure", ["device", "ticket", "count", "pool", "duplicate", "goal", "worker", "heartbeat", "missing"]
)
def test_aliases_and_missing_evidence(spec, failure):
    a, b = spec["pools"]
    if failure == "device":
        b["resources"] = a["resources"]
    elif failure == "ticket":
        b["tickets"]["compare"] = [a["tickets"]["train"][1]]
    elif failure == "count":
        a["tickets"]["train"].pop()
    elif failure == "pool":
        b["id"] = a["id"]
    elif failure == "duplicate":
        b["tickets"]["train"] = ["same", "same"]
    elif failure == "goal":
        a["chain"]["goal_seconds"] += 2
    elif failure == "worker":
        a["chain"]["workers"] = True
    elif failure == "heartbeat":
        b["oldest_heartbeat_seconds"] = True
    else:
        del b["tickets"]["train"]
    with pytest.raises(ValueError):
        assess(spec)


@pytest.mark.parametrize(
    "status",
    ["limited", "unknown", "paused", "unverified", "heartbeat", "idle", "blocked", "stale", "future"],
)
def test_missing_support_is_not_a_long_queue(spec, status):
    pool = spec["pools"][1]
    chain = pool["chain"]
    if status == "limited":
        chain["storage"]["free_bytes"] = 5 * 2**30
    elif status == "unknown":
        chain["storage"]["free_bytes"] = None
    elif status == "paused":
        chain["storage"]["free_bytes"] = 0
    elif status == "unverified":
        del chain["storage"]
    elif status == "heartbeat":
        pool["oldest_heartbeat_seconds"] = None
    elif status == "idle":
        chain["stages"][0]["workers_busy"] = 0
    elif status == "blocked":
        chain["stages"][0]["lease"] = False
    elif status == "future":
        chain["observed"] = "2030-01-02T03:04:06Z"
    else:
        chain["observed"] = "2030-01-01T03:04:05Z"
    r = assess(spec)
    assert r["pools"][1]["status"] == status
    assert r["first_exhausted_seconds"] == ([36000, 43200, 54000] if status == "limited" else [0] * 3)
    assert r["last_credited_seconds"] == [288000, 324000, 360000]


def test_heartbeat_and_failed_dependency(spec):
    spec["pools"][1]["chain"]["stages"][1]["lease"] = False
    r = assess(spec, 295)
    assert r["first_exhausted_seconds"][0] == 36000 - 295
    assert r["pools"][1]["blocked_groups"] == 1
    assert r["all_listed_seconds"] is None
    assert r["pools"][1]["status"] == "partial"
    assert assess(spec, 296)["first_exhausted_seconds"] == [0] * 3


@pytest.mark.parametrize("lang,title", [("zh", "多机训练余量"), ("en", "Parallel training queues")])
def test_cli(tmp_path, capsys, lang, title):
    assert main(["--lang", lang, "fleet", str(EXAMPLE), "--out", str(tmp_path), "--replay"]) == 0
    short = json.loads(capsys.readouterr().out)
    full = json.loads((tmp_path / "fleet.json").read_bytes())
    assert short == {k: v for k, v in full.items() if k != "pools"}
    html = (tmp_path / "fleet.html").read_text("utf8")
    assert title in html and "70.00 / 80.00 / 90.00" in html
    assert full["replay"] is True and full["shortfall_seconds"] == 7200
    full["pools"][0]["status"] = "forged"
    with pytest.raises(ValueError):
        export(full, tmp_path)


def test_zone_and_disk_boundary(spec, tmp_path):
    d = spec["pools"][0]["chain"]["storage"]
    d["start_bytes"] = d["continue_bytes"] = d["free_bytes"]
    local = datetime.fromisoformat("2030-01-02T11:04:05+08:00")
    assert assess_fleet(spec, now=local) == assess(spec)
    assert assess(spec)["all_listed_seconds"] == [288000, 324000, 360000]
    d["free_bytes"] -= 1
    r = assess(spec)
    assert r["pools"][0]["status"] == "paused"
    assert r["all_listed_seconds"] is None
    export(r, tmp_path, "zh")
    assert "暂不能估计" in (tmp_path / "fleet.html").read_text("utf8")


def test_replay_compares_different_clocks(spec):
    spec["pools"][0]["chain"]["observed"] = "2030-01-02T03:04:45Z"
    assert assess(spec)["pools"][0]["status"] == "future"
    assert [p["age_seconds"] for p in assess_fleet(spec, replay=True)["pools"]] == [0, 40]


def test_malformed_json_fails_before_creating_report(tmp_path):
    p = tmp_path / "bad.json"
    p.write_text('{"pools":[], "pools":[]}', encoding="utf8")
    assert main(["fleet", str(p), "--out", str(tmp_path / "result")]) == 2
    assert not (tmp_path / "result").exists()
