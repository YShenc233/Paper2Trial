"""Pure NumPy grouping and unambiguous fixed-width count messages."""

from __future__ import annotations

import numbers

import numpy as np


_MAX_MESSAGE_VALUES = 10_000_000
_MAX_MESSAGE_BITS = 80_000_000
_POOL_CHUNK = 256


def _real_array(name: str, value: np.ndarray, ndim: int) -> np.ndarray:
    if not isinstance(value, np.ndarray):
        raise TypeError(f"{name} must be a NumPy array")
    if value.dtype.kind not in "iuf" or value.dtype.kind == "b":
        raise TypeError(f"{name} must contain real, non-boolean numbers")
    if value.ndim != ndim or any(size < 1 for size in value.shape):
        raise ValueError(f"{name} must be a non-empty {ndim}-dimensional array")
    try:
        result = value.astype(np.float64, copy=False)
    except (OverflowError, TypeError, ValueError) as error:
        raise ValueError(f"{name} cannot be represented as float64") from error
    if not np.isfinite(result).all():
        raise ValueError(f"{name} must be finite after float64 conversion")
    return result


def _positive_integer(name: str, value: object) -> int:
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, numbers.Integral):
        raise TypeError(f"{name} must be an integer")
    result = int(value)
    if result < 1:
        raise ValueError(f"{name} must be positive")
    return result


def _seed(value: object) -> int:
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, numbers.Integral):
        raise TypeError("seed must be an integer")
    result = int(value)
    if result < 0 or result >= 2**64:
        raise ValueError("seed must be in [0, 2**64)")
    return result


def _indices(value: np.ndarray, batch: int, length: int) -> np.ndarray:
    if not isinstance(value, np.ndarray) or value.dtype != np.dtype(np.int64):
        raise TypeError("indices must be an int64 NumPy array")
    if value.ndim != 3 or value.shape[0] != batch or value.shape[1] < 1 or value.shape[2] < 1:
        raise ValueError("indices must have shape [B, G, S]")
    if value.shape[1] * value.shape[2] != length:
        raise ValueError("indices must cover exactly T positions per row")
    if np.any(value < 0) or np.any(value >= length):
        raise ValueError("indices contain an out-of-range position")
    ordered = np.sort(value.reshape(batch, length), axis=1)
    if np.any(ordered != np.arange(length, dtype=np.int64)[None, :]):
        raise ValueError("each indices row must be a permutation of 0..T-1")
    return value


def group_indices(
    offsets: np.ndarray,
    groups: object,
    *,
    rule: str = "time",
    seed: object = 1,
) -> np.ndarray:
    """Return equal-size groups of time coordinates with shape ``[B, G, S]``."""

    scores = _real_array("offsets", offsets, 2)
    group_count = _positive_integer("groups", groups)
    fixed_seed = _seed(seed)
    batch, length = scores.shape
    if group_count > length or length % group_count:
        raise ValueError("groups must not exceed T and must divide T exactly")
    if rule not in ("time", "score", "shuffle"):
        raise ValueError("rule must be 'time', 'score', or 'shuffle'")

    if rule == "time":
        flat = np.broadcast_to(np.arange(length, dtype=np.int64), (batch, length)).copy()
    else:
        permutation = np.random.default_rng(fixed_seed).permutation(length).astype(np.int64)
        if rule == "shuffle":
            flat = np.broadcast_to(permutation, (batch, length)).copy()
        else:
            tie_rank = np.empty(length, dtype=np.int64)
            tie_rank[permutation] = np.arange(length, dtype=np.int64)
            flat = np.lexsort((np.broadcast_to(tie_rank, scores.shape), scores), axis=1)
            flat = flat.astype(np.int64, copy=False)
    return flat.reshape(batch, group_count, length // group_count)


def group_counts(labels: np.ndarray, indices: np.ndarray) -> np.ndarray:
    """Count exact binary labels in each group."""

    if not isinstance(labels, np.ndarray):
        raise TypeError("labels must be a NumPy array")
    if labels.ndim != 2 or any(size < 1 for size in labels.shape):
        raise ValueError("labels must have non-empty shape [B, T]")
    if labels.dtype.kind == "b":
        binary = labels
    elif labels.dtype.kind in "iuf":
        try:
            finite = np.isfinite(labels).all()
        except TypeError as error:
            raise TypeError("labels must contain bool or exact 0/1 numbers") from error
        if not finite or np.any((labels != 0) & (labels != 1)):
            raise ValueError("numeric labels must contain exact 0 or 1 values")
        binary = labels.astype(np.bool_, copy=False)
    else:
        raise TypeError("labels must contain bool or exact 0/1 numbers")
    checked = _indices(indices, labels.shape[0], labels.shape[1])
    flat = checked.reshape(labels.shape)
    selected = np.take_along_axis(binary, flat, axis=1)
    return selected.reshape(checked.shape).sum(axis=2, dtype=np.int64)


def pool_features(
    offsets: np.ndarray,
    features: np.ndarray,
    indices: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Gather point offsets and average original feature values within each group."""

    scores = _real_array("offsets", offsets, 2)
    design = _real_array("features", features, 3)
    if design.shape[:2] != scores.shape:
        raise ValueError("features must have shape [B, T, P] matching offsets")
    checked = _indices(indices, scores.shape[0], scores.shape[1])
    batch, group_count, group_size = checked.shape
    gathered_scores = np.empty(checked.shape, dtype=np.float64)
    pooled = np.empty((batch, group_count, design.shape[2]), dtype=np.float64)
    for start in range(0, batch, _POOL_CHUNK):
        stop = min(start + _POOL_CHUNK, batch)
        flat = checked[start:stop].reshape(stop - start, scores.shape[1])
        gathered_scores[start:stop] = np.take_along_axis(scores[start:stop], flat, axis=1).reshape(
            stop - start, group_count, group_size
        )
        gathered = np.take_along_axis(design[start:stop], flat[:, :, None], axis=1)
        grouped = gathered.reshape(stop - start, group_count, group_size, design.shape[2])
        with np.errstate(over="raise", invalid="raise"):
            try:
                pooled[start:stop] = grouped.mean(axis=2, dtype=np.float64)
            except FloatingPointError as error:
                raise ValueError("feature group mean overflowed float64") from error
    if not np.isfinite(pooled).all():
        raise ValueError("feature group mean is non-finite")
    return gathered_scores, pooled


def restore_shift(shift: np.ndarray, indices: np.ndarray) -> np.ndarray:
    """Restore one finite group shift to each original time coordinate."""

    values = _real_array("shift", shift, 2)
    if not isinstance(indices, np.ndarray) or indices.ndim != 3:
        raise TypeError("indices must be a three-dimensional int64 NumPy array")
    length = indices.shape[1] * indices.shape[2]
    checked = _indices(indices, values.shape[0], length)
    if values.shape[1] != checked.shape[1]:
        raise ValueError("shift group dimension must match indices")
    result = np.empty((values.shape[0], checked.shape[1] * checked.shape[2]), dtype=np.float64)
    flat = checked.reshape(result.shape)
    expanded = np.repeat(values, checked.shape[2], axis=1)
    np.put_along_axis(result, flat, expanded, axis=1)
    return result


def _count_matrix(value: np.ndarray, group_size: int) -> np.ndarray:
    if not isinstance(value, np.ndarray):
        raise TypeError("counts must be a NumPy array")
    if value.dtype.kind not in "iu" or value.dtype.kind == "b":
        raise TypeError("counts must have a non-boolean integer dtype")
    if value.ndim != 2 or any(size < 1 for size in value.shape):
        raise ValueError("counts must have non-empty shape [B, G]")
    if value.size > _MAX_MESSAGE_VALUES:
        raise ValueError("counts message is too large")
    if np.any(value < 0) or np.any(value > group_size):
        raise ValueError("counts must be in [0, group_size]")
    return value.astype(np.int64, copy=False)


def pack_counts(counts: np.ndarray, group_size: object) -> bytes:
    """Pack row-major counts MSB-first with padding only at the final low bits."""

    size = _positive_integer("group_size", group_size)
    if size > np.iinfo(np.int64).max:
        raise ValueError("group_size must fit in int64")
    values = _count_matrix(counts, size)
    width = size.bit_length()
    if values.size > _MAX_MESSAGE_BITS // width:
        raise ValueError("packed message is too large")
    output = bytearray((values.size * width + 7) // 8)
    bit_position = 0
    for raw in values.flat:
        number = int(raw)
        for bit in range(width - 1, -1, -1):
            if number & (1 << bit):
                output[bit_position // 8] |= 1 << (7 - bit_position % 8)
            bit_position += 1
    return bytes(output)


def unpack_counts(
    payload: bytes,
    *,
    rows: object,
    groups: object,
    group_size: object,
) -> np.ndarray:
    """Decode and validate one fixed-width, row-major, MSB-first count message."""

    if not isinstance(payload, bytes):
        raise TypeError("payload must be bytes")
    row_count = _positive_integer("rows", rows)
    group_count = _positive_integer("groups", groups)
    size = _positive_integer("group_size", group_size)
    if size > np.iinfo(np.int64).max:
        raise ValueError("group_size must fit in int64")
    if row_count > _MAX_MESSAGE_VALUES // group_count:
        raise ValueError("declared message dimensions are too large")
    count = row_count * group_count
    width = size.bit_length()
    if count > _MAX_MESSAGE_BITS // width:
        raise ValueError("declared packed message is too large")
    total_bits = count * width
    expected_bytes = (total_bits + 7) // 8
    if len(payload) != expected_bytes:
        raise ValueError("payload length does not match declared dimensions")
    padding = expected_bytes * 8 - total_bits
    if padding and payload[-1] & ((1 << padding) - 1):
        raise ValueError("payload has non-zero low padding bits")

    values: list[int] = []
    bit_position = 0
    for _ in range(count):
        number = 0
        for _ in range(width):
            byte = payload[bit_position // 8]
            number = (number << 1) | ((byte >> (7 - bit_position % 8)) & 1)
            bit_position += 1
        if number > size:
            raise ValueError("payload contains a count larger than group_size")
        values.append(number)
    return np.asarray(values, dtype=np.int64).reshape(row_count, group_count)
