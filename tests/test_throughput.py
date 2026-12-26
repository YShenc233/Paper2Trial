"""Offline regressions for the aggregate, privacy-preserving ticket summary."""

from __future__ import annotations

import copy
import json
import math
import random
import pytest

from paper2trial.tickets import TicketStore, ValidationError, evidence_digest, main
from paper2trial.throughput import measure


def event(seq, ticket, at, kind="registered", role=None, worker=None, until=None):
    return dict(seq=seq, ticket_id=ticket, at=at, kind=kind, role=role, worker=worker, lease_until=until)


def stream():
    return [
        event(1, "sample#A", 0),
        event(3, "sample#A", 2, "claimed", "execute", "worker#A", 20),
        event(4, "sample#A", 8, "completed", "execute", "worker#A"),
        event(7, "sample#A", 10, "claimed", "test", "worker#B", 20),
        event(8, "sample#A", 12, "completed", "test", "worker#B"),
        event(9, "sample#A", 12, "claimed", "review", "worker#C", 20),
        event(10, "sample#A", 16, "completed", "review", "worker#C"),
    ]


def test_empty_stream():
    summary = measure([], now=0)
    assert not summary["approved"] and not summary["workers"]
    assert summary["mean_workers_while_covered"] is None


def test_stages_and_privacy():
    rows = stream()
    original = copy.deepcopy(rows)
    s = measure(rows, now=99)
    assert rows == original
    assert (s["workers"], s["approved"], s["open"]) == (3, 1, 0)
    assert (s["worker_seconds"], s["covered_seconds"], s["parallel_seconds"]) == (12, 12, 0)
    assert s["roles"]["review"]["handoffs"] == 1 and s["roles"]["review"]["wait_seconds"] == 0
    assert s["roles"]["test"]["wait_seconds"] == 2
    assert "#" not in json.dumps(s, allow_nan=False)


def test_overlap_against_independent_tick_enumeration():
    rng = random.Random(912)
    for _ in range(100):
        rows = []
        occupants = [set() for _ in range(30)]
        for ticket in range(18):
            start = rng.randrange(0, 30)
            stop = rng.randrange(start, 31)
            worker = f"agent-{rng.randrange(7)}"
            rows.extend(
                [
                    event(0, str(ticket), 0),
                    event(0, str(ticket), start, "claimed", "execute", worker, 31),
                    event(0, str(ticket), stop, "released", "execute", worker),
                ]
            )
            for moment in range(start, stop):
                occupants[moment].add(worker)
        rows.sort(key=lambda item: item["at"])
        for i, item in enumerate(rows, 1):
            item["seq"] = i
        counts = list(map(len, occupants))
        s = measure(rows, now=30)
        assert s["covered_seconds"] == sum(x > 0 for x in counts)
        assert s["worker_seconds"] == s["roles"]["execute"]["worker_seconds"] == sum(counts)
        assert s["parallel_seconds"] == sum(x >= 2 for x in counts)
        assert s["peak_workers"] == max(counts)


@pytest.mark.parametrize(
    "index,patch",
    [
        (0, {"seq": False}),
        (0, {"worker": "private"}),
        (1, {"at": -1}),
        (1, {"at": float("nan")}),
        (1, {"at": True}),
        (1, {"kind": "completed"}),
        (1, {"role": "test"}),
        (1, {"worker": ""}),
        (1, {"ticket_id": "unknown"}),
        (1, {"lease_until": True}),
        (1, {"lease_until": 1}),
        (1, {"lease_until": None}),
        (2, {"kind": "claimed", "lease_until": 99}),
        (2, {"kind": "rejected"}),
        (2, {"kind": "lease_expired"}),
        (2, {"role": "review"}),
        (2, {"worker": "imposter"}),
        (2, {"lease_until": 8}),
        (2, {"seq": 3}),
        (2, {"at": 21}),
        (3, {"at": 7}),
        (3, {"kind": "unknown"}),
        (5, {"role": None}),
        (5, {"unexpected": "text"}),
        (6, {"at": math.inf}),
    ],
)
def test_invalid_stream_fails_closed(index, patch):
    rows = stream()
    rows[index].update(patch)
    with pytest.raises(ValueError):
        measure(rows, now=100)


def test_duplicate_and_terminal():
    rows = stream()
    with pytest.raises(ValueError):
        measure(rows, now=15)
    with pytest.raises(ValueError):
        measure(rows + [event(11, "sample#A", 17)], now=18)
    with pytest.raises(ValueError):
        measure(rows + [event(11, "sample#A", 17, "claimed", "execute", "x", 20)], now=18)


@pytest.fixture
def setup(tmp_path):
    clock = [10000.0]
    path = tmp_path / "local.sqlite"
    store = TicketStore(path, lease_seconds=10, max_reworks=1, clock=lambda: clock[0])
    store.register(
        [
            dict(
                id="private-case",
                line="line",
                priority=1,
                question="private-input",
                deliverable="private-result",
                evidence_paths=["private/file"],
                depends_on=[],
            )
        ]
    )
    return store, clock, path


def take(store, role, who):
    return store.claim(role, who, authorized=True, remaining_percent=26)["lease_token"]


def close(store, clock, role, actor, target=None, reject=False):
    key = take(store, role, actor)
    clock[0] += 1
    args = (
        {}
        if target is None
        else {"target_revision": target["revision"], "target_digest": target["digest"]}
    )
    if reject:
        return store.reject("private-case", role, actor, key, reason="private-reason", **args)
    return store.complete(
        "private-case",
        role,
        actor,
        key,
        evidence="private-proof",
        revision="example",
        digest=evidence_digest("example", "private-proof"),
        **args,
    )


def test_does_not_claim_release_or_expire_anything(setup):
    s, t, _ = setup
    take(s, "execute", "Person")
    t[0] += 4
    assert s.throughput()["active_workers"] == 1
    t[0] += 20
    before = s.history("private-case")
    sample = s.throughput()
    assert sample["expirations"] == 1 and sample["worker_seconds"] == 10
    assert sample["active_workers"] == 0 and s.history("private-case") == before
    take(s, "execute", "PERSON")
    t[0] += 1
    sample = s.throughput()
    assert (sample["expirations"], sample["worker_seconds"], sample["workers"]) == (1, 11, 1)


def test_pending_handoffs_do_not_include_releases_or_expiry(setup):
    s, t, _ = setup
    close(s, t, "execute", "Person")
    t[0] += 8
    z = s.throughput()
    assert z["pending_handoffs"]["test"] == {"count": 1, "oldest_seconds": 8}
    assert z["roles"]["test"]["handoffs"] == 0
    key = take(s, "test", "tester")
    s.release("private-case", "test", "tester", key, reason="private-interruption")
    t[0] += 10
    assert not s.throughput()["pending_handoffs"]["test"]["count"]
    take(s, "test", "newtester")
    t[0] += 12
    assert s.throughput()["expirations"] == 1
    take(s, "test", "thirdtester")
    z = s.throughput()
    assert z["roles"]["test"]["wait_seconds"] == 8 and z["roles"]["test"]["handoffs"] == 1
    assert z["releases"] == 1 and z["active_workers"] == 1


def test_review_rejection_requeues_but_terminal_rejection_does_not(setup):
    s, t, _ = setup
    original = close(s, t, "execute", "maker")
    close(s, t, "test", "tester", original)
    t[0] += 2
    assert s.throughput()["pending_handoffs"]["review"]["oldest_seconds"] == 2
    close(s, t, "review", "reader", original, True)
    t[0] += 7
    assert s.throughput()["pending_handoffs"]["execute"]["oldest_seconds"] == 7
    replacement = close(s, t, "execute", "maker")
    close(s, t, "test", "tester", replacement, True)
    z = s.throughput()
    assert z["rejections"] == 2 and z["open"] == z["blocked"] == 1
    assert z["pending_handoffs"]["execute"]["count"] == 0
    assert z["roles"]["execute"]["wait_seconds"] == 7
    assert z["roles"]["review"]["wait_seconds"] == 2


def test_cli_snapshot(setup, capsys):
    s, t, path = setup
    original = close(s, t, "execute", "private-a")
    close(s, t, "test", "private-b", original)
    close(s, t, "review", "private-c", original)
    assert main(["--db", str(path), "--lease-seconds", "10", "--max-reworks", "1", "throughput"]) == 0
    out = capsys.readouterr().out
    assert "private" not in out and "lease_token" not in out and "digest" not in out
    z = json.loads(out)
    assert z == s.throughput() and z["approved"] == 1 and z["open"] == 0


def test_missing_path_does_not_create_database(tmp_path):
    path = tmp_path / "absent.sqlite"
    with pytest.raises(ValidationError):
        main(["--db", str(path), "throughput"])
    assert not path.exists()


def test_transaction_uses_one_clock_sample_for_lease_decision(tmp_path):
    moments = iter([0.0, 1.0, 1.99, 3.0])
    s = TicketStore(tmp_path / "race.db", lease_seconds=1, clock=lambda: next(moments))
    s.register(
        [
            dict(
                id="private-case",
                line="l",
                priority=1,
                question="q",
                deliverable="d",
                evidence_paths=["proof"],
                depends_on=[],
            )
        ]
    )
    token = take(s, "execute", "maker")
    s.release("private-case", "execute", "maker", token, reason="interrupted")
    z = s.throughput()
    assert z["worker_seconds"] == pytest.approx(0.99)
