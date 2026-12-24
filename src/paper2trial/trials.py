"""Review a fixed experimental matrix without ever ranking on a test split."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import json
import math
from pathlib import Path
from statistics import mean, median, stdev

from . import safeguards


def digest(data):
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


@dataclass(frozen=True)
class Plan:
    question: str
    hypothesis: str
    falsifier: str
    control: str
    methods: list[str]
    cases: list[str]
    seeds: list[int]
    primary: str
    directions: dict[str, str]
    budget: dict
    min_wins: int
    min_gain_pct: float
    # Per-metric allowed *median* deterioration in natural units.
    tolerances: dict[str, float] = field(default_factory=dict)
    relative_tolerances: dict[str, float] = field(default_factory=dict)
    null_metric: str = ""
    min_null_wins: int = 0
    stage: str = "exploration"
    split: str = "valid"
    pairing: list[str] = field(
        default_factory=lambda: ["train_id", "valid_id", "input", "target", "budget_id"]
    )
    note: str = ""
    safeguards: list[dict] = field(default_factory=list)
    diagnostic_only: list[str] = field(default_factory=list)

    def __post_init__(self):
        for values in (self.methods, self.cases, self.seeds, self.pairing):
            if not values or len(set(values)) != len(values):
                raise ValueError("Nonempty unique methods, cases, seeds and pairing fields required")
        if not all(type(x) is int for x in self.seeds) or not all(
            isinstance(v, str) and v.strip()
            for v in [
                *self.methods,
                *self.cases,
                *self.pairing,
                self.question,
                self.hypothesis,
                self.falsifier,
            ]
        ):
            raise ValueError("Supply valid identifiers, seeds and a falsifiable hypothesis")
        if self.stage not in {"exploration", "confirmation"} or self.split != "valid":
            raise ValueError("Selection and reflection are VALID-only")
        if self.stage == "exploration" and len(self.seeds) != 1:
            raise ValueError("Screen with a single seed")
        if self.control not in self.methods or len(self.methods) < 2 or self.primary not in self.directions:
            raise ValueError("Missing reference, candidate or primary metric")
        if set(self.directions.values()) - {"min", "max"}:
            raise ValueError("Declare min/max for every metric")
        if not (1 <= self.min_wins <= len(self.cases) and 0 <= self.min_null_wins <= len(self.cases)):
            raise ValueError("Invalid win rule")
        if self.min_null_wins and not self.null_metric:
            raise ValueError("Supply a null metric")
        if not self.budget or not math.isfinite(self.min_gain_pct):
            raise ValueError("Declare a finite budget and gain threshold")
        for field_name in ("train_id", "valid_id", "budget_id", "input", "target"):
            if field_name not in self.pairing:
                raise ValueError(f"Pairing must include {field_name}")
        for tolerances in (self.tolerances, self.relative_tolerances):
            for metric, bound in tolerances.items():
                if metric not in self.directions or not math.isfinite(bound) or bound < 0:
                    raise ValueError(f"Invalid tolerance {metric}")

        safeguards.validate(self)

    def definition(self):
        """Preserve the canonical form of earlier plans without extra checks."""
        spec = asdict(self)
        for key in ("safeguards", "diagnostic_only"):
            if not spec[key]:
                del spec[key]
        return spec

    @property
    def pin(self):
        return digest(self.definition())

    @property
    def budget_id(self):
        return digest(self.budget)

    def jobs(self):
        for case in self.cases:
            for seed in self.seeds:
                for method in self.methods:
                    yield {
                        "plan": self.pin,
                        "case": case,
                        "method": method,
                        "seed": seed,
                        "split": self.split,
                        "budget_id": self.budget_id,
                    }

    @classmethod
    def read(cls, path: Path):
        return cls(**json.loads(path.read_text(encoding="utf8")))


def _number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _index(plan, rows):
    expected = {
        (case, seed, method) for case in plan.cases for seed in plan.seeds for method in plan.methods
    }
    plan_pin, budget_id = plan.pin, plan.budget_id
    index = {}
    for row in rows:
        if row.get("split") != "valid" or row.get("test_read") is not False:
            raise ValueError("Test exposure or missing VALID attestation")
        if row.get("plan") != plan_pin or row.get("budget_id") != budget_id:
            raise ValueError("Budget or plan fingerprint changed")
        key = (row["case"], row["seed"], row["method"])
        if key in index or key not in expected or type(row["seed"]) is not int:
            raise ValueError(f"Unexpected or duplicate result {key}")
        if row.get("status") not in {"ok", "failed", "stopped"}:
            raise ValueError("Declare an explicit trial status")
        if row["status"] == "ok":
            if not all(isinstance(row.get(k), str) and row[k].strip() for k in plan.pairing):
                raise ValueError("Missing pairing evidence")
            metrics = row["metrics"]
            for name in set(plan.directions) | ({plan.null_metric} if plan.null_metric else set()):
                if name not in metrics or (metrics[name] is not None and not _number(metrics[name])):
                    raise ValueError(f"Invalid metric {name} for {key}")
                if metrics[name] is None and not row.get("unavailable", {}).get(name):
                    raise ValueError(f"Missing reason for {name} in {key}")
            if not _number(row.get("seconds")) or row["seconds"] < 0:
                raise ValueError("Measure a complete training job in seconds")
        elif not row.get("reason"):
            raise ValueError("Keep a failure or stopping reason")
        index[key] = row
    return index, sorted(expected - index.keys())


def _average(values):
    return mean(values) if values and all(_number(x) for x in values) else None


def _aggregate(values):
    valid = [x for x in values if _number(x)]
    return {
        "mean": _average(values),
        "n": len(valid),
        "expected": len(values),
        "sd": stdev(valid) if len(valid) > 1 else None,
    }


def _gain(control, candidate, direction):
    sign = 1 if direction == "min" else -1
    if control is None or candidate is None:
        return None, None
    delta = (control - candidate) * sign
    return delta, (100 * delta / abs(control) if control else None)


def review(plan: Plan, rows):
    """Positive differences are always beneficial. Missing cells never shrink N."""
    index, missing = _index(plan, rows)
    results, details = [], []
    failures = []
    for key, row in index.items():
        if row["status"] != "ok":
            failures.append({"key": key, "status": row["status"], "reason": row["reason"]})
    for method in plan.methods:
        if method == plan.control:
            continue
        complete = []
        for case in plan.cases:
            refs = [index.get((case, s, plan.control)) for s in plan.seeds]
            trials = [index.get((case, s, method)) for s in plan.seeds]
            for a, b in zip(refs, trials, strict=True):
                if not a or not b or "ok" != a["status"] or "ok" != b["status"]:
                    continue
                if any(a[k] != b[k] for k in plan.pairing):
                    raise ValueError(f"Unpaired data, input, or budget in {case}/{method}")
                if plan.null_metric and a["metrics"][plan.null_metric] != b["metrics"][plan.null_metric]:
                    raise ValueError("Control and candidate disagree on the null baseline")
            if not all(r and r["status"] == "ok" for r in [*refs, *trials]):
                continue
            metrics = {}
            for name, direction in plan.directions.items():
                a, b = [_aggregate([r["metrics"][name] for r in source]) for source in (refs, trials)]
                delta, gain = _gain(a["mean"], b["mean"], direction)
                metrics[name] = dict(base=a, candidate=b, delta=delta, gain_pct=gain)
            null_delta = None
            if plan.null_metric:
                null = _average([r["metrics"][plan.null_metric] for r in refs])
                null_delta, _ = _gain(
                    null, metrics[plan.primary]["candidate"]["mean"], plan.directions[plan.primary]
                )
            entry = {
                "case": case,
                "method": method,
                "metrics": metrics,
                "null_delta": null_delta,
                "seconds": mean(r["seconds"] for r in trials),
            }
            complete.append(entry)
            details.append(entry)

        def vector(key, stat):
            return [v["metrics"][key][stat] for v in complete]

        def full(x):
            return len(x) == len(plan.cases) and all(_number(v) for v in x)

        primary = vector(plan.primary, "gain_pct")
        wins = sum(_number(x) and x > 0 for x in primary)
        nulls = [v["null_delta"] for v in complete]
        null_wins = sum(_number(x) and x > 0 for x in nulls)
        reasons = []
        if not full(primary):
            reasons.append("incomplete primary or zero reference")
        else:
            if wins < plan.min_wins:
                reasons.append("too few case wins")
            if median(primary) < plan.min_gain_pct:
                reasons.append("small median gain")
        if plan.min_null_wins:
            if not full(nulls):
                reasons.append("incomplete null predictor")
            elif null_wins < plan.min_null_wins:
                reasons.append("weak against null predictor")
        for stat, bounds in (("delta", plan.tolerances), ("gain_pct", plan.relative_tolerances)):
            for metric, cap in bounds.items():
                values = vector(metric, stat)
                if not full(values):
                    reasons.append("incomplete " + metric)
                elif median(values) < -cap:
                    reasons.append(f"regressed {metric} ({stat})")
        issues, checks = safeguards.evaluate(plan, complete, method)
        reasons.extend(issues)
        complete_matrix = full(primary) and not any(s.startswith("incomplete") for s in reasons)
        decision = "incomplete" if not complete_matrix else "hold" if reasons else "replicate"
        metric_summary = {}
        for metric in plan.directions:
            deltas = vector(metric, "delta")
            metric_summary[metric] = {
                "valid": sum(map(_number, deltas)),
                "wins": sum(_number(v) and v > 0 for v in deltas),
                "median_delta": median(deltas) if full(deltas) else None,
            }
        results.append(
            dict(
                method=method,
                completed=len(complete),
                expected=len(plan.cases),
                wins=wins,
                null_wins=null_wins if plan.null_metric else None,
                median_gain=median(primary) if full(primary) else None,
                worst_gain=min(primary) if full(primary) else None,
                metrics=metric_summary,
                decision=decision,
                reasons=reasons,
                safeguards=checks,
            )
        )
    return {
        "plan": plan.pin,
        "question": plan.question,
        "hypothesis": plan.hypothesis,
        "stage": plan.stage,
        "control": plan.control,
        "primary": plan.primary,
        "falsifier": plan.falsifier,
        "methods": results,
        "cases": details,
        "missing": missing,
        "failures": failures,
        "seeds": plan.seeds,
        "received": len(index),
        "expected": len(index) + len(missing),
        "seconds": sum(r["seconds"] for r in index.values() if r["status"] == "ok"),
        "warning": "Screening evidence only. Check failures, selection multiplicity and disjoint replication.",
    }
