"""Pair a stratified subsample with a second draw from a restricted population.

The first draw must be uniform without replacement within each stratum.
The eligibility rule and new quotas must not depend on the realized draw.
Only the resulting *set* has the usual stratified law. Order is intentional.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Coupling:
    positions: Any
    retained: int
    excluded: int
    quota_losses: int
    replacements: int


def _array(np, values, name, kind):
    a = np.asarray(values)
    if a.ndim != 1 or a.dtype.kind not in kind:
        raise ValueError(f"Invalid {name} array")
    return a


def pair_sample(original, eligible, strata, quota, *, seed: int, split: str) -> Coupling:
    """Return a maximal-overlap draw, leaving every survivor in its slot.

    IDs are stable integer row positions in the original TRAIN population.
    The returned vector has the same length as the original. Within-class
    replacement is favored when a changed quota forces cross-class filling.
    Use a different RNG stream for selecting the original observations.
    """
    if split != "train":
        raise ValueError("Use TRAIN observations only")
    if type(seed) is not int or seed < 0:
        raise ValueError("Supply a nonnegative integer seed")
    import numpy as np

    old = _array(np, original, "original", "iu")
    ok = _array(np, eligible, "eligibility", "b")
    group = _array(np, strata, "strata", "iu")
    if (
        not len(old)
        or len(group) != len(ok)
        or old.min() < 0
        or old.max() >= len(ok)
        or len(np.unique(old)) != len(old)
    ):
        raise ValueError("Require distinct in-range IDs and aligned population arrays")
    if not isinstance(quota, dict) or any(
        type(k) is not int or type(v) is not int or v < 0 for k, v in quota.items()
    ):
        raise ValueError("Use integer stratum IDs and nonnegative sample counts")
    if sum(quota.values()) != len(old) or set(quota) != set(np.unique(group).tolist()):
        raise ValueError("Each stratum needs a quota. Keep total sample size fixed")
    rng = np.random.default_rng(np.random.SeedSequence(seed, spawn_key=(72351, 1)))
    if old.max() > np.iinfo(np.intp).max:
        raise ValueError("ID outside indexing range")
    old = old.astype(np.intp, copy=False)
    keep = ok[old].copy()
    draws = []
    ceiling = 0
    for key in sorted(quota):
        target = quota[key]
        existing = np.flatnonzero(keep & (group[old] == key))
        ceiling += min(len(existing), target)
        if len(existing) > target:
            drop = rng.choice(existing, len(existing) - target, replace=False)
            keep[drop] = False
        if len(existing) < target:
            pool = (group == key) & ok
            pool[old] = False
            ids = np.flatnonzero(pool)
            need = target - len(existing)
            if need > len(ids):
                raise ValueError(f"Insufficient eligible observations in stratum {key}")
            draws.append((key, rng.choice(ids, need, replace=False)))

    paired = old.copy()
    available = ~keep
    extra = []
    for key, draw in draws:
        slots = np.flatnonzero(available & (group[old] == key))
        n = min(len(draw), len(slots))
        paired[slots[:n]] = draw[:n]
        available[slots[:n]] = False
        extra.extend(draw[n:].tolist())
    if extra:
        paired[available] = rng.permutation(extra)
    if (
        not ok[paired].all()
        or len(np.unique(paired)) != len(old)
        or any(int((group[paired] == k).sum()) != v for k, v in quota.items())
        or int((paired == old).sum()) != ceiling
    ):
        raise RuntimeError("Invalid coupled assignment")
    removed = int((~ok[old]).sum())
    return Coupling(
        positions=paired,
        retained=ceiling,
        excluded=removed,
        quota_losses=len(old) - ceiling - removed,
        replacements=len(old) - ceiling,
    )
