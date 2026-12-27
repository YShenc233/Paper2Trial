"""Separate training and evaluation changes with a matched two-by-two design.

One task per unit. Each of two fits supplies two validation readouts. The caller
records the traces, including state needed for deterministic inference.
"""

from __future__ import annotations

from fractions import Fraction
import re

from .choice import _display, _loss
from .populations import _fields, _integer, _name
from .trials import digest

_VIEWS = ("native", "replay")
_SHARED = ("support", "target", "budget", "initial", "order")
_TRACES = (*_SHARED, "train_input", "input", "model", "prediction")
_KEYS = "unit seed train evaluate loss " + " ".join(_TRACES)
_CELLS = ("nn", "ns", "sn", "ss")


def lock(plan):
    """Commit the endpoint, complete unit list and common seed set first."""
    _fields(plan, "metric units seeds")
    metric = _name(plan["metric"])
    if type(plan["units"]) is not list or type(plan["seeds"]) is not list:
        raise ValueError("Use lists for units and seeds")
    units = [_name(v) for v in plan["units"]]
    seeds = [_integer(v) for v in plan["seeds"]]
    if not all(values and len(values) == len(set(values)) for values in (units, seeds)):
        raise ValueError("Expected distinct, nonempty units and seeds")
    return dict(policy_pin=digest(plan), metric=metric, units=units, seeds=seeds)


def _trace(value):
    if type(value) is not str or not re.fullmatch("[0-9a-f]{64}", value):
        raise ValueError("Expected a lowercase SHA-256 fingerprint")
    return value


def _index(contract, records):
    _fields(records, "split test_read policy_pin rows")
    if records["split"] != "valid" or records["test_read"] is not False:
        raise ValueError("Validation only, no test access")
    if records["policy_pin"] != contract["policy_pin"] or type(records["rows"]) is not list:
        raise ValueError("Missing or mismatched policy")
    units, seeds = set(contract["units"]), set(contract["seeds"])
    by = {}
    for row in records["rows"]:
        _fields(row, _KEYS)
        unit, seed = _name(row["unit"]), _integer(row["seed"])
        train, evaluate = _name(row["train"]), _name(row["evaluate"])
        key = (unit, seed, train, evaluate)
        if key in by or unit not in units or seed not in seeds:
            raise ValueError("Duplicate or unregistered cell")
        if train not in _VIEWS or evaluate not in _VIEWS:
            raise ValueError("Use native and replay")
        for name in _TRACES:
            _trace(row[name])
        by[key] = row
    if len(by) != len(units) * len(seeds) * 4:
        raise ValueError("Supply every validation cell or defer the audit")
    return by


def _check(four, predictions, losses):
    for name in _SHARED:
        if len({r[name] for r in four}) != 1:
            raise ValueError(f"Unpaired {name}")
    nn, ns, sn, ss = four
    for first, second in ((nn, ns), (sn, ss)):
        if any(first[k] != second[k] for k in ("train_input", "model")):
            raise ValueError("A training row changed input or fitted model")
    for first, second in ((nn, sn), (ns, ss)):
        if first["input"] != second["input"]:
            raise ValueError("Validation input changed in the same column")
    values = {}
    for key, row in zip(_CELLS, four):
        view = row["model"], row["input"]
        pred = row["prediction"]
        if predictions.setdefault(view, pred) != pred:
            raise ValueError("Different predictions from one frozen model and input")
        loss = _loss(row["loss"])
        if losses.setdefault((pred, row["target"]), loss) != loss:
            raise ValueError("Different losses for identical predictions and targets")
        values[key] = loss
    return values


def _effects(v):
    report = v["ss"] - v["sn"]
    transfer = v["sn"] - v["nn"]
    control = v["ns"] - v["nn"]
    overall = v["ss"] - v["nn"]
    ranking = v["ss"] - v["ns"]
    return dict(
        **{k: _display(x) for k, x in v.items()},
        reporting=_display(report),
        training=_display(transfer),
        total=_display(overall),
        native_reporting=_display(control),
        replay_training=_display(ranking),
        opposed=report * transfer < 0,
        reversed=transfer * ranking < 0,
    )


def _average(items):
    return {k: sum((r[k] for r in items), Fraction()) / len(items) for k in _CELLS}


def _summary(values):
    n = len(values)
    effects = _effects(_average(values))
    diffs = [row["ss"] - row["sn"] for row in values]
    total = sum(diffs, Fraction())
    return dict(
        **effects,
        n=n,
        mean_abs_reporting=_display(sum(map(abs, diffs), Fraction()) / n),
        optimistic=sum(d < 0 for d in diffs),
        pessimistic=sum(d > 0 for d in diffs),
        tied=diffs.count(0),
        unit_reversals=sum(_effects(row)["reversed"] for row in values),
        deletion_min=_display((total - max(diffs)) / (n - 1)) if n > 1 else None,
        deletion_max=_display((total - min(diffs)) / (n - 1)) if n > 1 else None,
    )


def analyze(plan, records, *, pin):
    """Positive deltas mean larger loss. Average seeds, then give each unit one vote."""
    contract = lock(plan)
    if pin != contract["policy_pin"]:
        raise ValueError("Unexpected policy pin")
    by = _index(contract, records)
    # A repeated inference is deterministic across the entire audit, even
    # if the same checkpoint appears under two seeds or two units.
    predictions, losses = {}, {}
    units, values = [], []
    for unit in contract["units"]:
        scores, seeds = [], []
        support = None
        for seed in contract["seeds"]:
            four = [by[unit, seed, i, j] for i in _VIEWS for j in _VIEWS]
            v = _check(four, predictions, losses)
            traces = [(r["support"], r["target"], r["budget"], r["train_input"], r["input"]) for r in four]
            if support is not None and traces != support:
                raise ValueError("Support, budget or views changed across seeds")
            support = traces
            seeds.append(dict(seed=seed, traces=digest(four), **_effects(v)))
            scores.append(v)
        avg = _average(scores)
        values.append(avg)
        units.append(dict(unit=unit, seeds=seeds, **_effects(avg)))
    report = dict(
        schema="replay-audit/v1",
        policy=contract,
        records_pin=digest(records),
        split="valid",
        rows=units,
        summary=_summary(values),
        fit_slots=len(by) // 2,
        evaluations=len(by),
    )
    return dict(**report, pin=digest(report))


def verify(report, plan, records, *, pin):
    """Recompute from external data under an independently retained report pin."""
    expected = analyze(plan, records, pin=lock(plan)["policy_pin"])
    if type(report) is not dict or digest(report) != digest(expected) or expected["pin"] != pin:
        raise ValueError("Replay report differs from the committed analysis")
    return True
