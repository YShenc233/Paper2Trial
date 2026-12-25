"""Independent oracles for matching moments and typed feasibility."""

from collections import Counter
from fractions import Fraction
from itertools import combinations, combinations_with_replacement, product
import json
from pathlib import Path
import random
import pytest

from paper2trial import matching
from paper2trial.cli import main
from paper2trial.trials import digest


def graph(rows):
    return dict(
        schema=1, split="train", population="TRAIN", rounds=3, designs=[dict(name="fixed", types=rows)]
    )


def match(items):
    if not items:
        yield []
    else:
        i = items[0]
        for pos, j in enumerate(items[1:], 1):
            for rest in match(items[1:pos] + items[pos + 1 :]):
                yield [(i, j), *rest]


def data(n, flags, edges):
    degree = Counter()
    for u in range(n):
        on, off = 0, 0
        for v in range(n):
            if tuple(sorted((u, v))) in edges:
                on += flags[v]
                off += 1 - flags[v]
        degree[flags[u], on, off] += 1
    return [[*k, v] for k, v in degree.items()]


def ratio(report):
    q = Fraction(*report["fraction"])
    assert report["value"] == float(q)
    return q


@pytest.mark.parametrize("n", [2, 4, 6, 8])
def test_all_matchings(n):
    rng = random.Random(529)
    pairs = list(combinations(range(n), 2))
    draws = list(match(list(range(n))))
    for trial in range(25):
        flags = [rng.randrange(2) for _ in range(n)]
        edges = set(rng.sample(pairs, trial % (len(pairs) + 1)))
        spec = graph(data(n, flags, edges))
        z = matching.analyze(spec)["designs"][0]
        values = []
        seen = Counter()
        for draw in draws:
            active = [e for e in draw if e in edges]
            seen.update(i for e in active for i in e)
            values.append(
                [
                    len(active),
                    sum(max(flags[i], flags[j]) for i, j in active),
                    sum(flags[i] + flags[j] for i, j in active),
                ]
            )
        for index, field in enumerate(["eligible_pairs", "flagged_pairs", "flagged_items"]):
            x = [v[index] for v in values]
            m = Fraction(sum(x), len(x))
            var = sum((v - m) ** 2 for v in x) / len(x)
            assert ratio(z[field]["mean"]) == m and ratio(z[field]["variance"]) == var
            assert ratio(z[field]["total_mean"]) == 3 * m and ratio(z[field]["total_variance"]) == 3 * var
        unique = sum(flags[i] * (1 - (1 - Fraction(seen[i], len(draws))) ** 3) for i in range(n))
        assert z["distinct_flagged_items"] == pytest.approx(float(unique))
        assert z["never_eligible_flagged"] == sum(flags[i] for i in range(n) if not seen[i])
        assert z["distinct_pairs"] == pytest.approx(len(edges) * (1 - (1 - 1 / (n - 1)) ** 3))
        if not sum(flags):
            assert z["flagged_rate"] is z["distinct_fraction"] is None
        else:
            assert ratio(z["flagged_rate"]) == ratio(z["flagged_items"]["mean"]) / sum(flags)


def test_exhaustive_graph_criteria():
    # Generate literal simple graphs independently of the inequality checks.
    for n in range(1, 6):
        edges = list(combinations(range(n), 2))
        possible = set()
        for choices in product([False, True], repeat=len(edges)):
            degrees = [0] * n
            for yes, (i, j) in zip(choices, edges):
                if yes:
                    degrees[i] += 1
                    degrees[j] += 1
            possible.add(tuple(sorted(degrees)))
        for values in combinations_with_replacement(range(n + 1), n):
            if values in possible:
                matching._within(Counter(values))
            else:
                with pytest.raises(ValueError):
                    matching._within(Counter(values))


def test_exhaustive_cross_criteria():
    for n, m in ((1, 3), (2, 3), (3, 4)):
        possible = set()
        for bits in product([0, 1], repeat=n * m):
            row = tuple(sorted(sum(bits[i * m : i * m + m]) for i in range(n)))
            col = tuple(sorted(sum(bits[j::m]) for j in range(m)))
            possible.add((row, col))
        for a in combinations_with_replacement(range(m + 1), n):
            for b in combinations_with_replacement(range(n + 1), m):
                if (a, b) in possible:
                    matching._across(Counter(a), Counter(b))
                else:
                    with pytest.raises(ValueError):
                        matching._across(Counter(a), Counter(b))


@pytest.mark.parametrize(
    "rows",
    [
        None,
        [],
        {},
        [[0, 1, 1, 0]],
        [[0, 0, 0, 3]],
        [[0, 0, 0, 2], [0, 0, 0, 2]],
        [[True, 0, 0, 2]],
        [[0, 0, 0, 1], [1, 0, 1, 1]],
        [[0, 0, 2, 2]],
        [[2, 0, 0, 2]],
        [[0, 0, 0]],
        [[0, -1, 0, 2]],
        [[1, 0, 0, 2**62], [0, 0, 0, 2**62]],
        [[1, 0, 1, 2], [0, 1, 0, 1], [0, 0, 0, 1]],
        [[1, 0, 2, 1], [1, 0, 0, 1], [0, 2, 0, 1], [0, 0, 0, 1]],
    ],
)
def test_reject_invalid(rows):
    with pytest.raises(ValueError):
        matching.analyze(graph(rows))


@pytest.mark.parametrize(
    "key,val",
    [
        ("split", "test"),
        ("schema", True),
        ("rounds", 0),
        ("rounds", 1.5),
        ("population", ""),
        ("designs", []),
    ],
)
def test_plan(key, val):
    with pytest.raises(ValueError):
        matching.analyze(dict(graph([[0, 0, 1, 2]]), **{key: val}))


def test_mismatched_designs():
    for other in [
        dict(name="another", types=[[1, 0, 0, 2]]),
        dict(name="another", types=[[0, 0, 0, 4]]),
        dict(name="fixed", types=[[0, 0, 0, 2]]),
    ]:
        p = graph([[0, 0, 0, 2]])
        p["designs"].append(other)
        with pytest.raises(ValueError):
            matching.analyze(p)


def test_sparse_large_population():
    n = 10**15
    p = graph([[1, 0, 1, 1], [0, 1, 0, 1], [0, 0, 0, n - 2]])
    z = matching.analyze(p)["designs"][0]
    assert ratio(z["flagged_rate"]) == Fraction(1, n - 1)
    assert 2.999e-15 < z["distinct_fraction"] < 3.001e-15
    n = 2**53
    z = matching.analyze(graph([[1, n - 1, 0, n]]))["designs"][0]
    assert ratio(z["eligible_pairs"]["mean"]) == n // 2
    assert ratio(z["flagged_items"]["variance"]) == 0


def test_example_and_cli(tmp_path):
    src = Path(__file__).parents[1] / "examples/matching.json"
    cfg = json.loads(src.read_bytes())
    value = matching.analyze(cfg)
    left, right = value["designs"]
    assert ratio(left["flagged_items"]["variance"]) == Fraction(4, 25)
    assert left["distinct_flagged_items"] == pytest.approx(0.9984)
    assert ratio(right["flagged_items"]["mean"]) == 2
    assert value["pin"] == digest({k: v for k, v in value.items() if k != "pin"})
    cfg["population"] = cfg["designs"][0]["name"] = "<img src=x onerror=alert(1)>"
    f = tmp_path / "in.json"
    f.write_text(json.dumps(cfg), encoding="utf8")
    for lang in ("en", "zh"):
        root = tmp_path / lang
        assert main(["--lang", lang, "matching", str(f), "--out", str(root)]) == 0
        assert json.loads((root / "matching.json").read_bytes()) == matching.analyze(cfg)
        assert "<img src=x" not in (root / "matching.html").read_text(encoding="utf8")
    f.write_text('{"schema":1,"schema":1}', encoding="utf8")
    assert main(["matching", str(f), "--out", str(tmp_path / "bad")]) == 2
    assert not (tmp_path / "bad").exists()
