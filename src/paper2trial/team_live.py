"""Finite host-side protocol. Only trusted callbacks can spawn, inspect quota or submit.

Returned cards, profile files and CLI inputs never carry authority. This module
does not start a daemon, manage a provider token or cancel training processes.
"""

from copy import deepcopy
from datetime import datetime, timedelta, UTC
import json
import os

from . import bridge, queue, team
from .populations import _fields, _name
from .trials import digest

_INTENT = "team-dispatch.json"
_ACK = "team-accepted.json"


def _create(path, payload):
    blob = json.dumps(payload, ensure_ascii=False, allow_nan=False, sort_keys=True)
    with path.open("x", encoding="utf8") as f:
        f.write(blob + "\n")
        f.flush()
        os.fsync(f.fileno())


def _unused(folder):
    for name in ("STOP", "records.jsonl", "interruptions.jsonl", _INTENT, _ACK):
        if os.path.lexists(folder / name):
            raise ValueError(f"Existing {name} requires reconciliation. Do not resubmit")


class LiveRound:
    """Use from a single coordinator thread. Call poll while waiting for workers.

    The host owns checkout permissions, identities, clock, cancellation and
    idempotency at the queue. Never resolve callbacks from untrusted files.
    """

    def __init__(self, brief, *, observe, spawn, cancel, folder=None, project=None, minimum_reserve=25):
        if type(minimum_reserve) is not int or not 0 <= minimum_reserve <= 100:
            raise ValueError("minimum reserve must be an integer from 0 to 100")
        self._minimum_reserve = minimum_reserve
        if not all(callable(f) for f in (observe, spawn, cancel)):
            raise TypeError("Supply live coordinator callbacks")
        self._brief = deepcopy(brief)
        self._observe, self._spawn, self._cancel = observe, spawn, cancel
        if (folder is None) != (project is None):
            raise ValueError("Supply both binding and project")
        self._folder = folder.resolve(strict=True) if folder is not None else None
        self._project = project.resolve(strict=True) if project is not None else None
        self._assignment = team.assign(self._brief, folder=self._folder, project=self._project)
        self._actors, self._cards = {}, {}
        self._state = "new"
        self.cancel_failures = []
        self._notified = set()
        self._cancel_requested = False

    @property
    def state(self):
        return self._state

    def stop(self):
        """Cancel outstanding critics at most once. Leave the detached trainer alone."""
        self._cancel_requested = True
        if self._state in {"stopped", "accepted", "uncertain"}:
            return
        self._state = "stopped"
        for role, actor in list(self._actors.items()):
            if role not in self._cards:
                self._cancel_once(actor)

    def _cancel_once(self, actor):
        key = actor.casefold()
        if key in self._notified:
            return
        self._notified.add(key)
        try:
            self._cancel(actor)
        except Exception:
            self.cancel_failures.append(actor)

    def _check(self):
        try:
            before = self._state
            spec = self._observe()
            if self._state != before or self._cancel_requested:
                raise PermissionError("Round changed during observation")
            status = queue.assess(spec)
            if (
                status["stop_research"]
                or status["reserve_percent"] < self._minimum_reserve
                or status["age_minutes"] > 5
            ):
                raise PermissionError("Stop AI work. Keep already detached jobs running")
            self._valid_until = queue._time(status["observed"]) + timedelta(
                minutes=min(5, spec["fresh_minutes"])
            )
            return status
        except BaseException:
            self.stop()
            raise

    def _check_files(self):
        if self._folder is not None:
            _unused(self._folder)
            if team.assign(self._brief, folder=self._folder, project=self._project) != self._assignment:
                raise ValueError("Binding changed during review")

    def start(self, *, explicit_user_approval=False):
        if self._state != "new" or explicit_user_approval is not True:
            raise PermissionError("A fresh round needs explicit user permission to run agents")
        self._state = "starting"
        try:
            self._check_files()
            for role, request in self._assignment["assignments"].items():
                self._check()
                actor = _name(self._spawn(deepcopy(request)))
                if self._state != "starting":
                    self._cancel_once(actor)
                    raise PermissionError("Round cancelled during delegation")
                if actor.casefold() in {s.casefold() for s in self._actors.values()}:
                    raise ValueError("The host returned a duplicate worker")
                self._actors[role] = actor
                team.actor_id(actor)
            self._state = "running"
            self._check()
            return dict(self._actors)
        except BaseException:
            self.stop()
            raise

    def poll(self):
        if self._state != "running":
            raise RuntimeError("Round is not running")
        try:
            if self._folder is not None:
                _unused(self._folder)
            return self._check()
        except BaseException:
            self.stop()
            raise

    def receive(self, actor, card):
        """Pass the actor from the transport, never from the reply body."""
        self.poll()
        try:
            reply = deepcopy(card)
            role = reply["role"]
            if role in self._cards or self._actors.get(role) != actor or reply["actor"] != actor:
                raise ValueError("Untrusted or repeated reply identity")
            team.check_card(reply, self._assignment["assignments"][role])
            self._cards[role] = reply
        except BaseException:
            self.stop()
            raise

    def report(self):
        self.poll()
        try:
            out = team.review(
                self._brief, list(self._cards.values()), folder=self._folder, project=self._project
            )
            if out["cycle"] != self._assignment["cycle"]:
                raise ValueError("Stale review")
            return out
        except BaseException:
            self.stop()
            raise

    def handoff(self, *, report_pin, audit, submit, training_approved=False):
        """One exact, finite queue request after a separate independent protocol audit.

        audit(report) must recompute matching, support, scope and task-specific
        guards from trusted inputs. It returns a pin-bound receipt. submit(intent)
        must deduplicate by binding and acknowledge durable detached acceptance.
        """
        report = self.report()
        if (
            training_approved is not True
            or report["decision"] != "preflight"
            or report["pin"] != report_pin
            or not callable(audit)
            or not callable(submit)
        ):
            raise PermissionError(
                "No dispatch without explicit training approval and a complete reviewed comparison"
            )
        check = deepcopy(audit(deepcopy(report)))
        _fields(check, "report input evidence matched test_read")
        if (
            check["report"] != report_pin
            or check["matched"] is not True
            or check["test_read"] is not False
        ):
            raise ValueError("Independent evidence audit failed")
        for name in ("input", "evidence"):
            if not isinstance(check[name], str) or not queue._HASH.fullmatch(check[name]):
                raise ValueError("Supply frozen input and independent audit digests")
        self.poll()
        trial = report["assignments"][team.ROLES[0]]["trial"]
        folder = self._folder
        with bridge._exclusive(folder):
            self._check_files()
            status = self.poll()
            if status["action"] in ("review", "verify"):
                raise PermissionError("Resolve the existing queue before submitting")
            _unused(folder)
            intent = dict(
                schema=1,
                binding=trial["binding"],
                plan=trial["plan"],
                jobs=trial["jobs"],
                cycle=report["cycle"],
                report=report_pin,
                audit=check,
                queue=status["pin"],
                observed=status["observed"],
                valid_until=self._valid_until.strftime("%Y-%m-%dT%H:%M:%SZ"),
                reserve_percent=status["reserve_percent"],
                at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            )
            intent["pin"] = digest(intent)
            self._state = "uncertain"
            _create(folder / _INTENT, intent)
            # Recheck after writing the intent. The queue must make the final
            # freshness, cancellation and idempotency checks atomically.
            fresh = self._check()
            now = datetime.now(UTC).replace(microsecond=0)
            if (
                fresh["action"] in ("review", "verify")
                or fresh["reserve_percent"] != intent["reserve_percent"]
                or not queue._time(intent["observed"]) <= now <= queue._time(intent["valid_until"])
                or os.path.lexists(folder / "STOP")
            ):
                raise PermissionError("Cancelled or stale request. Reconcile this intent")
            receipt = deepcopy(submit(deepcopy(intent)))
            _fields(receipt, "request binding jobs accepted detached")
            if (
                receipt["request"] != intent["pin"]
                or receipt["binding"] != intent["binding"]
                or type(receipt["jobs"]) is not int
                or receipt["jobs"] != intent["jobs"]
                or receipt["accepted"] is not True
                or receipt["detached"] is not True
            ):
                raise ValueError("Unconfirmed queue state. Reconcile by binding before any retry")
            _create(folder / _ACK, receipt)
            self._state = "accepted"
            return receipt
