"""Strongly convex calibration of group-shared logit shifts from group counts."""

from __future__ import annotations

from dataclasses import dataclass
import math
import numbers

import numpy as np


_MAX_OFFSET_ELEMENTS = 8_000_000
_MAX_DESIGN_ELEMENTS = 2_000_000
_MAX_FEATURES = 256
_MAX_STEPS = 10_000
_BACKTRACK_STEPS = 60


@dataclass(frozen=True)
class CountFit:
    """Immutable fitted parameters and their first-order certificate."""

    theta: tuple[float, ...]
    residual: float
    steps: int
    objective: float


def _positive_real(name: str, value: object) -> float:
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, numbers.Real):
        raise TypeError(f"{name} must be a positive finite real scalar")
    try:
        result = float(value)
    except (OverflowError, TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be representable as float64") from exc
    if not math.isfinite(result) or result <= 0.0:
        raise ValueError(f"{name} must be a positive finite real scalar")
    return result


def _step_limit(value: object) -> int:
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, numbers.Integral):
        raise TypeError("max_steps must be a positive integer")
    result = int(value)
    if result < 1 or result > _MAX_STEPS:
        raise ValueError(f"max_steps must be in [1, {_MAX_STEPS}]")
    return result


def _problem(
    offsets: object, pooled: object, counts: object
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    if not isinstance(offsets, np.ndarray) or offsets.dtype != np.dtype(np.float64):
        raise TypeError("offsets must be a float64 numpy.ndarray")
    if offsets.ndim != 3 or min(offsets.shape, default=0) < 1:
        raise ValueError("offsets must have non-empty shape [B, G, S]")
    if offsets.size > _MAX_OFFSET_ELEMENTS:
        raise ValueError(f"offsets may contain at most {_MAX_OFFSET_ELEMENTS} elements")
    if not np.isfinite(offsets).all() or np.any(np.abs(offsets) > 1.0e300):
        raise ValueError("offsets must be finite with absolute value at most 1e300")

    if not isinstance(pooled, np.ndarray) or pooled.dtype != np.dtype(np.float64):
        raise TypeError("pooled must be a float64 numpy.ndarray")
    if pooled.ndim != 3 or min(pooled.shape, default=0) < 1:
        raise ValueError("pooled must have non-empty shape [B, G, P]")
    if pooled.shape[:2] != offsets.shape[:2]:
        raise ValueError("pooled must share the [B, G] dimensions of offsets")
    if pooled.shape[2] > _MAX_FEATURES or pooled.size > _MAX_DESIGN_ELEMENTS:
        raise ValueError("pooled exceeds the supported feature or element limit")
    if not np.isfinite(pooled).all() or np.any(np.abs(pooled) > 1.0e100):
        raise ValueError("pooled must be finite with absolute value at most 1e100")

    if not isinstance(counts, np.ndarray) or counts.dtype.kind not in "iu":
        raise TypeError("counts must be a non-boolean integer numpy.ndarray")
    if counts.dtype == np.dtype(np.bool_):
        raise TypeError("counts must be integer counts, not booleans")
    if counts.shape != offsets.shape[:2]:
        raise ValueError("counts must have shape [B, G]")
    group_size = offsets.shape[2]
    if np.any(counts < 0) or np.any(counts > group_size):
        raise ValueError("counts must lie between zero and the group size")
    return offsets, pooled, counts.astype(np.float64, copy=False)


def _vector(theta: object, width: int) -> np.ndarray:
    if not isinstance(theta, np.ndarray) or theta.dtype != np.dtype(np.float64):
        raise TypeError("theta must be a float64 numpy.ndarray")
    if theta.shape != (width,):
        raise ValueError("theta must have shape [P]")
    if not np.isfinite(theta).all() or np.any(np.abs(theta) > 1.0e100):
        raise ValueError("theta must be finite with absolute value at most 1e100")
    return theta


def _probability(value: np.ndarray) -> np.ndarray:
    magnitude = np.exp(-np.abs(value))
    return np.where(value >= 0.0, 1.0 / (1.0 + magnitude), magnitude / (1.0 + magnitude))


def _terms(
    theta: np.ndarray,
    offsets: np.ndarray,
    pooled: np.ndarray,
    counts: np.ndarray,
    ridge: float,
) -> tuple[float, np.ndarray, np.ndarray, np.ndarray]:
    correction = pooled @ theta
    corrected = offsets + correction[..., None]
    if not np.isfinite(corrected).all():
        raise ArithmeticError("theta produces non-finite corrected logits")
    probabilities = _probability(corrected)
    group_gradient = np.sum(probabilities, axis=2, dtype=np.float64) - counts
    gradient = np.einsum("bg,bgp->p", group_gradient, pooled, optimize=True) + ridge * theta
    objective = np.sum(np.logaddexp(0.0, corrected), dtype=np.float64)
    objective -= np.sum(counts * correction, dtype=np.float64)
    objective += 0.5 * ridge * float(theta @ theta)
    if not math.isfinite(float(objective)) or not np.isfinite(gradient).all():
        raise ArithmeticError("objective or gradient is not finite")
    return float(objective), gradient, probabilities, correction


def count_objective(
    theta: np.ndarray,
    offsets: np.ndarray,
    pooled: np.ndarray,
    counts: np.ndarray,
    *,
    ridge: object = 1.0,
) -> tuple[float, np.ndarray]:
    """Return the exact count objective and its analytic gradient."""

    base, design, totals = _problem(offsets, pooled, counts)
    penalty = _positive_real("ridge", ridge)
    vector = _vector(theta, design.shape[2])
    objective, gradient, _, _ = _terms(vector, base, design, totals, penalty)
    return objective, gradient.copy()


def fit_count_shift(
    offsets: np.ndarray,
    pooled: np.ndarray,
    counts: np.ndarray,
    *,
    ridge: object = 1.0,
    tolerance: object = 1.0e-7,
    max_steps: object = 80,
) -> CountFit:
    """Fit the unique ridge-regularized group-shared shift by damped Newton steps."""

    base, design, totals = _problem(offsets, pooled, counts)
    penalty = _positive_real("ridge", ridge)
    target = _positive_real("tolerance", tolerance)
    limit = _step_limit(max_steps)
    width = design.shape[2]
    theta = np.zeros(width, dtype=np.float64)
    steps = 0

    for _ in range(limit):
        objective, gradient, probabilities, correction = _terms(
            theta, base, design, totals, penalty
        )
        residual = float(np.max(np.abs(gradient)))
        if residual <= target:
            break
        weights = np.sum(probabilities * (1.0 - probabilities), axis=2, dtype=np.float64)
        hessian = penalty * np.eye(width, dtype=np.float64)
        hessian += np.einsum("bg,bgp,bgq->pq", weights, design, design, optimize=True)
        if not np.isfinite(hessian).all():
            raise ArithmeticError("Newton Hessian is not finite")
        try:
            step = np.linalg.solve(hessian, gradient)
        except np.linalg.LinAlgError as exc:
            raise RuntimeError("Newton system could not be solved") from exc
        directional = float(gradient @ step)
        if not math.isfinite(directional) or directional <= 0.0:
            raise RuntimeError("Newton direction is not a finite descent direction")

        rate = 1.0
        accepted = False
        corrected = base + correction[..., None]
        for _ in range(_BACKTRACK_STEPS):
            trial = theta - rate * step
            group_delta = design @ (trial - theta)
            point_delta = np.logaddexp(0.0, corrected + group_delta[..., None])
            point_delta -= np.logaddexp(0.0, corrected)
            softplus_delta = float(np.sum(point_delta, dtype=np.float64))
            count_delta = -float(np.sum(totals * group_delta, dtype=np.float64))
            ridge_delta = 0.5 * penalty * float((trial + theta) @ (trial - theta))
            change = softplus_delta + count_delta + ridge_delta
            roundoff = 64.0 * np.finfo(np.float64).eps * (
                1.0 + abs(softplus_delta) + abs(count_delta) + abs(ridge_delta)
            )
            if math.isfinite(change) and change <= -1.0e-4 * rate * directional + roundoff:
                theta = trial
                steps += 1
                accepted = True
                break
            rate *= 0.5
        if not accepted:
            if residual <= target:
                break
            raise RuntimeError("count calibration line search failed before reaching tolerance")
    objective, gradient, _, _ = _terms(theta, base, design, totals, penalty)
    residual = float(np.max(np.abs(gradient)))
    if not math.isfinite(residual) or residual > target:
        raise RuntimeError("count calibration did not reach its KKT tolerance within max_steps")
    return CountFit(
        theta=tuple(float(value) for value in theta),
        residual=residual,
        steps=steps,
        objective=objective,
    )
