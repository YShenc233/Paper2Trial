"""Matched intervention tests. Records are harmless local fixtures."""

from copy import deepcopy
from dataclasses import replace
import json

import pytest

from paper2trial import interaction as ia
from paper2trial.bridge import bind, register, run_bound
from paper2trial.cli import main
from paper2trial.trials import digest
from test_bridge import setup as fixture_data, observe


ARMS = ["base", "gate", "<raw>", "extra"]
SCORES = {
    "a": ([10, 4, 40, 46], [10, 12, 10, 8]),
    "b": ([20, 21, 25, 21], [10, 11, 15, 19]),
    "c": ([10, 10, 7, 7], [10, 10, 7, 7]),
}


def setup_matrix(tmp, limit=24):
    plan, pkg, decisions, registry, project = fixture_data(tmp)
    plan = replace(
        plan,
        methods=ARMS,
        cases=list(SCORES),
        seeds=[1, 42],
        stage="confirmation",
        directions={"mae": "min", "utility": "max"},
    )
    for m in ARMS[2:]:
        registry[m] = dict(role="ablation", rationale="short", files=["trainer.py"])
    folder = tmp / "trial"
    register(bind(plan, pkg, decisions, registry, project), folder)

    def measure(job, budget):
        c, s, m = [job[k] for k in ("case", "seed", "method")]
        r = observe(job, budget)
        i = 0 if s == 1 else 1
        value = SCORES[c][i][ARMS.index(m)]
        return {
            **r,
            "house": 1 if c in "ab" else 2,
            "selection": digest([s, c]),
            "initial": digest(s),
            "metrics": {"mae": value, "utility": value / 10},
        }

    run_bound(folder, project, measure, max_jobs=limit)
    return folder


def result(tmp, folder, **kwargs):
    return ia.compare(
        folder, tmp, **{"arms": ARMS, "match": ["selection", "initial"], "unit": "house", **kwargs}
    )


def edit(folder, **fields):
    p = folder / "records.jsonl"
    rows = [json.loads(line) for line in p.read_text().splitlines()]
    rows[0].update(fields)
    p.write_text("".join(json.dumps(x) + "\n" for x in rows))


def test_sign_and_pairing(tmp_path):
    folder = setup_matrix(tmp_path)
    before = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}
    r = result(tmp_path, folder)
    a, b, c = r["cases"]
    assert a["means"] == [10, 8, 25, 27] and a["reversed_seeds"] == 2
    assert a["left"] == 2 and a["right"] == -2 and a["difference"] == 4
    assert a["left_pct"] == 20 and a["right_pct"] == -8 and a["difference_pp"] == 28
    assert a["reversed"] and not b["reversed"] and not c["reversed"]
    assert b["reversed_seeds"] == 1 and b["right"] == 0
    assert r["summary"]["cases"]["reversals"] == 1
    assert r["summary"]["cases"]["difference"]["median"] == 0
    assert r["summary"]["units"]["n"] == 2 and r["units"][0]["difference"] == 1.5
    assert r["summary"]["units"]["difference"]["mean"] == 0.75
    assert r["summary"]["cases"]["difference"]["mean"] == 1
    assert ia.verify(r, folder, tmp_path, pin=r["pin"])
    assert before == {p: p.read_bytes() for p in before}
    other = result(tmp_path, folder, metric="utility")
    assert other["cases"][0]["difference"] == pytest.approx(-0.4)
    assert other["cases"][0]["difference_pp"] == pytest.approx(-28)
    assert result(tmp_path, folder, unit=None)["summary"]["units"] == r["summary"]["cases"]


def test_swap_comparison_order(tmp_path):
    f = setup_matrix(tmp_path)
    a = result(tmp_path, f)
    b = result(tmp_path, f, arms=ARMS[2:] + ARMS[:2])
    assert a["pin"] != b["pin"]
    for x, y in zip(a["cases"], b["cases"], strict=True):
        assert x["difference"] == -y["difference"]
        assert x["difference_pp"] == -y["difference_pp"]
        assert x["reversed"] == y["reversed"]


def test_changed_receipt(tmp_path):
    f = setup_matrix(tmp_path)
    x = result(tmp_path, f)
    bad = deepcopy(x)
    bad["cases"][0]["left"] = 0
    with pytest.raises(ValueError, match="changed"):
        ia.verify(bad, f, tmp_path, pin=x["pin"])
    with pytest.raises(ValueError, match="changed"):
        ia.export(bad, tmp_path / "out")
    with pytest.raises(ValueError, match="pin"):
        ia.verify(x, f, tmp_path, pin="0" * 64)
    edit(f, metrics={"mae": 0, "utility": 0})
    with pytest.raises(ValueError, match="changed"):
        ia.verify(x, f, tmp_path, pin=x["pin"])


@pytest.mark.parametrize(
    "opt",
    [
        dict(arms=ARMS[:3]),
        dict(arms=["base"] * 4),
        dict(arms=[*ARMS[:3], "missing"]),
        dict(match="selection"),
        dict(match=[]),
        dict(match=["selection"] * 2),
        dict(match=["valid_id"]),
        dict(match=["absent"]),
        dict(metric="custom"),
        dict(unit="selection"),
        dict(unit="method"),
        dict(unit="unavailable"),
    ],
)
def test_request_errors(tmp_path, opt):
    with pytest.raises(ValueError):
        result(tmp_path, setup_matrix(tmp_path), **opt)


@pytest.mark.parametrize(
    "change",
    [
        dict(house=9),
        dict(house=True),
        dict(house=" "),
        dict(selection="d" * 64),
        dict(initial="bad"),
        dict(metrics=dict(mae=None, utility=3), unavailable={"mae": "no data"}),
        dict(valid_id="unpaired"),
    ],
)
def test_strict_rejection(tmp_path, change):
    f = setup_matrix(tmp_path)
    edit(f, **change)
    with pytest.raises(ValueError):
        result(tmp_path, f)


def test_nonpositive_base(tmp_path):
    f = setup_matrix(tmp_path)
    p = f / "records.jsonl"
    rows = [json.loads(line) for line in p.read_text().splitlines()]
    for r in rows:
        if r["method"] == "base" and r["case"] == "a":
            r["metrics"]["mae"] = 0
    p.write_text("".join(json.dumps(x) + "\n" for x in rows))
    x = result(tmp_path, f)
    s = x["summary"]["cases"]
    assert s["left_pct"] is None and s["difference_pp"] is None
    assert s["right_pct"] and s["difference"] and s["n"] == 3
    assert x["summary"]["units"]["difference_pp"] is None
    ia.export(x, tmp_path / "html")
    assert "Nonpositive" in (tmp_path / "html" / "interaction.html").read_text(encoding="utf8")


def test_incomplete_and_changed_source(tmp_path):
    f = setup_matrix(tmp_path, 23)
    with pytest.raises(ValueError, match="complete"):
        result(tmp_path, f)
    (tmp_path / "trainer.py").write_text("changed")
    with pytest.raises(ValueError):
        result(tmp_path, f)


def test_cli(tmp_path, capsys):
    f = setup_matrix(tmp_path)
    for lang in ("en", "zh"):
        target = tmp_path / lang
        args = [
            "--lang",
            lang,
            "interaction",
            str(f),
            "--project",
            str(tmp_path),
            "--arms",
            *ARMS,
            "--match",
            "selection",
            "--match",
            "initial",
            "--unit",
            "house",
            "--out",
            str(target),
        ]
        assert main(args) == 0
        summary = json.loads(capsys.readouterr().out)
        r = json.loads((target / "interaction.json").read_bytes())
        assert summary["pin"] == r["pin"] == result(tmp_path, f)["pin"]
        html = (target / "interaction.html").read_text(encoding="utf8")
        assert "&lt;raw&gt;" in html and "<raw>" not in html
        assert ("任务反向" if lang == "zh" else "Reversals") in html
        assert main(args) == 2
