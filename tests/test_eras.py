"""Permanent checks for coverage, integer apportionment and proposal integrity."""

from copy import deepcopy
from itertools import product
import json

import pytest

from paper2trial import eras
from paper2trial.cli import main


def sample(series="m"):
    periods = [
        dict(series=series, regime=k, start=s, end=e)
        for k, s, e in (("old", 0, 25), ("new", 25, 50), ("idle", 80, 90))
    ]
    blocks = [
        dict(split="train", series=series, block=str(i), start=10 * i, end=10 * i + 10, selected=int(i < 2))
        for i in range(6)
    ]
    return blocks, periods


def test_missing_mixed_unmapped_and_empty_are_distinct():
    b, t = sample()
    a = eras.audit(b, t, seed=1)
    data = a["series"]["m"]
    assert data["flagged"] == [
        dict(block="2", selected=0, reason="boundary"),
        dict(block="5", selected=0, reason="unmapped"),
    ]
    assert data["omitted"] == ["new"] and data["unobserved"] == ["idle"]
    assert data["proposal"]["counts"] == {"old": 1, "new": 1}
    assert a["summary"]["selected_flagged"] == 0
    assert data["groups"][0]["population_share"] == pytest.approx(1 / 3)
    assert data["groups"][0]["draw_share"] == 1.0
    assert a["decision"] == "inspect"
    assert a == eras.audit(reversed(b), reversed(t), seed=1)
    assert not set(data["proposal"]["blocks"]) & {"2", "5"}
    assert eras.verify(a, b, t, pin=a["pin"]) == a


def test_cut_touching_ends_and_unordered_streams():
    b, t = sample("alpha")
    c, r = sample("beta")
    b, c = b[:5], c[:5]
    for rows in (t, r):
        rows.pop()
        rows[0]["end"] = 20
        rows[1]["start"] = 20
    for rows in (b, c):
        rows[2]["selected"] = 1
    result = eras.audit(c + b, t + r)
    assert result["decision"] == "covered"
    assert not result["summary"]["boundary"] and result["summary"]["selected"] == 6
    assert all("proposal" not in entry for entry in result["series"].values())


def test_partial_interval_and_insufficient_budget():
    b, t = sample()
    b[0]["selected"] = 0
    assert eras.audit(b, t, seed=2)["series"]["m"]["proposal"]["status"] == "too_few_slots"
    for row in b:
        row["selected"] = 1
    d = eras.audit(b, t, seed=1)["series"]["m"]
    assert d["proposal"]["status"] == "insufficient_mapped_blocks" and d["selected_flagged"] == 2
    for row in b:
        row["selected"] = 0
    assert eras.audit(b, t)["series"]["m"]["groups"][0]["draw_share"] is None
    assert eras.audit(b, t, seed=0)["summary"]["infeasible"] == 1


@pytest.mark.parametrize("counts", product(range(1, 5), repeat=3))
def test_exact_quota_against_all_feasible_vectors(counts):
    groups = dict(zip(("a", "b", "c"), counts))
    by_budget = {}
    for q in product(*(range(1, c + 1) for c in counts)):
        total = sum(q)
        cost = sum((x * sum(counts) - c * total) ** 2 for x, c in zip(q, counts))
        by_budget[total] = min(by_budget.get(total, cost), cost)
    for total, best in by_budget.items():
        quota = eras.allocate(groups, total)
        assert sum(quota.values()) == total and all(1 <= quota[k] <= n for k, n in groups.items())
        assert sum((quota[k] * sum(counts) - c * total) ** 2 for k, c in groups.items()) == best
        assert quota == eras.allocate(dict(reversed(list(groups.items()))), total)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda b, t: b[0].update(split="valid"),
        lambda b, t: b[1].update(split="test"),
        lambda b, t: b[1].update(ground_truth=1),
        lambda b, t: b[0].update(end=9),
        lambda b, t: b[1].update(start=8),
        lambda b, t: b[1].update(start=False),
        lambda b, t: b[1].update(selected=True),
        lambda b, t: b[2].update(block="1"),
        lambda b, t: t[0].update(start="-1.0"),
        lambda b, t: t[1].update(series="extra"),
        lambda b, t: t[1].update(regime="old"),
        lambda b, t: t[1].update(start=24),
        lambda b, t: t[1].update(end=2**63),
        lambda b, t: t[1].update(regime=" "),
        lambda b, t: t.clear(),
        lambda b, t: b.clear(),
    ],
)
def test_reject_invalid_manifest(mutate):
    b, t = sample()
    mutate(b, t)
    with pytest.raises(ValueError):
        eras.audit(b, t)


def test_verify_rejects_tampered_choice_and_origin():
    b, t = sample()
    z = eras.audit(b, t, seed=9)
    x = deepcopy(z)
    x["series"]["m"]["proposal"]["blocks"].append("2")
    with pytest.raises(ValueError):
        eras.verify(x, b, t, pin=z["pin"])
    with pytest.raises(ValueError):
        eras.verify(z, b, t, pin="0" * 64)
    b[2]["selected"] = 1
    with pytest.raises(ValueError):
        eras.verify(z, b, t, pin=z["pin"])


def test_bilingual_cli_with_markup(tmp_path, capsys):
    blocks = tmp_path / "blocks.csv"
    periods = tmp_path / "periods.csv"
    blocks.write_text(
        "split,series,block,start,end,selected\ntrain,<b>,u,0,10,1\ntrain,<b>,v,10,20,0\n",
        encoding="utf-8-sig",
    )
    periods.write_text("series,regime,start,end\n<b>,A,0,10\n<b>,B,10,20\n", encoding="utf-8")
    for lang in ("en", "zh"):
        dst = tmp_path / lang
        args = ["--lang", lang, "eras", str(blocks), str(periods), "--out", str(dst), "--propose", "1"]
        assert main(args) == 0
        out = json.loads(capsys.readouterr().out)
        assert out["omitted"] == 1 and out["infeasible"] == 1 and out["decision"] == "inspect"
        html = (dst / "eras.html").read_text(encoding="utf8")
        assert "&lt;b&gt;" in html
        assert ("抽样漏掉" if lang == "zh" else "Omitted") in html
        assert main(args) == 2
    blocks.write_text("split,series,block,start,end,selected,selected\ntrain,m,b,0,5,0,1\n")
    with pytest.raises(ValueError):
        eras.audit_files(blocks, periods)
