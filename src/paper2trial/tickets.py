"""Small, local SQLite ticket queue for independent execute/test/review workers.

The module coordinates work; it never starts workers, shells, training, network
requests, or automation.  A claim is the only operation that spends agent
budget, so it requires a fresh caller-supplied balance and explicit approval.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import secrets
import sqlite3
import time
from typing import Callable, Iterable


ROLES = ("execute", "test", "review")
DEFAULT_RESERVE = 25
SCHEMA_VERSION = 1
READY = {"execute": "ready_execute", "test": "ready_test", "review": "ready_review"}
ACTIVE = {"execute": "executing", "test": "testing", "review": "reviewing"}
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_CARD_FIELDS = {"id", "line", "question", "priority", "deliverable", "evidence_paths", "depends_on"}


class TicketError(Exception):
    """Base class for ticket protocol errors."""


class ValidationError(TicketError, ValueError):
    pass


class ConflictError(TicketError):
    pass


class AuthorizationError(TicketError):
    pass


class BudgetError(TicketError):
    pass


class StaleLeaseError(TicketError):
    pass


class StaleEvidenceError(TicketError):
    pass


class PermissionDenied(TicketError):
    pass


def _above_reserve(remaining: float | None, reserve: float) -> bool:
    """Check one request. A policy never carries over to the next call."""
    if type(reserve) not in (int, float) or not 0 <= reserve <= 100:
        raise BudgetError("reserve percentage must be in [0, 100]")
    return type(remaining) in (int, float) and reserve < remaining <= 100


def evidence_digest(revision: str, evidence: str) -> str:
    """Return the canonical digest used for a role's concise evidence report."""
    revision = _text(revision, "revision", 200)
    evidence = _text(evidence, "evidence", 2000)
    body = json.dumps(
        {"evidence": evidence, "revision": revision},
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(body).hexdigest()


def _text(value: object, field: str, limit: int) -> str:
    if not isinstance(value, str) or value != value.strip() or not value or len(value) > limit:
        raise ValidationError(f"{field} must be concise nonempty text")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValidationError(f"{field} contains control characters")
    return value


def _label(value: object, field: str = "identifier") -> str:
    value = _text(value, field, 128)
    if not _ID.fullmatch(value):
        raise ValidationError(f"invalid {field}")
    return value


def _relative_path(value: object) -> str:
    value = _text(value, "evidence path", 400)
    if "\\" in value or ":" in value or "//" in value:
        raise ValidationError("evidence paths must use portable forward slashes")
    path = PurePosixPath(value)
    raw_parts = value.split("/")
    if path.is_absolute() or value.startswith("/") or any(
        part in ("", ".", "..") for part in raw_parts
    ):
        raise ValidationError("evidence paths must be narrow relative paths")
    if len(path.parts) > 8:
        raise ValidationError("evidence path is too broad")
    return value


def file_revision(root: Path, paths: Iterable[str]) -> str:
    """Verify a ticket's local files without running them and bind their raw bytes."""
    from ._ticket_files import _checked_snapshot

    if isinstance(paths, (str, bytes)):
        raise ValidationError("expected a list of ticket evidence paths")
    names = [_relative_path(p) for p in paths]
    if not 1 <= len(names) <= 20 or len(set(names)) != len(names):
        raise ValidationError("supply one to twenty unique ticket evidence paths")
    try:
        return _checked_snapshot(root, names)
    except (OSError, RuntimeError) as exc:
        raise ValidationError("cannot read a stable evidence snapshot") from exc
    except ValueError as exc:
        raise ValidationError(str(exc)) from None


def _card(card: object) -> dict:
    if not isinstance(card, dict) or set(card) != _CARD_FIELDS:
        raise ValidationError("card fields must be: " + ", ".join(sorted(_CARD_FIELDS)))
    priority = card["priority"]
    if type(priority) is not int or not -1000 <= priority <= 1000:
        raise ValidationError("priority must be an integer from -1000 through 1000")
    paths = card["evidence_paths"]
    dependencies = card["depends_on"]
    if not isinstance(paths, list) or not 1 <= len(paths) <= 20:
        raise ValidationError("supply one to twenty narrow evidence paths")
    if not isinstance(dependencies, list) or len(dependencies) > 50:
        raise ValidationError("depends_on must be a short list")
    result = {
        "id": _label(card["id"], "ticket id"),
        "line": _label(card["line"], "research line"),
        "question": _text(card["question"], "question", 1000),
        "priority": priority,
        "deliverable": _text(card["deliverable"], "deliverable", 1000),
        "evidence_paths": [_relative_path(path) for path in paths],
        "depends_on": [_label(item, "dependency") for item in dependencies],
    }
    if len(set(result["evidence_paths"])) != len(paths) or len(set(result["depends_on"])) != len(
        dependencies
    ):
        raise ValidationError("duplicate path or dependency")
    if result["id"] in result["depends_on"]:
        raise ValidationError("a ticket cannot depend on itself")
    return result


class TicketStore:
    """Persistent ticket coordinator backed by one local SQLite database."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        lease_seconds: int = 900,
        max_reworks: int = 3,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if type(lease_seconds) is not int or not 1 <= lease_seconds <= 86400:
            raise ValidationError("lease_seconds outside supported range")
        if type(max_reworks) is not int or not 0 <= max_reworks <= 100:
            raise ValidationError("max_reworks outside supported range")
        self.path = str(Path(db_path))
        self.lease_seconds = lease_seconds
        self.max_reworks = max_reworks
        self._clock = clock or time.time
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("PRAGMA busy_timeout=30000")
        return con

    @contextmanager
    def _connection(self):
        con = self._connect()
        try:
            yield con
        finally:
            con.close()

    def close(self) -> None:
        """Checkpoint the WAL; individual operations keep no connection open."""
        con = self._connect()
        try:
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            con.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()
        return False

    def _initialize(self) -> None:
        with self._connection() as con:
            con.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS tickets (
                    id TEXT PRIMARY KEY, line TEXT NOT NULL, question TEXT NOT NULL,
                    priority INTEGER NOT NULL, deliverable TEXT NOT NULL,
                    evidence_paths TEXT NOT NULL, depends_on TEXT NOT NULL,
                    state TEXT NOT NULL, reworks INTEGER NOT NULL DEFAULT 0,
                    lease_role TEXT, lease_worker TEXT, lease_token TEXT UNIQUE,
                    lease_until REAL, execute_worker TEXT, test_worker TEXT, review_worker TEXT,
                    execution_revision TEXT, execution_digest TEXT,
                    created_at REAL NOT NULL, updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id TEXT NOT NULL,
                    at REAL NOT NULL, kind TEXT NOT NULL, role TEXT, worker TEXT,
                    detail TEXT NOT NULL, FOREIGN KEY(ticket_id) REFERENCES tickets(id)
                );
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS tickets_state_priority ON tickets(state, priority DESC, id);
                CREATE INDEX IF NOT EXISTS tickets_worker ON tickets(lease_worker, lease_until);
                """
            )
            con.execute("BEGIN IMMEDIATE")
            expected = {
                "schema_version": str(SCHEMA_VERSION),
                "max_reworks": str(self.max_reworks),
                "lease_seconds": str(self.lease_seconds),
            }
            stored = dict(
                con.execute(
                    "SELECT key,value FROM meta WHERE key IN (?,?,?)", tuple(expected)
                ).fetchall()
            )
            if not stored:
                con.executemany(
                    "INSERT INTO meta(key,value) VALUES(?,?)", expected.items()
                )
            elif stored != expected:
                con.rollback()
                raise ConflictError(
                    "ticket database protocol settings differ from this client"
                )
            con.commit()

    def _event(self, con, ticket: str, kind: str, role=None, worker=None, detail=None, *, at: float) -> None:
        # Use the transaction's lease decision time, including any expiry it observes.
        con.execute(
            "INSERT INTO events(ticket_id,at,kind,role,worker,detail) VALUES(?,?,?,?,?,?)",
            (ticket, at, kind, role, worker, json.dumps(detail or {}, sort_keys=True)),
        )

    def register(self, cards: Iterable[dict]) -> list[str]:
        cards = [_card(card) for card in cards]
        if not cards or len(cards) > 1000:
            raise ValidationError("supply one to one thousand cards")
        ids = [card["id"] for card in cards]
        if len(ids) != len(set(ids)):
            raise ConflictError("duplicate ticket id in registration batch")
        with self._connection() as con:
            con.execute("BEGIN IMMEDIATE")
            now = self._clock()
            existing = con.execute("SELECT id,depends_on FROM tickets").fetchall()
            known = {row[0] for row in existing}
            if known.intersection(ids):
                raise ConflictError("ticket id already registered")
            all_ids = known | set(ids)
            missing = sorted({dep for card in cards for dep in card["depends_on"]} - all_ids)
            if missing:
                raise ValidationError("unknown dependencies: " + ", ".join(missing))
            graph = {row[0]: json.loads(row[1]) for row in existing}
            graph.update({card["id"]: card["depends_on"] for card in cards})
            visiting: set[str] = set()
            visited: set[str] = set()

            def visit(ticket: str) -> None:
                if ticket in visiting:
                    raise ValidationError("cyclic ticket dependencies")
                if ticket in visited:
                    return
                visiting.add(ticket)
                for dependency in graph[ticket]:
                    visit(dependency)
                visiting.remove(ticket)
                visited.add(ticket)

            for ticket in graph:
                visit(ticket)
            for card in cards:
                con.execute(
                    """INSERT INTO tickets(
                       id,line,question,priority,deliverable,evidence_paths,depends_on,state,
                       created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                    (
                        card["id"], card["line"], card["question"], card["priority"],
                        card["deliverable"], json.dumps(card["evidence_paths"], ensure_ascii=False),
                        json.dumps(card["depends_on"]), READY["execute"], now, now,
                    ),
                )
                self._event(con, card["id"], "registered", detail={"line": card["line"]}, at=now)
            con.commit()
        return ids

    def _expire(self, con, now: float) -> None:
        rows = con.execute(
            "SELECT id,lease_role,lease_worker FROM tickets WHERE lease_until IS NOT NULL AND lease_until<=?",
            (now,),
        ).fetchall()
        for row in rows:
            con.execute(
                """UPDATE tickets SET state=?,lease_role=NULL,lease_worker=NULL,lease_token=NULL,
                   lease_until=NULL,updated_at=? WHERE id=?""",
                (READY[row["lease_role"]], now, row["id"]),
            )
            self._event(con, row["id"], "lease_expired", row["lease_role"], row["lease_worker"], at=now)

    def claim(
        self,
        role: str,
        worker: str,
        *,
        authorized: bool = False,
        remaining_percent: float | None = None,
        reserve_percent: float = DEFAULT_RESERVE,
        ticket_id: str | None = None,
    ) -> dict | None:
        """Claim a fair next item or exactly one requested ID, without fallback."""
        if ticket_id is not None:
            ticket_id = _label(ticket_id, "ticket id")
        if role not in ROLES:
            raise ValidationError("unknown role")
        worker = _label(worker, "worker")
        if authorized is not True:
            raise AuthorizationError("an explicit authorization flag is required")
        if not _above_reserve(remaining_percent, reserve_percent):
            raise BudgetError(f"a measured remaining percentage above {reserve_percent} is required")
        with self._connection() as con:
            con.execute("BEGIN IMMEDIATE")
            now = self._clock()
            self._expire(con, now)
            active_workers = con.execute(
                "SELECT lease_worker FROM tickets WHERE lease_worker IS NOT NULL"
            ).fetchall()
            if worker.casefold() in {row[0].casefold() for row in active_workers}:
                raise ConflictError("worker already holds an active ticket")
            candidates = con.execute(
                """SELECT * FROM tickets WHERE state=? AND (? IS NULL OR id=?)
                   ORDER BY priority DESC,id""",
                (READY[role], ticket_id, ticket_id),
            ).fetchall()
            eligible = []
            role_conflict = False
            for row in candidates:
                dependencies = json.loads(row["depends_on"])
                if dependencies:
                    marks = ",".join("?" for _ in dependencies)
                    count = con.execute(
                        f"SELECT count(*) FROM tickets WHERE id IN ({marks}) AND state='done'", dependencies
                    ).fetchone()[0]
                    if count != len(dependencies):
                        continue
                # A worker may redo its own role, but may never cross the
                # execute/test/review separation for this ticket.
                prior = con.execute(
                    "SELECT worker FROM events WHERE ticket_id=? AND kind='claimed' AND role<>?",
                    (row["id"], role),
                ).fetchall()
                if worker.casefold() in {item[0].casefold() for item in prior}:
                    role_conflict = True
                    continue
                eligible.append(row)
            if not eligible:
                con.commit()
                if role_conflict:
                    raise ConflictError("worker cannot serve two roles on one ticket")
                return None
            last = con.execute("SELECT value FROM meta WHERE key='last_line'").fetchone()
            last_line = last[0] if last else ""
            lines = sorted({row["line"] for row in eligible})
            rotated = [line for line in lines if line > last_line] + [line for line in lines if line <= last_line]
            chosen_line = rotated[0]
            chosen = next(row for row in eligible if row["line"] == chosen_line)
            token = secrets.token_urlsafe(24)
            until = now + self.lease_seconds
            con.execute(
                """UPDATE tickets SET state=?,lease_role=?,lease_worker=?,lease_token=?,lease_until=?,
                   updated_at=? WHERE id=?""",
                (ACTIVE[role], role, worker, token, until, now, chosen["id"]),
            )
            con.execute(
                "INSERT INTO meta(key,value) VALUES('last_line',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (chosen_line,),
            )
            self._event(
                con, chosen["id"], "claimed", role, worker,
                {"lease_until": until, "reserve_percent": reserve_percent}, at=now,
            )
            claimed = con.execute("SELECT * FROM tickets WHERE id=?", (chosen["id"],)).fetchone()
            con.commit()
            result = self._public(claimed)
            result.update(role=role, worker=worker, lease_token=token, lease_until=until)
            return result

    def _leased(self, con, ticket_id, role, worker, token):
        ticket_id = _label(ticket_id, "ticket id")
        worker = _label(worker, "worker")
        if role not in ROLES:
            raise ValidationError("unknown role")
        now = self._clock()
        self._expire(con, now)
        row = con.execute("SELECT * FROM tickets WHERE id=?", (ticket_id,)).fetchone()
        if row is None:
            raise ValidationError("unknown ticket")
        if (
            row["state"] != ACTIVE[role]
            or row["lease_role"] != role
            or row["lease_worker"] != worker
            or not secrets.compare_digest(row["lease_token"] or "", str(token))
        ):
            raise StaleLeaseError("lease is absent, expired, or superseded")
        return row, now

    @staticmethod
    def _target(row, role, target_revision, target_digest):
        if role == "execute":
            if target_revision is not None or target_digest is not None:
                raise ValidationError("execute reports do not have a target")
            return
        if target_revision != row["execution_revision"] or target_digest != row["execution_digest"]:
            raise StaleEvidenceError("validation targets a superseded execution")

    def complete_files(
        self,
        ticket_id: str,
        role: str,
        worker: str,
        lease_token: str,
        *,
        root: Path,
        evidence: str,
        target_revision: str | None = None,
        target_digest: str | None = None,
    ) -> dict:
        """Check only the registered files before accepting a local evidence report."""
        _text(evidence, "evidence", 2000)
        with self._connection() as con:
            con.execute("BEGIN IMMEDIATE")
            row, _ = self._leased(con, ticket_id, role, worker, lease_token)
            self._target(row, role, target_revision, target_digest)
            paths = json.loads(row["evidence_paths"])
            con.commit()
        # Release the writer lock during IO. complete() rechecks eligibility
        # and the lease inside its own transaction after we inspect the files.
        revision = file_revision(root, paths)
        if role != "execute" and revision != target_revision:
            raise StaleEvidenceError("evidence files changed after execution")
        return self.complete(
            ticket_id, role, worker, lease_token, evidence=evidence,
            revision=revision, digest=evidence_digest(revision, evidence),
            target_revision=target_revision, target_digest=target_digest,
        )

    def complete(
        self,
        ticket_id: str,
        role: str,
        worker: str,
        lease_token: str,
        *,
        evidence: str,
        revision: str,
        digest: str,
        target_revision: str | None = None,
        target_digest: str | None = None,
    ) -> dict:
        evidence = _text(evidence, "evidence", 2000)
        revision = _text(revision, "revision", 200)
        if not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
            raise ValidationError("digest must be lowercase SHA-256")
        if not secrets.compare_digest(digest, evidence_digest(revision, evidence)):
            raise StaleEvidenceError("digest does not bind this revision and evidence")
        with self._connection() as con:
            con.execute("BEGIN IMMEDIATE")
            row, now = self._leased(con, ticket_id, role, worker, lease_token)
            self._target(row, role, target_revision, target_digest)
            next_state = {"execute": READY["test"], "test": READY["review"], "review": "done"}[role]
            updates = {
                "execute": "execute_worker=?,execution_revision=?,execution_digest=?",
                "test": "test_worker=?",
                "review": "review_worker=?",
            }[role]
            values = [worker, revision, digest] if role == "execute" else [worker]
            con.execute(
                f"""UPDATE tickets SET state=?,{updates},lease_role=NULL,lease_worker=NULL,
                    lease_token=NULL,lease_until=NULL,updated_at=? WHERE id=?""",
                [next_state, *values, now, ticket_id],
            )
            self._event(
                con, ticket_id, "completed", role, worker,
                {"evidence": evidence, "revision": revision, "digest": digest,
                 "target_revision": target_revision, "target_digest": target_digest}, at=now,
            )
            snapshot = self._public(
                con.execute("SELECT * FROM tickets WHERE id=?", (ticket_id,)).fetchone()
            )
            con.commit()
        return snapshot

    def release(
        self,
        ticket_id: str,
        role: str,
        worker: str,
        lease_token: str,
        *,
        reason: str,
    ) -> dict:
        """Return unfinished work to its existing stage without certifying or rejecting it."""
        reason = _text(reason, "reason", 2000)
        with self._connection() as con:
            con.execute("BEGIN IMMEDIATE")
            _, now = self._leased(con, ticket_id, role, worker, lease_token)
            con.execute(
                """UPDATE tickets SET state=?,lease_role=NULL,lease_worker=NULL,
                   lease_token=NULL,lease_until=NULL,updated_at=? WHERE id=?""",
                (READY[role], now, ticket_id),
            )
            self._event(con, ticket_id, "released", role, worker, {"reason": reason}, at=now)
            result = self._public(
                con.execute("SELECT * FROM tickets WHERE id=?", (ticket_id,)).fetchone()
            )
            con.commit()
            return result

    def reject(
        self,
        ticket_id: str,
        role: str,
        worker: str,
        lease_token: str,
        *,
        reason: str,
        target_revision: str,
        target_digest: str,
    ) -> dict:
        if role not in ("test", "review"):
            raise PermissionDenied("only test or review may reject an execution")
        reason = _text(reason, "reason", 2000)
        with self._connection() as con:
            con.execute("BEGIN IMMEDIATE")
            row, now = self._leased(con, ticket_id, role, worker, lease_token)
            self._target(row, role, target_revision, target_digest)
            reworks = row["reworks"] + 1
            state = "blocked" if reworks > self.max_reworks else READY["execute"]
            con.execute(
                """UPDATE tickets SET state=?,reworks=?,lease_role=NULL,lease_worker=NULL,
                   lease_token=NULL,lease_until=NULL,execution_revision=NULL,
                   execution_digest=NULL,updated_at=? WHERE id=?""",
                (state, reworks, now, ticket_id),
            )
            self._event(
                con, ticket_id, "rejected", role, worker,
                {"reason": reason, "target_revision": target_revision,
                 "target_digest": target_digest, "reworks": reworks, "state": state}, at=now,
            )
            snapshot = self._public(
                con.execute("SELECT * FROM tickets WHERE id=?", (ticket_id,)).fetchone()
            )
            con.commit()
        return snapshot

    @staticmethod
    def _public(row) -> dict:
        result = {
            "id": row["id"], "line": row["line"], "question": row["question"],
            "priority": row["priority"], "deliverable": row["deliverable"],
            "evidence_paths": json.loads(row["evidence_paths"]),
            "depends_on": json.loads(row["depends_on"]), "state": row["state"],
            "reworks": row["reworks"], "execution_revision": row["execution_revision"],
            "execution_digest": row["execution_digest"],
        }
        # Short aliases make status consumers simple while retaining explicit
        # execution_* names for evidence-target checks.
        result.update(
            status=result["state"],
            revision=result["execution_revision"],
            digest=result["execution_digest"],
        )
        return result

    def get(self, ticket_id: str) -> dict:
        ticket_id = _label(ticket_id, "ticket id")
        with self._connection() as con:
            row = con.execute("SELECT * FROM tickets WHERE id=?", (ticket_id,)).fetchone()
        if row is None:
            raise ValidationError("unknown ticket")
        return self._public(row)

    def brief(self) -> dict:
        with self._connection() as con:
            rows = con.execute("SELECT * FROM tickets ORDER BY priority DESC,id").fetchall()
        counts = {state: 0 for state in (*READY.values(), *ACTIVE.values(), "done", "blocked")}
        for row in rows:
            counts[row["state"]] = counts.get(row["state"], 0) + 1
        by_id = {row["id"]: row for row in rows}
        memo: dict[str, set[str]] = {}

        def blocked_by(ticket_id: str) -> set[str]:
            if ticket_id in memo:
                return memo[ticket_id]
            found: set[str] = set()
            for dependency in json.loads(by_id[ticket_id]["depends_on"]):
                if by_id[dependency]["state"] == "blocked":
                    found.add(dependency)
                found.update(blocked_by(dependency))
            memo[ticket_id] = found
            return found

        tickets = {}
        now = self._clock()
        available = dict.fromkeys(ROLES, 0)
        live = 0
        for row in rows:
            item = self._public(row)
            item["dependency_blocked_by"] = sorted(blocked_by(row["id"]))
            pending = [key for key in item["depends_on"] if by_id[key]["state"] != "done"]
            item["waiting_on"] = sorted(pending)
            # The next claim reclaims expired leases in its own transaction.
            # Computing a report never mutates leases, evidence or the audit log.
            expired = row["lease_until"] is not None and row["lease_until"] <= now
            item["lease_expired"] = expired
            state = READY[row["lease_role"]] if expired else item["state"]
            item["claimable"] = not pending and state in READY.values()
            if item["claimable"]:
                role = next(key for key in ROLES if READY[key] == state)
                available[role] += 1
            if row["lease_worker"] is not None and not expired:
                live += 1
            tickets[row["id"]] = item
        return {
            "counts": counts, "tickets": tickets, "active_leases": live,
            "claimable_by_role": available,
        }

    def staffing(
        self,
        *,
        host_slots: int,
        agent_limit: int,
        occupied: int,
        team_size: int,
        authorized: bool = False,
        remaining_percent: float | None = None,
        reserve_percent: float = DEFAULT_RESERVE,
    ) -> dict:
        """Suggest roles for free slots without starting workers or reserving tickets.

        Host occupancy includes unrelated work on this host. Team size counts
        the coordinator and every team member, even when between tickets.
        Live leases give a lower bound on team size, not on host occupancy.
        The final claim still checks worker identity, authorization and budget.
        """
        for n in (host_slots, agent_limit, occupied, team_size):
            if type(n) is not int or n < 1:
                raise ValidationError("slot counts must be positive integers including the coordinator")
        snapshot = self.brief()
        team_used = max(team_size, 1 + snapshot["active_leases"])
        host_free = max(0, host_slots - occupied)
        team_free = max(0, agent_limit - team_used)
        free = min(host_free, team_free)
        allowed = _above_reserve(remaining_percent, reserve_percent) and authorized is True
        available = snapshot["claimable_by_role"]
        suggested = dict.fromkeys(ROLES, 0)
        seats = min(free, sum(available.values())) if allowed else 0
        # Finish open work first. Give each runnable role one seat per round.
        while seats:
            for role in ("review", "test", "execute"):
                if seats and suggested[role] < available[role]:
                    suggested[role] += 1
                    seats -= 1
        return {
            "host_slots": host_slots, "agent_limit": agent_limit, "occupied": occupied,
            "team_used": team_used, "host_free": host_free, "team_free": team_free,
            "free_slots": free, "claimable_by_role": available, "suggested": suggested,
            "authorized_with_budget": allowed,
        }

    def throughput(self) -> dict:
        """Summarize a consistent snapshot without reading evidence or claiming work."""
        from .throughput import measure

        with self._connection() as con:
            con.execute("PRAGMA query_only = ON")
            con.execute("BEGIN")
            events = []
            latest = {}
            for row in con.execute(
                """SELECT seq, ticket_id, at, kind, role, worker,
                          CASE WHEN kind='claimed' THEN detail END AS claim_data
                     FROM events ORDER BY seq"""
            ):
                event = dict(row)
                data = event.pop("claim_data")
                event["lease_until"] = None if data is None else json.loads(data)["lease_until"]
                if event["worker"] is not None:
                    event["worker"] = event["worker"].casefold()
                events.append(event)
                latest[event["ticket_id"]] = event
            states = dict(con.execute("SELECT id, state FROM tickets"))
            now = self._clock()
        result = measure(events, now=now)
        if set(states) != set(latest):
            raise ValueError("ticket and event inventories differ")
        waiting = {role: {"count": 0, "oldest_seconds": 0.0} for role in ROLES}
        live = set()
        by_state = {value: role for role, value in READY.items()}
        for ticket, last in latest.items():
            if last["kind"] == "claimed" and last["lease_until"] > now:
                live.add(last["worker"])
            role = by_state.get(states[ticket])
            if role is not None and last["kind"] in ("completed", "rejected"):
                bucket = waiting[role]
                bucket["count"] += 1
                bucket["oldest_seconds"] = max(bucket["oldest_seconds"], now - last["at"])
        result["pending_handoffs"] = waiting
        result["active_workers"] = len(live)
        result["blocked"] = sum(state == "blocked" for state in states.values())
        return result

    def history(self, ticket_id: str) -> list[dict]:
        ticket_id = _label(ticket_id, "ticket id")
        with self._connection() as con:
            if not con.execute("SELECT 1 FROM tickets WHERE id=?", (ticket_id,)).fetchone():
                raise ValidationError("unknown ticket")
            rows = con.execute(
                "SELECT seq,at,kind,role,worker,detail FROM events WHERE ticket_id=? ORDER BY seq",
                (ticket_id,),
            ).fetchall()
        result = []
        for row in rows:
            detail = json.loads(row["detail"])
            result.append(dict(row, detail=detail, **detail))
        return result


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--lease-seconds", type=int, default=900)
    parser.add_argument("--max-reworks", type=int, default=3)
    commands = parser.add_subparsers(dest="command", required=True)
    register = commands.add_parser("register")
    register.add_argument("file", type=Path)
    claim = commands.add_parser("claim")
    claim.add_argument("role", choices=ROLES)
    claim.add_argument("worker")
    claim.add_argument("--authorized", action="store_true")
    claim.add_argument("--remaining-percent", type=float)
    claim.add_argument("--reserve-percent", type=float, default=DEFAULT_RESERVE,
                       help="User-selected stop level for this claim only (default 25)")
    claim.add_argument("--ticket-id")
    release = commands.add_parser("release")
    release.add_argument("ticket_id")
    release.add_argument("role", choices=ROLES)
    release.add_argument("worker")
    release.add_argument("lease_token")
    release.add_argument("--reason", required=True)
    complete = commands.add_parser("complete")
    complete.add_argument("ticket_id")
    complete.add_argument("role", choices=ROLES)
    complete.add_argument("worker")
    complete.add_argument("lease_token")
    complete.add_argument("--evidence", required=True)
    complete.add_argument("--revision", required=True)
    complete.add_argument("--digest", required=True)
    complete.add_argument("--target-revision")
    complete.add_argument("--target-digest")
    local = commands.add_parser("complete-files", help="Check and bind the ticket's local files")
    local.add_argument("ticket_id")
    local.add_argument("role", choices=ROLES)
    local.add_argument("worker")
    local.add_argument("lease_token")
    local.add_argument("--root", type=Path, required=True)
    local.add_argument("--evidence", required=True)
    local.add_argument("--target-revision")
    local.add_argument("--target-digest")
    reject = commands.add_parser("reject")
    reject.add_argument("ticket_id")
    reject.add_argument("role", choices=("test", "review"))
    reject.add_argument("worker")
    reject.add_argument("lease_token")
    reject.add_argument("--reason", required=True)
    reject.add_argument("--target-revision", required=True)
    reject.add_argument("--target-digest", required=True)
    commands.add_parser("brief")
    commands.add_parser("throughput")
    staffing = commands.add_parser("staffing")
    staffing.add_argument("--host-slots", type=int, required=True)
    staffing.add_argument("--agent-limit", type=int, required=True)
    staffing.add_argument("--occupied", type=int, required=True)
    staffing.add_argument("--team-size", type=int, required=True)
    staffing.add_argument("--authorized", action="store_true")
    staffing.add_argument("--remaining-percent", type=float)
    staffing.add_argument("--reserve-percent", type=float, default=DEFAULT_RESERVE,
                          help="User-selected stop level for this plan only (default 25)")
    history = commands.add_parser("history")
    history.add_argument("ticket_id")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "throughput" and not args.db.is_file():
        raise ValidationError("throughput requires an existing ticket database")
    store = TicketStore(args.db, lease_seconds=args.lease_seconds, max_reworks=args.max_reworks)
    if args.command == "register":
        payload = json.loads(args.file.read_text(encoding="utf-8"))
        result = {"registered": store.register(payload)}
    elif args.command == "claim":
        result = store.claim(
            args.role, args.worker, authorized=args.authorized,
            remaining_percent=args.remaining_percent, reserve_percent=args.reserve_percent,
            ticket_id=args.ticket_id,
        )
    elif args.command == "release":
        result = store.release(
            args.ticket_id, args.role, args.worker, args.lease_token, reason=args.reason,
        )
    elif args.command == "complete-files":
        result = store.complete_files(
            args.ticket_id, args.role, args.worker, args.lease_token,
            root=args.root, evidence=args.evidence,
            target_revision=args.target_revision, target_digest=args.target_digest,
        )
    elif args.command == "complete":
        result = store.complete(
            args.ticket_id, args.role, args.worker, args.lease_token,
            evidence=args.evidence, revision=args.revision, digest=args.digest,
            target_revision=args.target_revision, target_digest=args.target_digest,
        )
    elif args.command == "reject":
        result = store.reject(
            args.ticket_id, args.role, args.worker, args.lease_token, reason=args.reason,
            target_revision=args.target_revision, target_digest=args.target_digest,
        )
    elif args.command == "brief":
        result = store.brief()
    elif args.command == "throughput":
        result = store.throughput()
    elif args.command == "staffing":
        result = store.staffing(
            host_slots=args.host_slots, agent_limit=args.agent_limit, occupied=args.occupied,
            team_size=args.team_size,
            authorized=args.authorized, remaining_percent=args.remaining_percent,
            reserve_percent=args.reserve_percent,
        )
    else:
        result = store.history(args.ticket_id)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
