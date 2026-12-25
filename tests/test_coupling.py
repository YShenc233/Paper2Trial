import itertools
from collections import Counter
import numpy as np
import pytest

from paper2trial.coupling import pair_sample


def paired(ids, ok, groups, quota, seed=1):
    return pair_sample(ids, ok, groups, quota, split="train", seed=seed)


def test_support_is_maximal_over_all_feasible_assignments():
    group = np.asarray([0, 0, 0, 1, 1, 1], dtype="int8")
    quota = {0: 1, 1: 2}
    for old in itertools.combinations(range(6), 3):
        for ok in itertools.product([False, True], repeat=6):
            choices = [
                ids
                for ids in itertools.combinations(np.flatnonzero(ok), 3)
                if Counter(group[list(ids)]) == quota
            ]
            if not choices:
                with pytest.raises(ValueError, match="Insufficient"):
                    paired(old, ok, group, quota)
                continue
            s = paired(old, ok, group, quota)
            best = max(len(set(ids) & set(old)) for ids in choices)
            assert s.retained == best == sum(a == b for a, b in zip(s.positions, old))
            assert s.excluded + s.quota_losses == s.replacements == 3 - best
            assert tuple(sorted(s.positions)) in choices


def test_uniform_set_law_for_restriction_and_changing_quota():
    # Average across all possible old sets and independent completion coins
    # on a tiny domain. Ordering is a separate deliberate treatment.
    freq = Counter()
    for a, b in itertools.product(itertools.combinations(range(4), 2), range(4, 7)):
        for seed in range(150):
            sample = paired(
                [*a, b], [True, True, True, False, True, True, True], [0] * 4 + [1] * 3, {0: 1, 1: 2}, seed
            )
            freq[tuple(sorted(sample.positions))] += 1
    assert len(freq) == 9
    expected = sum(freq.values()) / 9
    assert all(abs(n - expected) < expected * 0.16 for n in freq.values())


def test_moving_one_slot_preserves_others_and_has_no_overflow():
    ok = np.ones(400, dtype=bool)
    ok[:399] = False
    ok[1] = True
    original = np.array([0, 1], dtype="uint8")
    rule = dict(eligible=ok, strata=np.zeros(len(ok), dtype="int8"), quota={0: 2}, split="train", seed=0)
    result = pair_sample(original, **rule)
    assert list(result.positions) == [399, 1]
    assert original.tolist() == [0, 1]
    assert result.excluded == result.retained == 1


@pytest.mark.parametrize(
    "field,bad",
    [
        ("original", [1, 1]),
        ("original", [1, -1]),
        ("original", [1, 5]),
        ("original", [0.1, 1]),
        ("eligible", [0, 1, 0]),
        ("quota", {0: 1}),
        ("quota", {0: True, 1: 1}),
        ("strata", [0, 1]),
        ("seed", True),
        ("split", "valid"),
    ],
)
def test_invalid(field, bad):
    q = dict(
        original=[1, 2],
        eligible=[False, True, True],
        strata=[0, 0, 1],
        quota={0: 1, 1: 1},
        seed=1,
        split="train",
    )
    q[field] = bad
    with pytest.raises(ValueError):
        pair_sample(**q)
