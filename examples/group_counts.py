"""Run an offline label-budget comparison on invented signals. No files or network."""

import json
import math

import numpy as np

from paper2trial.count_calibration import fit_count_shift
from paper2trial.group_messages import (
    group_counts,
    group_indices,
    pack_counts,
    pool_features,
    restore_shift,
    unpack_counts,
)


def meter(labels, offsets, groups, rule):
    indices = group_indices(offsets, groups, rule=rule)
    return pack_counts(group_counts(labels, indices), indices.shape[2])


def calibrate(payload, offsets, features, groups, rule):
    """This function has no argument for per-tick labels."""
    indices = group_indices(offsets, groups, rule=rule)
    rows, _, size = indices.shape
    counts = unpack_counts(payload, rows=rows, groups=groups, group_size=size)
    z, design = pool_features(offsets, features, indices)
    return fit_count_shift(z, design, counts)


def predict(fit, offsets, features, groups, rule):
    """No label counts from the new windows are needed at inference."""
    indices = group_indices(offsets, groups, rule=rule)
    _, design = pool_features(offsets, features, indices)
    return offsets + restore_shift(design @ fit.theta, indices)


def example():
    rng = np.random.default_rng(7)
    rows, width, groups = 16, 512, 4
    base = rng.normal(-3.0, 1.0, size=(rows + 5, width))
    context = rng.uniform(-1, 1, size=base.shape)
    inputs = np.stack([np.ones_like(base), context], axis=-1)
    probability = 1 / (1 + np.exp(-(base + 0.7 + context)))
    labels = rng.random(size=probability.shape) < probability
    frozen = {}
    for rule in ("time", "score", "shuffle"):
        payload = meter(labels[:rows], base[:rows], groups, rule)
        fit = calibrate(payload, base[:rows], inputs[:rows], groups, rule)
        scores = predict(fit, base[rows:], inputs[rows:], groups, rule)
        # Sending a group ID per tick is a *different* deployment assumption.
        extra = rows * width * math.ceil(math.log2(groups)) if rule == "score" else 0
        frozen[rule] = (scores, len(payload), extra, fit.residual)
    target = labels[rows:]
    return [
        dict(
            rule=rule,
            count_bytes=nbytes,
            fixed_binary_label_bytes=rows * width // 8,
            extra_bits_if_score_map_sent=extra,
            gradient_residual=float(residual),
            synthetic_log_loss=float(np.logaddexp(0.0, np.where(target, -z, z)).mean()),
        )
        for rule, (z, nbytes, extra, residual) in frozen.items()
    ]


if __name__ == "__main__":
    print(json.dumps(example(), allow_nan=False, indent=2))
