"""Storage observations keep original inventory and never grant permission."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path

import pytest

from paper2trial.reserve import assess_reserve
from paper2trial.reserve_report import export, summarize


def sample(free=20):
    path = Path(__file__).resolve().parents[1] / "examples" / "reserve.json"
    spec = json.loads(path.read_bytes())
    spec["storage"] = dict(free_bytes=free, continue_bytes=10, start_bytes=20)
    return spec


def clock(spec, delta=0):
    return datetime.fromisoformat(spec["observed"]).astimezone(UTC) + timedelta(seconds=delta)


@pytest.mark.parametrize(
    "free,status,within,start,seconds",
    [
        (None, "unknown", None, None, [0, 0, 0]),
        (0, "paused", False, False, [0, 0, 0]),
        (9, "paused", False, False, [0, 0, 0]),
        (10, "limited", True, False, [299997, 319997, 339997]),
        (19, "limited", True, False, [299997, 319997, 339997]),
        (20, "clear", True, True, [399997, 439997, 479997]),
        (2**63 - 1, "clear", True, True, [399997, 439997, 479997]),
    ],
)
def test_boundary_and_age(free, status, within, start, seconds):
    spec = sample(free)
    old = deepcopy(spec)
    del old["storage"]
    obs = clock(spec, 2.1)
    result = assess_reserve(spec, now=obs)
    storage = result.pop("storage")
    assert spec == sample(free)
    assert result == assess_reserve(old, now=obs)
    assert storage == dict(
        spec["storage"],
        status=status,
        can_continue=within,
        can_start=start,
        credited_seconds=seconds,
        shortfall_seconds=500000 - seconds[0],
    )
    storage["credited_seconds"][0] = 1
    assert result["reserve_seconds"][0] == 399997 and result["accepted_seconds"][0] == 299997


@pytest.mark.parametrize("delta,status", [(-1, "future"), (86401, "stale")])
def test_expiry_has_priority_and_replay_is_historical(delta, status):
    spec = sample()
    obs = clock(spec, delta)
    report = summarize(spec, now=obs)
    row = report["storage"]
    assert row["status"] == status and row["can_start"] is row["can_continue"] is None
    assert row["credited_seconds"] == [0] * 3 and row["shortfall_seconds"] == 500000
    replay = summarize(spec, now=obs, replay=True)
    assert replay["replay"] and replay["storage"]["credited_seconds"] == [400000, 440000, 480000]


@pytest.mark.parametrize(
    "change",
    [
        {"free_bytes": -1},
        {"start_bytes": 9},
        {"continue_bytes": None},
        {"start_bytes": 2**63},
        {"continue_bytes": False},
        {"free_bytes": True},
        {"free_bytes": 20.0},
        {"continue_bytes": -1},
        {"status": "clear"},
    ],
)
def test_invalid_obs_rejected(change):
    spec = sample()
    spec["storage"].update(change)
    with pytest.raises(ValueError):
        assess_reserve(spec, replay=True)


@pytest.mark.parametrize("bad", [None, {}, [], "clear"])
def test_missing_fields_rejected(bad):
    with pytest.raises(ValueError, match="storage"):
        assess_reserve(dict(sample(), storage=bad), replay=True)


@pytest.mark.parametrize("lang,label", [("zh", "仅可续当前批"), ("en", "Current stage only")])
def test_report_does_not_override_bad_chain(tmp_path, lang, label):
    spec = sample(12)
    report = summarize(spec, replay=True)
    assert report["shortfall_seconds"] == 100000
    assert report["storage"]["shortfall_seconds"] == 200000
    export(report, tmp_path, lang)
    page = (tmp_path / "reserve.html").read_text("utf8")
    assert label in page and "83.33" in page
    report["storage"]["free_bytes"] = 100
    with pytest.raises(ValueError, match="changed"):
        export(report, tmp_path, lang)
    spec["stages"][1]["lease"] = False
    spec["storage"]["free_bytes"] = 50
    report = summarize(spec, replay=True)
    assert report["storage"]["can_start"]
    assert report["blocked_fits"] == 10
    assert report["storage"]["credited_seconds"] == [0] * 3
