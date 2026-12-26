"""Hand-checkable wire, optimization and information-boundary regressions."""

from dataclasses import FrozenInstanceError
from pathlib import Path
import runpy

import numpy as np
import pytest

from paper2trial.count_calibration import count_objective, fit_count_shift
from paper2trial.group_messages import (
    group_counts,
    group_indices,
    pack_counts,
    pool_features,
    restore_shift,
    unpack_counts,
)


def test_wire_vectors_and_bit_order():
    # 00 01 10 11; removing the final field leaves two low padding bits.
    counts = np.arange(4).reshape(1, -1)
    assert pack_counts(counts, 3) == bytes.fromhex("1b")
    assert pack_counts(counts[:, :3], 3) == bytes.fromhex("18")
    assert pack_counts(counts.reshape(2, 2), 3) == bytes.fromhex("1b")
    assert pack_counts(np.array([[0, 1, 2, 128]]), 128) == bytes.fromhex("00010280")
    limit = 2**63 - 1
    assert (
        unpack_counts(bytes.fromhex("fffffffffffffffe"), rows=1, groups=1, group_size=limit).item()
        == limit
    )


@pytest.mark.parametrize("width", [1, 2, 3, 7, 8, 15, 17, 128, 255, 512, 2048])
def test_arbitrary_width_and_batch_padding(width):
    x = np.random.default_rng(3).integers(width + 1, size=(3, 5))
    x[0, :2] = 0, width
    x.flags.writeable = False
    data = pack_counts(x, width)
    assert len(data) == (x.size * width.bit_length() + 7) // 8
    result = unpack_counts(data, rows=3, groups=5, group_size=width)
    np.testing.assert_array_equal(result, x)


@pytest.mark.parametrize(
    "payload,rows,groups,size",
    [
        (b"\x19", 1, 3, 3),
        (b"\xc0", 1, 1, 2),
        (b"", 1, 1, 1),
        (b"\x00\x00", 1, 1, 1),
        (b"\x00", True, 1, 1),
        (b"\x00", 1, -1, 1),
        (b"\x00", 1, 1, 2**63),
        (b"\x00", 2**64, 1, 1),
        ("0", 1, 1, 1),
    ],
)
def test_ambiguous_or_impossible_packets_are_rejected(payload, rows, groups, size):
    with pytest.raises((TypeError, ValueError)):
        unpack_counts(payload, rows=rows, groups=groups, group_size=size)


@pytest.mark.parametrize("rule", ["score", "time", "shuffle"])
def test_coordinates_return_to_the_original_order(rule):
    rng = np.random.default_rng(19)
    z = rng.integers(-2, 4, size=(6, 21)).astype(float)
    x = rng.normal(size=(6, 21, 4))
    y = z > 0
    ix = group_indices(z, 3, rule=rule, seed=12)
    base, design = pool_features(z, x, ix)
    counts = group_counts(y, ix)
    values = design[:, :, 0]
    flat = restore_shift(values, ix)
    for b in range(6):
        np.testing.assert_array_equal(np.sort(ix[b].ravel()), np.arange(21))
        for g in range(3):
            col = ix[b, g]
            np.testing.assert_array_equal(base[b, g], z[b, col])
            np.testing.assert_allclose(design[b, g], x[b, col].mean(0))
            assert counts[b, g] == y[b, col].sum()
            assert (flat[b, col] == values[b, g]).all()
    if rule == "score":
        assert np.all(np.diff(base.reshape(6, -1), axis=1) >= 0)


def test_ties_invalid_partitions_and_nonbinary_labels():
    z = np.zeros((1, 8))
    ix = group_indices(z, 2, rule="score", seed=17)
    np.testing.assert_array_equal(ix, group_indices(z, 2, rule="shuffle", seed=17))
    with pytest.raises(ValueError):
        group_indices(z, 3)
    with pytest.raises(ValueError):
        group_counts(z + 0.25, ix)
    with pytest.raises(ValueError):
        group_counts(z, np.zeros_like(ix))
    with pytest.raises(ValueError):
        restore_shift(np.ones((1, 2)), ix + 1)
    with pytest.raises(ValueError):
        pack_counts(np.array([[129]]), 128)


def test_fixed_group_shifts_match_point_labels_and_finite_differences():
    rng = np.random.default_rng(12)
    z = rng.normal(size=(3, 4, 5))
    x = rng.normal(size=(3, 4, 2))
    y = rng.integers(2, size=z.shape)
    counts = y.sum(axis=2)
    theta = np.array([-0.5, 0.75])
    obj, gradient = count_objective(theta, z, x, counts, ridge=1.5)
    logits = z + (x @ theta)[..., None]
    for labels in (y, y[..., ::-1]):
        direct = np.logaddexp(0, logits).sum() - (labels * logits).sum() + 0.75 * (theta @ theta)
        assert obj == pytest.approx(direct + (labels * z).sum())
        errors = 1 / (1 + np.exp(-logits)) - labels
        full = np.einsum("bgs,bgp->p", errors, x) + 1.5 * theta
        np.testing.assert_allclose(gradient, full, atol=1e-12)
    for i, step in enumerate(1e-5 * np.eye(len(theta))):
        plus = count_objective(theta + step, z, x, counts, ridge=1.5)[0]
        minus = count_objective(theta - step, z, x, counts, ridge=1.5)[0]
        assert gradient[i] == pytest.approx((plus - minus) / 2e-5, abs=1e-8)


def test_same_count_cannot_reconstruct_free_point_gradients():
    labels = np.array([[1, 0], [0, 1]])
    assert labels[0].sum() == labels[1].sum()
    free = 0.5 - labels
    assert free[0].sum() == free[1].sum()
    assert (free[0] != free[1]).all()


@pytest.mark.parametrize("positive", [0, 2])
def test_extreme_scores_and_collinear_columns(positive):
    z = np.array([[[-1000.0, 1000.0]]])
    x = np.ones((1, 1, 3))
    counts = np.array([[positive]])
    for value in (x, z, counts):
        value.flags.writeable = False
    fit = fit_count_shift(z, x, counts)
    assert fit.residual <= 1e-7
    assert np.isfinite(fit.objective)
    with pytest.raises(FrozenInstanceError):
        fit.steps = 5


def test_refuses_silent_nonconvergence_and_invalid_totals():
    z = np.zeros((1, 1, 20))
    x = np.ones((1, 1, 1))
    counts = np.array([[0]])
    with pytest.raises(RuntimeError):
        fit_count_shift(z, x, counts, max_steps=1)
    with pytest.raises(ValueError):
        fit_count_shift(z, x, counts, ridge=0)
    with pytest.raises(ValueError):
        fit_count_shift(z, x, counts + 21)
    with pytest.raises(TypeError):
        fit_count_shift(z, x, counts.astype(bool))
    with pytest.raises(ValueError):
        fit_count_shift(z + np.nan, x, counts)


def test_offline_example_counts_payload_and_side_information():
    demo = runpy.run_path(str(Path(__file__).parents[1] / "examples" / "group_counts.py"))
    rows = demo["example"]()
    assert [row["rule"] for row in rows] == ["time", "score", "shuffle"]
    assert [row["extra_bits_if_score_map_sent"] for row in rows] == [0, 16384, 0]
    assert all(row["count_bytes"] == 64 and row["fixed_binary_label_bytes"] == 1024 for row in rows)
    assert all(row["gradient_residual"] <= 1e-7 for row in rows)
