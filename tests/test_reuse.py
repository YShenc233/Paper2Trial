"""Validation coordinates, exposure history and pre-existing decisions."""

import copy
from dataclasses import asdict
import json
import random

import pytest

from paper2trial.cli import main
from paper2trial.reuse import audit, export, inspect
from paper2trial.trials import Plan, digest, review


def prepare(name, windows, *, axis="power", seeds=(1,), valid=None):
    plan = Plan(
        name,
        "Lower error",
        "Higher error",
        "base",
        ["base", "new", "placebo"],
        list(windows),
        list(seeds),
        "mae",
        {"mae": "min"},
        {"epochs": 4},
        1,
        0,
        stage="confirmation" if len(seeds) > 1 else "exploration",
        diagnostic_only=["placebo"],
    )
    cases = {
        case: dict(axis=axis, valid_id=valid or name + case, ranges=ranges)
        for case, ranges in windows.items()
    }
    rows = [
        dict(
            j,
            train_id="origin",
            valid_id=cases[j["case"]]["valid_id"],
            seconds=1,
            status="ok",
            test_read=False,
            input="meter",
            target="load",
            metrics={"mae": 1.5 if j["method"] == "base" else 1.0},
        )
        for j in plan.jobs()
    ]
    return (plan, rows), dict(name=name, plan=plan.pin, focus="new", cases=cases)


def fixture(*items):
    return dict(schema=1, measure="samples", studies=[s for _, s in items]), [p for p, _ in items]


def example():
    return fixture(
        prepare("first", {"a": [["U", 0, 2], ["U", 2, 5], ["U", 3, 5]], "b": [["U", 4, 7]]}),
        prepare("second", {"renamed": [["U", 4, 10], ["V", 0, 2]]}, seeds=(1, 2, 3)),
        prepare("third", {"again": [["U", 3, 8]]}),
    )


def run(spec, panels):
    return audit(spec, panels, pin=digest(spec))


def test_overlaps_across_plans_and_cases():
    spec, panels = example()
    result = run(spec, panels)
    t = result["totals"]
    assert t["distinct_units"] == 2 and t["distinct_coordinates"] == 12
    assert t["gross"] == 20 and t["prior"] == 8 and t["repeated_coordinates"] == 5
    assert t["within_study_excess"] == 1 and t["new_units"] == 2
    assert result["length_by_study_count"] == {"1": 7, "2": 2, "3": 3}
    assert t["diagnostic_scored"] == 3 and t["scored"] == 18
    assert t["complete_focus_pairs"] == 4 and t["observed_cases"] == 4
    assert [z["flag"] for z in result["studies"]] == ["first_in_list", "partly_reused", "all_reused"]
    a, b, c = result["studies"]
    assert [r["category"] for r in b["units"]] == ["partial", "first_unit"]
    assert c["units"][0]["category"] == "full"
    assert b["counts"]["prior"] == 3 and b["counts"]["first_coordinates"] == 5
    assert c["cases"][0]["scores"]["new"] == 1
    assert a["cases"][1]["comparison_to_prior"][0]["prior"] == 0
    for row, (plan, records) in zip(result["studies"], panels):
        assert row["registered"] == review(plan, records)["methods"][0]
        records.reverse()
    assert result == run(spec, panels)
    rev = run(dict(spec, studies=spec["studies"][::-1]), panels[::-1])
    assert rev["pin"] != result["pin"] and rev["length_by_study_count"] == result["length_by_study_count"]
    assert rev["totals"]["prior"] == 8


def test_half_open_and_axis():
    result = run(
        *fixture(
            prepare("a", {"x": [["U", 7, 9]]}),
            prepare("b", {"y": [["U", 9, 14]]}),
            prepare("c", {"z": [["U", 7, 15]]}, axis="events"),
        )
    )
    a, b, c = result["studies"]
    assert b["flag"] == c["flag"] == "units_reused"
    assert b["units"][0]["category"] == "disjoint" and b["units"][0]["gap"] == 0
    assert c["units"][0]["category"] == "other_axis"
    assert result["totals"]["distinct_coordinates"] == 15


def test_only_diagnostic_record_is_prior_use():
    spec, panels = example()
    rows = panels[0][1]
    rows[:] = [r for r in rows if r["case"] == "a"]
    for r in rows:
        if r["method"] != "placebo":
            r.update(status="failed" if r["method"] == "base" else "stopped", reason="aborted")
    a, b, c = run(spec, panels)["studies"]
    assert not a["cases"][1]["observed"] and not a["counts"]["complete_focus_pairs"]
    assert a["counts"]["eligible_scored"] == 0 and a["counts"]["scored"] == 1
    assert a["counts"]["missing"] == 3 and a["counts"]["failed"] == a["counts"]["stopped"] == 1
    assert b["counts"]["prior"] == 1
    assert a["registered"]["decision"] == review(*panels[0])["methods"][0]["decision"]
    rows.clear()
    assert run(spec, panels)["studies"][1]["counts"]["prior"] == 0
    for _, rows in panels:
        rows.clear()
    out = run(spec, panels)
    assert out["guidance"] == "no_scores" and out["length_by_study_count"] == {}


def test_identifiers_do_not_override_coordinates():
    a = prepare("one", {"x": [["U", 0, 3]]}, valid="id")
    b = prepare("two", {"y": [["U", 0, 2], ["U", 2, 3]]}, valid="id")
    assert run(*fixture(a, b))["totals"]["prior"] == 3
    for c in (
        prepare("three", {"x": [["V", 0, 3]]}, valid="id"),
        prepare("four", {"x": [["U", 0, 4]]}, valid="id"),
    ):
        with pytest.raises(ValueError, match="different coordinates"):
            run(*fixture(a, c))


@pytest.mark.parametrize(
    "fault",
    [
        "id",
        "diagnostic",
        "control",
        "duplicate",
        "mismatch",
        "test",
        "budget",
        "case",
        "schema",
        "control_char",
        "extra",
        "interval",
        "bool",
        "type",
        "name",
    ],
)
def test_refuses_corruption(fault):
    spec, panels = example()
    first = spec["studies"][0]
    row = panels[0][1][0]
    case = first["cases"]["a"]
    if fault == "id":
        case["valid_id"] = "alien"
    if fault == "diagnostic":
        first["focus"] = "placebo"
    if fault == "control":
        first["focus"] = "base"
    if fault == "duplicate":
        panels[1] = panels[0]
        spec["studies"][1]["plan"] = first["plan"]
    if fault == "mismatch":
        first["plan"] = "different"
    if fault == "test":
        row["test_read"] = True
    if fault == "budget":
        row["budget_id"] = "wrong"
    if fault == "case":
        first["cases"].pop("a")
    if fault == "schema":
        spec["schema"] = True
    if fault == "control_char":
        case["axis"] = "u\n"
    if fault == "extra":
        case["note"] = "unknown"
    if fault == "interval":
        case["ranges"] = [["a", 4, 4]]
    if fault == "bool":
        case["ranges"] = [["a", 0, True]]
    if fault == "type":
        case["ranges"] = None
    if fault == "name":
        first["name"] = "second"
    with pytest.raises(ValueError):
        run(spec, panels)


def test_declared_order_and_pin():
    spec, panels = example()
    with pytest.raises(ValueError):
        audit(spec, panels, pin="wrong")
    with pytest.raises(ValueError):
        run(spec, panels[::-1])
    with pytest.raises(ValueError):
        run(spec, panels[1:])
    with pytest.raises(ValueError):
        run(dict(spec, studies=spec["studies"][:1]), panels[:1])


def test_compare_sweep_to_explicit_coordinates():
    gen = random.Random(86)
    items = []
    cells = []
    for i in range(31):
        windows = {}
        unitset = set()
        for j in range(1 + i % 3):
            rows = []
            for _ in range(8):
                u = gen.choice(["a", "b"])
                start = gen.randrange(28)
                end = start + gen.randrange(1, 15)
                rows.append([u, start, end])
                unitset.update((u, t) for t in range(start, end))
            windows[str(j)] = rows
        cells.append(unitset)
        items.append(prepare(str(i), windows))
    result = run(*fixture(*items))
    seen = set()
    for study, closed in zip(result["studies"], cells):
        assert len(seen & closed) == study["counts"]["prior"]
        seen.update(closed)
    expected = {}
    for x in seen:
        k = str(sum(x in c for c in cells))
        expected[k] = expected.get(k, 0) + 1
    assert result["length_by_study_count"] == expected


def test_cli_and_manifest(tmp_path):
    spec, panels = example()
    spec["measure"] = "<script>alert(7)</script>"
    spec["studies"][0]["name"] = "<bad>"
    original = copy.deepcopy(spec)
    expected = run(spec, panels)
    assert spec == original
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec), encoding="utf8")
    folders = []
    for i, (plan, rows) in enumerate(panels):
        folder = tmp_path / str(i)
        folder.mkdir()
        folders.append(folder)
        (folder / "plan.json").write_text(json.dumps(asdict(plan)), encoding="utf8")
        (folder / "records.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf8")
    assert inspect(path, folders, pin=digest(spec)) == expected
    args = ["reuse", str(path), *map(str, folders), "--out", str(tmp_path / "read"), "--pin"]
    assert main([*args, "no"]) == 2
    assert not (tmp_path / "read").exists()
    assert main(["--lang", "zh", *args, digest(spec)]) == 0
    assert json.loads((tmp_path / "read" / "reuse.json").read_bytes()) == expected
    for lang, key in (("en", "How much validation"), ("zh", "多少相同样本")):
        export(expected, tmp_path / lang, lang)
        html = (tmp_path / lang / "reuse.html").read_text(encoding="utf8")
        assert key in html and "<bad>" not in html and "<script>alert(7)</script>" not in html
    for target in (path, folders[0] / "plan.json", folders[0] / "records.jsonl"):
        content = target.read_text(encoding="utf8")
        target.write_text(content.replace("{", '{"z":1,"z":2,', 1), encoding="utf8")
        with pytest.raises(ValueError, match="Repeated"):
            inspect(path, folders, pin=digest(spec))
        target.write_text(content, encoding="utf8")
