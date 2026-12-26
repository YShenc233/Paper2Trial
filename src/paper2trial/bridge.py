"""Bind reviewed mechanisms to local implementations and a finite experiment plan.

Inputs are metadata, never import paths or executable commands. Only the user's
own driver can pass a training function into the in-process execution helper.
"""

from __future__ import annotations

from contextlib import contextmanager
import json
import os
import time
from pathlib import Path
from typing import Callable

from .fetch import checksum, save_json
from .reviewer import check_decisions, reflect
from .trials import Plan, digest, _index, review
from .views import export_review


def read(path):
    return path.read_text(encoding="utf8")


def _files(root: Path, paths):
    base = root.resolve(strict=True)
    if not base.is_dir() or not isinstance(paths, list) or not paths:
        raise ValueError("Provide a project folder and explicit source files")
    pins = {}
    for rel in paths:
        if not isinstance(rel, str) or not rel or "\\" in rel or ":" in rel:
            raise ValueError("Use portable relative source paths")
        path = Path(rel)
        if path.as_posix() != rel or path.is_absolute() or ".." in path.parts:
            raise ValueError("Use canonical, project-relative paths")
        full = base / path
        if (
            not full.is_file()
            or full.resolve() != full
            or not full.resolve().is_relative_to(base)
            or rel in pins
        ):
            raise ValueError("Expected a distinct regular project file without symlinks")
        pins[rel] = checksum(full)
    return pins


def _check_component_roles(plan, entries):
    if not isinstance(entries, dict):
        raise ValueError("Missing implementation entries")
    for candidate, components in plan.component_checks.items():
        selected = entries.get(candidate)
        ablations = [entries.get(component) for component in components]
        if (
            not isinstance(selected, dict)
            or selected.get("role") != "candidate"
            or any(not isinstance(entry, dict) or entry.get("role") != "ablation" for entry in ablations)
        ):
            raise ValueError("Component checks require candidate and ablation roles")


def bind(plan: Plan, package, decisions, registry, project: Path):
    """Build a local receipt. Review is mandatory for every transferred mechanism."""
    passed = {item["work"]: item for item in check_decisions(package, decisions)}
    if not isinstance(registry, dict) or set(registry) != set(plan.methods):
        raise ValueError("Register each control and candidate exactly once")
    if not passed:
        raise ValueError("There is no reviewed implementation")
    entries = {}
    for method, step in registry.items():
        role = step["role"]
        if role not in {"control", "negative", "candidate", "ablation"} or (
            (role == "control") != (method == plan.control)
        ):
            raise ValueError("Choose the declared reference as the sole control")
        reason = step.get("rationale", "")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("Explain the role of every implementation")
        works = step.get("works", [])
        if (
            not isinstance(works, list)
            or not all(isinstance(w, str) for w in works)
            or len(works) != len(set(works))
            or not set(works) <= set(passed)
        ):
            raise ValueError("Unknown, repeated or unreviewed source")
        if role == "candidate" and not works:
            raise ValueError("A transferred candidate needs at least one approved source")
        adapters = [
            dict(
                work=w, adapter=passed[w]["adapter"], decision=passed[w]["decision"], card=digest(passed[w])
            )
            for w in works
        ]
        entries[method] = dict(
            role=role, rationale=reason, evidence=adapters, sources=_files(project, step["files"])
        )
    if not any(r["role"] == "candidate" for r in entries.values()):
        raise ValueError("Declare at least one reviewed candidate")
    _check_component_roles(plan, entries)
    definition = dict(schema=1, plan=plan.definition(), evidence=package["input_digest"], entries=entries)
    return {"pin": digest(definition), "definition": definition}


def verify(receipt, project: Path):
    data = receipt["definition"]
    if data.get("schema") != 1 or receipt["pin"] != digest(data):
        raise ValueError("Modified receipt")
    plan = Plan(**data["plan"])
    if set(data["entries"]) != set(plan.methods):
        raise ValueError("Implementation matrix changed")
    _check_component_roles(plan, data["entries"])
    # Many ablations share the same trainer and imported sources. Read every
    # distinct path once per verification, without caching across calls.
    expected = {}
    for entry in data["entries"].values():
        paths = entry["sources"]
        if not isinstance(paths, dict) or not paths:
            raise ValueError("Missing implementation files")
        for name, pin in paths.items():
            if expected.setdefault(name, pin) != pin:
                raise ValueError("Conflicting implementations for one path")
    if _files(project, list(expected)) != expected:
        raise ValueError("Implementation changed, register a new comparison")
    return plan


def register(receipt, folder: Path):
    """Keep the plan and source manifest without duplicating private code."""
    folder.mkdir(exist_ok=True, parents=True)
    if any(folder.iterdir()):
        raise ValueError("Use a fresh experiment directory")
    save_json(folder / "binding.json", receipt)
    save_json(folder / "plan.json", receipt["definition"]["plan"])


@contextmanager
def _exclusive(folder):
    lock = folder / ".writing"
    with lock.open("x", encoding="ascii") as f:
        f.write(str(os.getpid()))
    try:
        yield
    finally:
        lock.unlink()


def _load_rows(folder, pin):
    file = folder / "records.jsonl"
    rows = [json.loads(line) for line in read(file).splitlines()] if file.exists() else []
    if any(r.get("binding") != pin for r in rows):
        raise ValueError("Mixed implementations")
    return rows


def _save_rows(folder, rows):
    # Never truncate a prior snapshot during a long GPU call or JSON encoding.
    blob = "".join(json.dumps(r, allow_nan=False, ensure_ascii=False) + "\n" for r in rows)
    tmp = folder / f".records.{os.getpid()}.tmp"
    with tmp.open("x", encoding="utf8") as file:
        file.write(blob)
        file.flush()
        os.fsync(file.fileno())
    tmp.replace(folder / "records.jsonl")


def run_bound(folder: Path, project: Path, train: Callable, *, max_jobs: int, lang="en"):
    """Run a finite number of paired jobs through a trusted caller-supplied trainer.

    Success, failure and stop records are terminal. Unexpected exceptions propagate
    so the caller can inspect the interruption before resuming. A crash between a
    training call and persistence may require rerunning that one job.
    """
    if type(max_jobs) is not int or max_jobs < 1:
        raise ValueError("Set an explicit positive job budget")
    with _exclusive(folder):
        if any(os.path.lexists(folder / f) for f in ("team-dispatch.json", "team-accepted.json")):
            raise ValueError("Team dispatch recorded. Reconcile the queue and ingest external results")
        receipt = json.loads(read(folder / "binding.json"))
        plan = verify(receipt, project)
        if Plan.read(folder / "plan.json") != plan:
            raise ValueError("Plan disagrees with binding")
        rows = _load_rows(folder, receipt["pin"])
        _, missing = _index(plan, rows)
        review(plan, rows)
        pending = set(missing)
        dispatched = 0
        for job in plan.jobs():
            if (folder / "STOP").exists() or dispatched == max_jobs:
                break
            if (job["case"], job["seed"], job["method"]) not in pending:
                continue
            verify(receipt, project)
            try:
                result = train(dict(job), json.loads(json.dumps(plan.budget)))
            except (Exception, KeyboardInterrupt) as exc:
                # Never infer a test-read flag or include a potentially sensitive
                # exception message when a trainer did not return an observation.
                event = dict(
                    job, binding=receipt["pin"], interrupted_at=time.time(), exception=type(exc).__name__
                )
                with (folder / "interruptions.jsonl").open("a", encoding="utf8") as out:
                    out.write(json.dumps(event, ensure_ascii=False) + "\n")
                raise
            if not isinstance(result, dict) or result.keys() & (job.keys() | {"binding"}):
                raise ValueError("A trainer must return observations only")
            row = {**job, **result, "binding": receipt["pin"]}
            verify(receipt, project)
            _index(plan, [row])
            rows.append(row)
            review(plan, rows)
            _save_rows(folder, rows)
            dispatched += 1
            if row["status"] != "ok":
                break
        report = review(plan, rows)
        export_review(report, folder, lang=lang)
        save_json(folder / "reflection.json", reflect(report))
        return report


def ingest_bound(folder: Path, project: Path, observations, *, lang="en"):
    """Validate an externally executed batch before adding any of its records.

    The adapter must provide the pre-registered binding and job fields on each
    input. This checks local code identity and declarations, not remote execution.
    No source is imported and no job is retried. A duplicate is an error.
    """
    with _exclusive(folder):
        receipt = json.loads(read(folder / "binding.json"))
        plan = verify(receipt, project)
        if Plan.read(folder / "plan.json") != plan:
            raise ValueError("Plan disagrees with binding")
        original = _load_rows(folder, receipt["pin"])
        rows = list(original)
        for item in observations:
            if not isinstance(item, dict) or item.get("binding") != receipt["pin"]:
                raise ValueError("Every external record must identify its registered binding")
            rows.append(item)
        report = review(plan, rows)
        verify(receipt, project)
        if len(rows) != len(original):
            _save_rows(folder, rows)
        export_review(report, folder, lang=lang)
        save_json(folder / "reflection.json", reflect(report))
        return report
