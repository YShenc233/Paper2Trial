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
            claimed = run(
                "claim",
                "execute",
                "cli-worker",
                "--authorized",
                "--remaining-percent",
                "26",
            )
            self.assertEqual(claimed["id"], "A")
            self.assertEqual(run("brief")["tickets"]["A"]["status"], "executing")


if __name__ == "__main__":
    unittest.main()
