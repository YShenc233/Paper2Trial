import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

from paper2trial.tickets import (
    AuthorizationError,
    BudgetError,
    ConflictError,
    PermissionDenied,
    StaleEvidenceError,
    StaleLeaseError,
    TicketStore,
    evidence_digest,
)


def card(ticket_id, *, line="line-a", priority=1, depends_on=None):
    return {
        "id": ticket_id,
        "line": line,
        "question": f"Question {ticket_id}",
        "priority": priority,
        "deliverable": f"Deliver {ticket_id}",
        "evidence_paths": [f"evidence/{ticket_id}.json"],
        "depends_on": depends_on or [],
    }


class TicketStoreTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "tickets.sqlite3"
        self.now = [1_000.0]
        self.store = TicketStore(self.db, lease_seconds=10, max_reworks=1, clock=lambda: self.now[0])

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def claim(self, role, worker):
        return self.store.claim(role, worker, authorized=True, remaining_percent=100)

    def execute(self, ticket_id="A", worker="executor", revision="rev-1", evidence="run-1"):
        lease = self.claim("execute", worker)
        self.assertEqual(lease["id"], ticket_id)
        return self.store.complete(
            ticket_id,
            "execute",
            worker,
            lease["lease_token"],
            evidence=evidence,
            revision=revision,
            digest=evidence_digest(revision, evidence),
        )

    def test_low_reserve_is_explicit_scoped_and_auditable(self):
        self.store.register([card("A"), card("B")])
        kwargs = dict(authorized=True, remaining_percent=1)
        with self.assertRaises(BudgetError):
            self.store.claim("execute", "a", **kwargs)
        self.assertEqual(self.store.claim("execute", "a", **kwargs, reserve_percent=0)["id"], "A")
        self.assertEqual(self.store.history("A")[-1]["reserve_percent"], 0)
        with self.assertRaises(BudgetError):
            self.store.claim("execute", "b", **kwargs)
        with self.assertRaises(AuthorizationError):
            self.store.claim("execute", "b", remaining_percent=1, reserve_percent=0)
        self.assertEqual(self.store.throughput()["claims"], 1)

    def test_per_call_staffing_and_claim_agree(self):
        self.store.register([card("A")])
        slots = dict(host_slots=4, agent_limit=32, occupied=1, team_size=1)
        for pct, reserve in [(0, 0), (1, 1), (None, 0), (True, 0), (100, 100), (float("nan"), 0)]:
            args = dict(authorized=True, remaining_percent=pct, reserve_percent=reserve)
            self.assertFalse(self.store.staffing(**slots, **args)["authorized_with_budget"])
            with self.assertRaises(BudgetError):
                self.store.claim("execute", "a", **args)
        for bad in (False, -1, 101, None, float("inf"), float("nan"), "0"):
            args = dict(authorized=True, remaining_percent=90, reserve_percent=bad)
            with self.assertRaises(BudgetError):
                self.store.claim("execute", "a", **args)
            with self.assertRaises(BudgetError):
                self.store.staffing(**slots, **args)
        ok = dict(authorized=True, remaining_percent=0.5, reserve_percent=0)
        self.assertEqual(self.store.staffing(**slots, **ok)["suggested"]["execute"], 1)
        self.assertEqual(self.store.claim("execute", "a", **ok)["id"], "A")

    def test_target_claim_never_substitutes_or_bypasses_dependencies(self):
        self.store.register([card("A"), card("B"), card("C", depends_on=["A"])])
        args = dict(authorized=True, remaining_percent=26)
        for unavailable in ("unknown", "C"):
            self.assertIsNone(self.store.claim("execute", "owner", ticket_id=unavailable, **args))
        self.assertIsNone(self.store.claim("test", "owner", ticket_id="B", **args))
        with self.assertRaises(BudgetError):
            self.store.claim("execute", "owner", authorized=True, remaining_percent=25, ticket_id="B")
        with self.assertRaises(AuthorizationError):
            self.store.claim("execute", "owner", remaining_percent=100, ticket_id="B")
        chosen = self.store.claim("execute", "owner", ticket_id="B", **args)
        self.assertEqual(chosen["id"], "B")
        self.assertIsNone(self.store.claim("execute", "other", ticket_id="B", **args))
        self.assertEqual(self.claim("execute", "other")["id"], "A")

    def test_release_never_spends_rework_or_erases_role_separation(self):
        self.store.register([card("A")])
        token = self.claim("execute", "first")["lease_token"]
        with self.assertRaises(StaleLeaseError):
            self.store.release("A", "execute", "other", token, reason="Wrong owner")
        returned = self.store.release("A", "execute", "first", token, reason="Needs a different tool")
        self.assertEqual((returned["state"], returned["reworks"]), ("ready_execute", 0))
        self.assertNotIn(token, json.dumps(self.store.history("A")))
        self.assertEqual(self.store.history("A")[-1]["kind"], "released")
        self.execute()
        with self.assertRaises(ConflictError):
            self.claim("test", "FIRST")
        with self.assertRaises(StaleLeaseError):
            self.store.release("A", "execute", "first", token, reason="Cannot rewind")

    def test_release_requires_current_lease_and_preserves_reviewed_payload(self):
        self.store.register([card("A")])
        execution = self.execute()
        for role in ("test", "review"):
            token = self.claim(role, "first-" + role)["lease_token"]
            returned = self.store.release("A", role, "first-" + role, token, reason="Interrupted")
            self.assertEqual(returned["state"], "ready_" + role)
            self.assertEqual(returned["execution_digest"], execution["execution_digest"])
            self.assertEqual(returned["execution_revision"], execution["execution_revision"])
            second = self.claim(role, "second-" + role)
            with self.assertRaises(StaleLeaseError):
                self.store.release("A", role, "first-" + role, token, reason="Lease reused")
            if role == "test":
                self.store.complete(
                    "A", role, "second-test", second["lease_token"], revision="rev-1",
                    evidence="verified", digest=evidence_digest("rev-1", "verified"),
                    target_revision=execution["execution_revision"],
                    target_digest=execution["execution_digest"],
                )
            else:
                self.now[0] += 10
                with self.assertRaises(StaleLeaseError):
                    self.store.release("A", role, "second-review", second["lease_token"], reason="Expired")

    def test_sqlite_claim_is_unique_under_concurrency(self):
        self.store.register([card("A")])
        barrier = threading.Barrier(3)
        results = []
        failures = []

        def compete(worker):
            other = TicketStore(
                self.db, lease_seconds=10, max_reworks=1, clock=lambda: self.now[0]
            )
            barrier.wait()
            try:
                results.append(
                    other.claim("execute", worker, authorized=True, remaining_percent=100)
                )
            except Exception as error:  # pragma: no cover - asserted below
                failures.append(error)
            finally:
                other.close()

        threads = [threading.Thread(target=compete, args=(f"worker-{i}",)) for i in range(2)]
        for thread in threads:
            thread.start()
        barrier.wait()
        for thread in threads:
            thread.join()

        self.assertEqual(failures, [])
        claimed = [item for item in results if item is not None]
        self.assertEqual(len(claimed), 1)
        self.assertEqual(claimed[0]["id"], "A")

    def test_three_roles_require_independent_workers(self):
        self.store.register([card("A")])
        executed = self.execute()

        with self.assertRaises(ConflictError):
            self.claim("test", "executor")
        testing = self.claim("test", "tester")
        tested = self.store.complete(
            "A",
            "test",
            "tester",
            testing["lease_token"],
            evidence="tests passed",
            revision="test-rev",
            digest=evidence_digest("test-rev", "tests passed"),
            target_revision=executed["revision"],
            target_digest=executed["digest"],
        )
        with self.assertRaises(ConflictError):
            self.claim("review", "tester")
        reviewing = self.claim("review", "reviewer")
        done = self.store.complete(
            "A",
            "review",
            "reviewer",
            reviewing["lease_token"],
            evidence="approved",
            revision="review-rev",
            digest=evidence_digest("review-rev", "approved"),
            target_revision=executed["revision"],
            target_digest=executed["digest"],
        )
        self.assertEqual(tested["status"], "ready_review")
        self.assertEqual(done["status"], "done")

    def test_expired_lease_retries_and_rejects_late_report(self):
        self.store.register([card("A")])
        old = self.claim("execute", "old-worker")
        self.now[0] += 11
        fresh = self.claim("execute", "new-worker")
        self.assertNotEqual(old["lease_token"], fresh["lease_token"])
        with self.assertRaises(StaleLeaseError):
            self.store.complete(
                "A",
                "execute",
                "old-worker",
                old["lease_token"],
                evidence="late",
                revision="late-rev",
                digest=evidence_digest("late-rev", "late"),
            )

    def test_reports_must_target_current_execution_evidence(self):
        self.store.register([card("A")])
        current = self.execute()
        lease = self.claim("test", "tester")
        with self.assertRaises(StaleEvidenceError):
            self.store.complete(
                "A",
                "test",
                "tester",
                lease["lease_token"],
                evidence="looks good",
                revision="test-rev",
                digest=evidence_digest("test-rev", "looks good"),
                target_revision="another-revision",
                target_digest=current["digest"],
            )

    def test_rejection_invalidates_old_evidence_and_rework_is_finite(self):
        self.store.register([card("A")])
        first = self.execute(revision="rev-1", evidence="first")
        testing = self.claim("test", "tester-1")
        returned = self.store.reject(
            "A",
            "test",
            "tester-1",
            testing["lease_token"],
            reason="counterexample",
            target_revision=first["revision"],
            target_digest=first["digest"],
        )
        self.assertEqual(returned["status"], "ready_execute")
        second = self.execute(worker="executor-2", revision="rev-2", evidence="second")
        retest = self.claim("test", "tester-2")
        with self.assertRaises(StaleEvidenceError):
            self.store.complete(
                "A",
                "test",
                "tester-2",
                retest["lease_token"],
                evidence="stale report",
                revision="test-old",
                digest=evidence_digest("test-old", "stale report"),
                target_revision=first["revision"],
                target_digest=first["digest"],
            )
        blocked = self.store.reject(
            "A",
            "test",
            "tester-2",
            retest["lease_token"],
            reason="still invalid",
            target_revision=second["revision"],
            target_digest=second["digest"],
        )
        self.assertEqual(blocked["status"], "blocked")
        self.assertIsNone(self.claim("execute", "executor-3"))
        reasons = [item.get("reason") for item in self.store.history("A")]
        self.assertIn("counterexample", reasons)
        self.assertIn("still invalid", reasons)

    def test_budget_authorization_worker_limit_and_role_permissions(self):
        self.store.register([card("A"), card("B")])
        with self.assertRaises(AuthorizationError):
            self.store.claim("execute", "worker", authorized=False, remaining_percent=100)
        with self.assertRaises(BudgetError):
            self.store.claim("execute", "worker", authorized=True, remaining_percent=25)
        first = self.claim("execute", "worker")
        with self.assertRaises(ConflictError):
            self.claim("execute", "worker")
        with self.assertRaises(PermissionDenied):
            self.store.reject(
                first["id"],
                "execute",
                "worker",
                first["lease_token"],
                reason="not allowed",
                target_revision="rev",
                target_digest=evidence_digest("rev", "x"),
            )

    def test_research_lines_and_dependencies_are_independent(self):
        self.store.register(
            [
                card("A", line="line-a", priority=10),
                card("B", line="line-a", priority=1, depends_on=["A"]),
                card("C", line="line-b", priority=5),
            ]
        )
        first = self.claim("execute", "worker-a")
        second = self.claim("execute", "worker-b")
        self.assertEqual({first["id"], second["id"]}, {"A", "C"})
        self.assertNotEqual(first["line"], second["line"])
        self.assertIsNone(self.claim("execute", "worker-c"))
        brief = self.store.brief()
        self.assertEqual(brief["tickets"]["B"]["status"], "ready_execute")
        self.assertEqual(brief["tickets"]["B"]["depends_on"], ["A"])

    def test_database_rejects_cross_process_policy_mismatch(self):
        self.store.register([card("A")])
        for settings in (
            {"lease_seconds": 11, "max_reworks": 1},
            {"lease_seconds": 10, "max_reworks": 2},
        ):
            with self.assertRaises(ConflictError):
                TicketStore(self.db, clock=lambda: self.now[0], **settings)

    def test_blocked_dependency_propagates_transitively(self):
        self.store.close()
        self.db = Path(self.temp.name) / "blocked.sqlite3"
        self.store = TicketStore(
            self.db, lease_seconds=10, max_reworks=0, clock=lambda: self.now[0]
        )
        self.store.register(
            [
                card("A", line="line-a"),
                card("B", line="line-b", depends_on=["A"]),
                card("C", line="line-c", depends_on=["B"]),
            ]
        )
        executed = self.execute()
        testing = self.claim("test", "tester")
        blocked = self.store.reject(
            "A",
            "test",
            "tester",
            testing["lease_token"],
            reason="arithmetic counterexample",
            target_revision=executed["revision"],
            target_digest=executed["digest"],
        )
        self.assertEqual(blocked["status"], "blocked")

        brief = self.store.brief()
        self.assertEqual(brief["tickets"]["B"]["dependency_blocked_by"], ["A"])
        self.assertEqual(brief["tickets"]["C"]["dependency_blocked_by"], ["A"])
        self.assertFalse(brief["tickets"]["B"]["claimable"])
        self.assertFalse(brief["tickets"]["C"]["claimable"])
        self.assertIsNone(self.claim("execute", "another-worker"))


    def test_dependencies_are_pending_until_review_signs_off(self):
        self.store.register([card("A"), card("B", depends_on=["A"])])
        executed = self.execute()
        self.assertIsNone(self.claim("execute", "second"))
        brief = self.store.brief()
        self.assertFalse(brief["tickets"]["B"]["claimable"])
        self.assertEqual(brief["tickets"]["B"]["waiting_on"], ["A"])
        self.assertEqual(brief["claimable_by_role"], {"execute": 0, "test": 1, "review": 0})
        for role in ("test", "review"):
            work = self.claim(role, role + "er")
            self.assertFalse(self.store.brief()["tickets"]["B"]["claimable"])
            self.store.complete(
                "A", role, role + "er", work["lease_token"],
                evidence="ok", revision=role, digest=evidence_digest(role, "ok"),
                target_revision=executed["revision"], target_digest=executed["digest"],
            )
        brief = self.store.brief()
        self.assertEqual(brief["claimable_by_role"], {"execute": 1, "test": 0, "review": 0})
        self.assertTrue(brief["tickets"]["B"]["claimable"])
        self.assertEqual(brief["tickets"]["B"]["waiting_on"], [])
        self.assertEqual(self.claim("execute", "second")["id"], "B")

    def test_brief_distinguishes_expiry_from_new_claims_without_writing(self):
        self.store.register([card("A")])
        self.claim("execute", "first")
        history = self.store.history("A")
        self.now[0] += 10
        brief = self.store.brief()
        self.assertEqual(brief["counts"]["executing"], 1)
        self.assertEqual(brief["claimable_by_role"]["execute"], 1)
        self.assertTrue(brief["tickets"]["A"]["lease_expired"])
        self.assertTrue(brief["tickets"]["A"]["claimable"])
        self.assertNotIn("lease_token", json.dumps(brief))
        self.assertEqual(history, self.store.history("A"))
        self.assertEqual(self.claim("execute", "second")["id"], "A")

    def test_capacity_plan_respects_host_and_reserve_and_never_holds_a_ticket(self):
        self.store.register([card(str(i)) for i in range(1, 7)])
        executed = self.execute("1")
        test = self.claim("test", "tester")
        self.store.complete(
            "1", "test", "tester", test["lease_token"],
            evidence="test", revision="test", digest=evidence_digest("test", "test"),
            target_revision=executed["revision"], target_digest=executed["digest"],
        )
        self.execute("2")
        before = self.store.brief()

        def plan(remaining, authorized=True, slots=4, limit=32, occupied=1, team_size=1):
            return self.store.staffing(
                host_slots=slots, agent_limit=limit, occupied=occupied, team_size=team_size,
                authorized=authorized, remaining_percent=remaining,
            )

        result = plan(60)
        self.assertEqual(result["suggested"], {"execute": 1, "test": 1, "review": 1})
        self.assertEqual(result["free_slots"], 3)
        self.assertEqual(result["claimable_by_role"], {"execute": 4, "test": 1, "review": 1})
        self.assertEqual(plan(60, limit=2)["suggested"]["review"], 1)
        self.assertEqual(sum(plan(60, occupied=3)["suggested"].values()), 1)
        self.assertEqual(sum(plan(60, slots=32)["suggested"].values()), 6)
        for result in (plan(None), plan(25), plan(60, False), plan(float("nan")), plan(101)):
            self.assertEqual(sum(result["suggested"].values()), 0)
        self.assertEqual(self.store.brief(), before)
        with self.assertRaises(ValueError):
            plan(60, occupied=0)
        with self.assertRaises(ValueError):
            plan(60, slots=True)
        self.claim("review", "reviewer")
        self.assertEqual(plan(60, occupied=2)["free_slots"], 2)
        self.assertEqual(plan(60, limit=2)["free_slots"], 0)

    def test_unrelated_host_occupancy_and_team_size_are_independent_limits(self):
        self.store.register([card(str(i)) for i in range(12)])
        args = dict(authorized=True, remaining_percent=60)
        busy = self.store.staffing(host_slots=32, agent_limit=4, occupied=10, team_size=1, **args)
        self.assertEqual((busy["host_free"], busy["team_free"], busy["free_slots"]), (22, 3, 3))
        for i in range(9):
            self.claim("execute", f"worker-{i}")
        many = self.store.staffing(host_slots=4, agent_limit=32, occupied=1, team_size=10, **args)
        self.assertEqual((many["host_free"], many["team_free"], many["free_slots"]), (3, 22, 3))
        self.assertEqual(many["suggested"]["execute"], 3)
        at_limit = self.store.staffing(host_slots=4, agent_limit=32, occupied=1, team_size=32, **args)
        self.assertEqual(at_limit["free_slots"], 0)
        self.assertEqual(sum(at_limit["suggested"].values()), 0)


class TicketCliTest(unittest.TestCase):
    def test_cli_register_claim_and_brief(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            db = root / "tickets.sqlite3"
            cards = root / "cards.json"
            cards.write_text(json.dumps([card("A")]), encoding="utf8")

            def run(*arguments):
                environment = os.environ.copy()
                source = str(Path(__file__).resolve().parents[1] / "src")
                environment["PYTHONPATH"] = source + os.pathsep + environment.get("PYTHONPATH", "")
                completed = subprocess.run(
                    [sys.executable, "-B", "-m", "paper2trial.tickets", "--db", str(db), *arguments],
                    check=True,
                    capture_output=True,
                    env=environment,
                    text=True,
                )
                return json.loads(completed.stdout)

            self.assertEqual(run("register", str(cards))["registered"], ["A"])
            capacity = run(
                "staffing", "--host-slots", "4", "--agent-limit", "32", "--occupied", "1", "--team-size", "1",
                "--authorized", "--remaining-percent", "26",
            )
            self.assertEqual(capacity["free_slots"], 3)
            self.assertEqual(capacity["suggested"], {"execute": 1, "review": 0, "test": 0})
            claimed = run(
                "claim",
                "execute",
                "cli-worker",
                "--ticket-id", "A",
                "--authorized",
                "--remaining-percent",
                "26",
            )
            self.assertEqual(claimed["id"], "A")
            self.assertEqual(run("brief")["tickets"]["A"]["status"], "executing")
            returned = run(
                "release", "A", "execute", "cli-worker", claimed["lease_token"], "--reason", "Unavailable"
            )
            self.assertEqual(returned["state"], "ready_execute")
            self.assertEqual(run("brief")["active_leases"], 0)
            policy = ("--authorized", "--remaining-percent", "1", "--reserve-percent", "0")
            plan = run(
                "staffing", "--host-slots", "4", "--agent-limit", "32", "--occupied", "1",
                "--team-size", "1", *policy,
            )
            self.assertEqual(plan["suggested"]["execute"], 1)
            self.assertEqual(run("claim", "execute", "b", *policy)["id"], "A")


if __name__ == "__main__":
    unittest.main()
