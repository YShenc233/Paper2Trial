from dataclasses import asdict, replace
from itertools import combinations
from statistics import mean
import json

import pytest

from paper2trial.cli import main
from paper2trial.shortlist import Rule, seal, replay
from paper2trial.trials import Plan, digest


def fixture():
    methods = ["raw", "precise", "special", "other", "delayed"]
    p = Plan(
        "Which candidate?",
        "Reserve a slot",
        "It removes the winner",
        "raw",
        methods,
        ["first", "second"],
        [1],
        "loss",
        {"loss": "min", "recall": "max", "proxy": "min"},
        {"epochs": 2, "lr": 0.002, "valid_percent": [0, 20]},
        1,
        0,
        null_metric="zero",
        min_null_wins=1,
    )
    q = replace(p, budget=dict(p.budget, epochs=8, valid_percent=[20, 40]))
    rule = Rule("recall", period="later", proxy="proxy", fixed=["raw", "precise"])

    def records(plan, early):
        output = []
        for j in plan.jobs():
            m = methods.index(j["method"])
            case = j["case"]
            prefix = digest([case, m, "prefix"])
            output.append(
                dict(
                    j,
                    test_read=False,
                    status="ok",
                    train_id="train" + case,
                    valid_id=case + str(early),
                    input="raw",
                    target="sequence",
                    seconds=1.0,
                    metrics=dict(
                        loss=([2, 1, 4, 4, 3] if early else [1, 2, 5, 5, 3])[m],
                        recall=[0.1, 0.5, 0.9, 0.9, 0.3][m],
                        proxy=5 - m,
                        zero=8.0,
                    ),
                    prefix_digest=prefix,
                    model_digest=prefix if early else digest([case, m, "final"]),
                    initial_digest=digest(m),
                    epoch_order_hash=digest([case, "order"]),
                )
            )
        return output

    return rule, p, records(p, True), q, records(q, False)


def test_policy_distinguishes_the_set_from_the_selected_model():
    rule, p, a, q, b = fixture()
    lock = seal(rule, p, a, q)
    assert lock["selections"]["first"] == dict(
        primary=["precise", "raw"],
        reserve=["precise", "special"],
        proxy=["delayed", "other"],
        split=["precise", "delayed"],
        fixed=["raw", "precise"],
    )
    report = replay(lock, lock["pin"], p, a, q, b)
    assert report["decision"] == "hold" and report["prefixes"] == 10
    assert report["summary"]["primary"]["hit"] == 2 and report["summary"]["reserve"]["hit"] == 0
    v = report["cases"]["first"]["outcomes"]["reserve"]
    assert (v["chosen"], v["specialist"]) == ("precise", "special")
    assert v["regret"] == 1 and v["set_regret"] == 0 and v["single_regret"] == v["choice_cost"] == 0.4
    assert v["chosen_values"]["recall"] == 0.5


@pytest.mark.parametrize("k", [2, 3, 4])
@pytest.mark.parametrize("direction", ["min", "max"])
def test_uniform_matches_tied_exhaustive_subsets(k, direction):
    rule, p, a, q, b = fixture()
    rule = replace(rule, size=k, fixed=[])
    if direction == "max":
        p = replace(p, directions={**p.directions, "loss": "max"})
        q = replace(q, directions=p.directions)
        for plan, records in [(p, a), (q, b)]:
            for r in records:
                r["plan"] = plan.pin
                r["metrics"]["zero"] = 1
    lock = seal(rule, p, a, q)
    out = replay(lock, lock["pin"], p, a, q, b)
    uniform = out["cases"]["first"]["outcomes"]["uniform"]
    loss = [1, 2, 5, 5, 3]
    recall = [0.1, 0.5, 0.9, 0.9, 0.3]
    select = min if direction == "min" else max
    rows = []
    for ids in combinations(range(5), k):
        winner = select(ids, key=lambda i: loss[i])
        best = max(recall[i] for i in ids)
        rows.append(
            dict(
                hit=int(loss[winner] == select(loss)),
                regret=abs(loss[winner] - select(loss)),
                set_regret=0.9 - best,
                single_regret=0.9 - recall[winner],
                choice_cost=best - recall[winner],
                beats_null=int(loss[winner] < 8) if direction == "min" else int(loss[winner] > 1),
            )
        )
    assert uniform == pytest.approx({k: mean(r[k] for r in rows) for k in rows[0]})


def test_improving_reserve_and_overlap():
    rule, p, a, q, b = fixture()
    for x in b:
        if x["method"] == "special":
            x["metrics"]["loss"] = 0.0
    lock = seal(rule, p, a, q)
    assert replay(lock, lock["pin"], p, a, q, b)["decision"] == "check_fresh_data"
    a[0]["metrics"]["recall"] = 1.0
    a[5]["metrics"]["recall"] = 1.0
    for choices in seal(rule, p, a, q)["selections"].values():
        assert choices["primary"] == choices["reserve"]


@pytest.mark.parametrize(
    "field",
    ["initial_digest", "epoch_order_hash", "prefix_digest", "train_id", "valid_id", "input", "target"],
)
def test_changed_identity(field):
    rule, p, a, q, b = fixture()
    lock = seal(rule, p, a, q)
    for x, y in zip(a, b, strict=True):
        y[field] = x["valid_id"] if field == "valid_id" else "9" * 64
    with pytest.raises(ValueError):
        replay(lock, lock["pin"], p, a, q, b)


def test_pins_bind_score_order_and_rule():
    rule, p, a, q, b = fixture()
    lock = seal(rule, p, a, q)
    a[0]["seconds"] = 2.0
    with pytest.raises(ValueError):
        replay(lock, lock["pin"], p, a, q, b)
    lock = seal(rule, p, a, q)
    with pytest.raises(ValueError):
        replay(lock, "0" * 64, p, a, q, b)
    lock["selections"]["second"]["reserve"].reverse()
    with pytest.raises(ValueError):
        replay(lock, lock["pin"], p, a, q, b)


@pytest.mark.parametrize("damage", ["missing", "failed", "test", "none", "prefix", "duplicate"])
@pytest.mark.parametrize("early", [True, False])
def test_unusable_records_keep_full_denominator(early, damage):
    rule, p, a, q, b = fixture()
    lock = seal(rule, p, a, q)
    rows = a if early else b
    if damage == "missing":
        rows.pop()
    if damage == "failed":
        rows[0].update(status="failed", reason="recorded")
    if damage == "test":
        rows[0].update(test_read=True)
    if damage == "none":
        rows[0]["metrics"]["recall"] = None
        rows[0]["unavailable"] = {"recall": "empty"}
    if damage == "prefix":
        rows[0].update(prefix_digest="bad")
    if damage == "duplicate":
        rows.append(rows[0])
    with pytest.raises(ValueError):
        if early:
            seal(rule, p, a, q)
        else:
            replay(lock, lock["pin"], p, a, q, b)


def test_fixed_period_and_changed_plans():
    rule, p, a, q, b = fixture()
    for changes in [{"lr": 0.01}, {"valid_percent": [19, 30]}, {"valid_percent": [30, 111]}, {"epochs": 1}]:
        with pytest.raises(ValueError):
            seal(rule, p, a, replace(q, budget=dict(q.budget, **changes)))
    with pytest.raises(ValueError):
        seal(rule, p, a, replace(q, methods=list(reversed(p.methods))))
    with pytest.raises(ValueError):
        seal(Rule("loss"), p, a, q)
    with pytest.raises(ValueError):
        seal(replace(rule, size=5, fixed=[]), p, a, q)
    with pytest.raises(ValueError):
        seal(replace(rule, period="fixed"), p, a, q)
    q = replace(p, budget=dict(p.budget, epochs=8))
    lock = seal(Rule("recall"), p, a, q)
    for x, y in zip(a, b, strict=True):
        y.update(plan=q.pin, budget_id=q.budget_id, valid_id=x["valid_id"])
    assert replay(lock, lock["pin"], p, a, q, b)["expected"] == 2


def test_cli_before_late_records_and_offline_html(tmp_path):
    rule, p, a, q, b = fixture()
    early, late, rule_path, freeze, out = [tmp_path / n for n in ("a", "b", "rule.json", "lock", "out")]

    def write(path, obj):
        path.write_text(json.dumps(obj), encoding="utf8")

    def records(path, rows):
        (path / "records.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf8")

    for d, plan in [(early, p), (late, q)]:
        d.mkdir()
        write(d / "plan.json", plan.definition())
    write(rule_path, asdict(rule))
    records(early, a)
    args = ["shortlist", str(rule_path), str(early), str(late / "plan.json"), "--out", str(freeze)]
    assert main(args) == 0 and main(args) == 2
    filepath = freeze / "shortlist.json"
    pin = json.loads(filepath.read_text(encoding="utf8"))["pin"]
    records(late, b)
    args = ["--lang", "zh", "replay", str(filepath), str(early), str(late), "--out", str(out), "--pin", pin]
    assert main(args[:-1] + ["bad"]) == 2 and not out.exists()
    assert main(args) == 0 and main(args) == 2
    assert "单模型辅助代价" in (out / "replay.html").read_text(encoding="utf8")
    assert json.loads((out / "replay.json").read_text(encoding="utf8"))["shortlist"] == pin
