"""Independent contract tests for :mod:`paper2trial.reserve`."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from paper2trial.reserve import assess_reserve


OBSERVED = "2030-01-02T03:04:05Z"
NOW = datetime(2030, 1, 2, 3, 4, 35, 200000, tzinfo=timezone.utc)
H1, H2, H3, H4, HA = (character * 64 for character in "1234a")


def stage(
    name,
    protocol,
    previous,
    state,
    *,
    lease=True,
    workers_busy=0,
    groups=1,
    fits=1,
    seconds=(10, 20, 30),
):
    if state == "complete":
        groups, fits, seconds, workers_busy = 0, 0, (0, 0, 0), 0
    return {
        "id": name,
        "protocol": protocol,
        "previous": previous,
        "state": state,
        "lease": lease,
        "workers_busy": workers_busy,
        "groups": groups,
        "fits": fits,
        "seconds": list(seconds),
    }


def base_spec():
    return {
        "observed": OBSERVED,
        "fresh_seconds": 300,
        "goal_seconds": 500,
        "workers": 4,
        "anchor": None,
        "stages": [
            stage("done", H1, None, "complete", lease=False),
            stage("active", H2, H1, "running", workers_busy=2, groups=3, fits=7,
                  seconds=(100, 200, 300)),
            stage("next", H3, H2, "waiting", groups=2, fits=5, seconds=(40, 60, 80)),
        ],
    }


def test_normal_counts_seconds_and_json_scalars():
    result = assess_reserve(base_spec(), now=NOW)
    assert result["replay"] is False
    assert result["age_seconds"] == 31  # ceiling, not truncation
    assert (result["accepted_fits"], result["accepted_groups"]) == (7, 3)
    assert (result["conditional_fits"], result["conditional_groups"]) == (5, 2)
    assert (result["blocked_fits"], result["blocked_groups"]) == (0, 0)
    assert result["accepted_seconds"] == [69, 169, 269]
    assert result["reserve_seconds"] == [109, 229, 349]  # age deducted once after sum
    assert result["shortfall_seconds"] == 391
    assert result["blocked"] == []
    assert result["reasons"] == {}
    assert result["observed"] == OBSERVED and result["goal_seconds"] == 500


def test_replay_uses_observation_time_but_still_checks_now_type():
    much_later = NOW + timedelta(days=30)
    result = assess_reserve(base_spec(), now=much_later, replay=True)
    assert result["replay"] is True and result["age_seconds"] == 0
    assert result["accepted_seconds"] == [100, 200, 300]
    assert result["reserve_seconds"] == [140, 260, 380]
    with pytest.raises(ValueError):
        assess_reserve(base_spec(), now="2030-01-02", replay=True)
    with pytest.raises(ValueError):
        assess_reserve(base_spec(), now=datetime(2030, 1, 2), replay=True)


@pytest.mark.parametrize("delta", [301, 10000])
def test_expired_observation_blocks_every_stage(delta):
    now = datetime(2030, 1, 2, 3, 4, 5, tzinfo=timezone.utc) + timedelta(seconds=delta)
    result = assess_reserve(base_spec(), now=now)
    assert result["accepted_fits"] == result["conditional_fits"] == 0
    assert result["reserve_seconds"] == [0, 0, 0]
    assert result["blocked"] == ["done", "active", "next"]
    assert set(result["reasons"]) == set(result["blocked"])


def test_future_observation_clock_rollback_blocks_all_with_nonnegative_age():
    result = assess_reserve(base_spec(), now=NOW - timedelta(hours=1))
    assert result["age_seconds"] >= 0
    assert result["blocked"] == ["done", "active", "next"]
    assert result["accepted_fits"] == result["conditional_fits"] == 0


@pytest.mark.parametrize("target", ["active", "next"])
def test_false_lease_blocks_that_stage_and_all_successors(target):
    spec = base_spec()
    index = next(i for i, item in enumerate(spec["stages"]) if item["id"] == target)
    spec["stages"][index]["lease"] = False
    result = assess_reserve(spec, now=NOW)
    assert result["blocked"] == [item["id"] for item in spec["stages"][index:]]
    assert all(result["reasons"][name] for name in result["blocked"])


def test_broken_chain_failed_and_jump_stop_at_first_problem():
    spec = base_spec()
    spec["stages"][1]["previous"] = HA
    result = assess_reserve(spec, now=NOW)
    assert result["blocked"] == ["active", "next"]
    assert result["accepted_fits"] == result["conditional_fits"] == 0

    spec = base_spec()
    spec["stages"][2] = stage("late_done", H3, H2, "complete")
    result = assess_reserve(spec, now=NOW)
    assert result["accepted_fits"] == 7 and result["blocked"] == ["late_done"]


def test_waiting_without_active_is_not_reserve_and_later_waiting_is_blocked():
    spec = base_spec()
    spec["stages"] = [spec["stages"][0], spec["stages"][2]]
    spec["stages"][1]["previous"] = spec["stages"][0]["protocol"]
    result = assess_reserve(spec, now=NOW)
    assert result["accepted_fits"] == result["conditional_fits"] == 0
    assert result["blocked"] == ["next"]


def test_second_running_and_complete_after_waiting_are_blocked():
    spec = base_spec()
    p3 = spec["stages"][2]["protocol"]
    spec["stages"][2] = stage("second", p3, spec["stages"][1]["protocol"], "running",
                              workers_busy=1, groups=1, fits=1)
    result = assess_reserve(spec, now=NOW)
    assert result["accepted_fits"] == 7 and result["blocked"] == ["second"]

    spec = base_spec()
    spec["stages"].append(stage("too_late", H4,
                                spec["stages"][-1]["protocol"], "complete"))
    result = assess_reserve(spec, now=NOW)
    assert result["blocked"] == ["too_late"]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda s: s.update(extra=1),
        lambda s: s.update(workers=True),
        lambda s: s.update(workers=0),
        lambda s: s.update(fresh_seconds=86401),
        lambda s: s.update(goal_seconds=0),
        lambda s: s.update(observed="2030-01-02T03:04:05+00:00"),
        lambda s: s.update(anchor="A" * 64),
        lambda s: s["stages"][1].update(extra=1),
        lambda s: s["stages"][1].update(lease=1),
        lambda s: s["stages"][1].update(workers_busy=True),
        lambda s: s["stages"][1].update(workers_busy=5),
        lambda s: s["stages"][1].update(groups=1),
        lambda s: s["stages"][1].update(fits=2),
        lambda s: s["stages"][1].update(seconds=[1, 3, 2]),
        lambda s: s["stages"][1].update(seconds=[1, 2]),
        lambda s: s["stages"][1].update(state="paused"),
        lambda s: s["stages"][1].update(id="---"),
    ],
)
def test_wrong_keys_types_counts_ranges_states_and_times_raise_value_error(mutate):
    spec = base_spec()
    mutate(spec)
    with pytest.raises(ValueError):
        assess_reserve(spec, now=NOW)


@pytest.mark.parametrize("field", ["id", "protocol"])
def test_duplicate_id_or_protocol_rejected_even_in_blocked_tail(field):
    spec = base_spec()
    spec["stages"][1]["lease"] = False
    spec["stages"][2][field] = spec["stages"][0][field]
    with pytest.raises(ValueError):
        assess_reserve(spec, now=NOW)


def test_nonempty_anchor_cannot_repeat_a_protocol():
    spec = base_spec()
    spec["anchor"] = HA
    spec["stages"][0]["previous"] = spec["anchor"]
    spec["stages"][2]["protocol"] = spec["anchor"]
    with pytest.raises(ValueError):
        assess_reserve(spec, now=NOW)


@pytest.mark.parametrize("bad", ["a" * 16, "a" * 63, "a" * 65, "A" * 64])
def test_fingerprint_requires_exactly_64_lowercase_ascii_hex_characters(bad):
    spec = base_spec()
    spec["stages"][1]["protocol"] = bad
    with pytest.raises(ValueError):
        assess_reserve(spec, now=NOW)


@pytest.mark.parametrize(
    "bad",
    [
        "２０３０-01-02T03:04:05Z",
        "2030-０１-02T03:04:05Z",
        "2030-01-02T03:04:0５Z",
    ],
)
def test_observed_rejects_unicode_digits_even_when_they_look_like_utc(bad):
    spec = base_spec()
    spec["observed"] = bad
    with pytest.raises(ValueError):
        assess_reserve(spec, now=NOW)


def test_failed_all_zero_snapshot_is_structurally_valid_and_blocks_chain():
    spec = base_spec()
    spec["stages"][1] = stage(
        "active", H2, H1, "failed", lease=True, workers_busy=0,
        groups=0, fits=0, seconds=(0, 0, 0),
    )
    result = assess_reserve(spec, now=NOW)
    assert result["blocked"] == ["active", "next"]
    assert result["blocked_fits"] == 5 and result["blocked_groups"] == 2


def test_failed_nonzero_snapshot_is_valid_only_with_all_cross_constraints():
    spec = base_spec()
    spec["stages"][1] = stage(
        "active", H2, H1, "failed", lease=True, workers_busy=1,
        groups=2, fits=3, seconds=(10, 20, 30),
    )
    result = assess_reserve(spec, now=NOW)
    assert result["blocked"] == ["active", "next"]
    assert result["blocked_fits"] == 8 and result["blocked_groups"] == 4

    # Remaining work may be known while all three wall-clock estimates are not.
    unestimated = base_spec()
    unestimated["stages"][1].update(
        state="failed", workers_busy=0, groups=1, fits=1, seconds=[0, 0, 0],
    )
    result = assess_reserve(unestimated, now=NOW)
    assert result["blocked"] == ["active", "next"]
    assert result["blocked_fits"] == 6 and result["blocked_groups"] == 3
    assert result["accepted_fits"] == result["conditional_fits"] == 0

    invalid = [
        {"workers_busy": 0, "groups": 0, "fits": 1, "seconds": [10, 20, 30]},
        {"workers_busy": 1, "groups": 0, "fits": 0, "seconds": [0, 0, 0]},
        {"workers_busy": 1, "groups": 2, "fits": 1, "seconds": [10, 20, 30]},
        {"workers_busy": 1, "groups": 2, "fits": 2, "seconds": [0, 10, 20]},
    ]
    for fields in invalid:
        broken = base_spec()
        broken["stages"][1].update(state="failed", **fields)
        with pytest.raises(ValueError):
            assess_reserve(broken, now=NOW)


def test_time_and_consumption_are_monotone_and_clamped_at_zero():
    spec = base_spec()
    start = datetime(2030, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    early = assess_reserve(spec, now=start + timedelta(seconds=20))
    late = assess_reserve(spec, now=start + timedelta(seconds=90))
    assert early["accepted_fits"] == late["accepted_fits"] == 7
    assert early["conditional_fits"] == late["conditional_fits"] == 5
    assert all(a >= b >= 0 for a, b in zip(early["accepted_seconds"], late["accepted_seconds"]))
    assert all(a >= b >= 0 for a, b in zip(early["reserve_seconds"], late["reserve_seconds"]))
    assert late["accepted_seconds"][0] == 10

    spec["fresh_seconds"] = 300
    zero = assess_reserve(spec, now=start + timedelta(seconds=250))
    assert zero["accepted_seconds"] == [0, 0, 50]
    assert zero["reserve_seconds"] == [0, 10, 130]
    assert zero["shortfall_seconds"] == 500


def test_input_is_deeply_unchanged():
    spec = base_spec()
    before = deepcopy(spec)
    assess_reserve(spec, now=NOW)
    assert spec == before
