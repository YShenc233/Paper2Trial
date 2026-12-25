"""Strict JSON and half-open interval utilities for paired measurement audits."""

from __future__ import annotations
import json
from pathlib import Path


def _unique(items):
    out = {}
    for name, value in items:
        if name in out:
            raise ValueError("Repeated JSON field " + name)
        out[name] = value
    return out


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)


def _fields(obj, keys):
    if not isinstance(obj, dict) or set(obj) != set(keys.split()):
        raise ValueError("Expected exactly " + keys)


def _string(value):
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError("Expected a nonempty label without outer whitespace")
    return value


def _integer(value, low=1):
    if type(value) is not int or value < low or value > 2**63 - 1:
        raise ValueError("Expected an integer in range")
    return value


def _list(obj, empty=False):
    if not isinstance(obj, list) or (not empty and not obj):
        raise ValueError("Expected a list")
    return obj


def _key(row):
    return _string(row["model"]), _integer(row["window"])


def _span(row):
    a, b = (_integer(row[k], 0) for k in ("start_ns", "end_ns"))
    if b <= a:
        raise ValueError("A recorded session must have positive duration")
    return a, b


def _conflicts(intervals):
    """Flag every overlapping session, including intervals inside an earlier long one."""
    frontier = -1
    previous = None
    bad = set()
    for start, end, key in sorted(intervals, key=lambda item: item[0]):
        if start < frontier:
            bad.update([previous, key])
        if end > frontier:
            frontier = end
            previous = key
    return bad
