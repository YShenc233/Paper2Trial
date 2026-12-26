"""The public walkthrough and the inert terminal states are both executable specifications."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
import tomllib

import pytest

from paper2trial import bridge, team
from paper2trial.cli import main
from paper2trial.populations import read
from paper2trial.team_live import LiveRound
from paper2trial.trials import Plan, digest
from test_bridge import setup, observe as train

ROOT = Path(__file__).parents[1]
EX = ROOT / "examples"


@pytest.fixture
def brief():
    return read(EX / "team.json")


@pytest.fixture
def cards():
    return read(EX / "team-replies.json")


def test_synthetic_example_and_actual_cli(brief, cards, tmp_path):
    x = [0, 0, 0, 0, 70, 30, 0, 0]
    for pred, loss, recall in [
        ([0, 0, 25, 30, 60, 25, 25, 20], 14.375, 0.85),
        ([0, 0, 0, 0, 20, 10, 0, 0], 8.75, 0.30),
        ([0] * 8, 12.5, 0),
    ]:
        assert sum(abs(a - b) for a, b in zip(pred, x)) / 8 == loss
        assert sum(map(min, pred, x)) / sum(x) == recall
    args = [
        "--lang",
        "zh",
        "team",
        str(EX / "team.json"),
        "--cards",
        str(EX / "team-replies.json"),
        "--out",
        str(tmp_path / "r"),
    ]
    assert main(args) == 0
    r = read(tmp_path / "r/team.json")
    assert r == team.review(brief, cards) == team.review(brief, cards[::-1])
    assert (
        r["decision"] == "blocked" and r["objections"] == ["mentor", "reviewer"] and not r["authorized"]
    )
    assert r["elapsed"] == dict(span_s=29, sum_s=66, union_s=29, overlap_s=37)
    assert "审稿人" in (tmp_path / "r/team.html").read_text(encoding="utf8")
    with pytest.raises(ValueError):
        team.export(r, tmp_path / "r")
    for role in team.ROLES:
        p = read(tmp_path / f"r/{role}.json")
        assert p == r["assignments"][role]
        assert "tasks" not in p and "cards" not in p
        profile = tomllib.loads(
            (ROOT / ".codex" / "agents" / (p["agent"] + ".toml")).read_text(encoding="utf8")
        )
        assert set(profile) == {"name", "description", "developer_instructions"}
        assert profile["name"] == p["agent"]
        assert "Do not" in profile["developer_instructions"]


def test_prepare_and_escape(brief, cards, tmp_path):
    r = team.review(brief, [])
    assert r["missing"] == list(team.ROLES) and r["decision"] == "wait" and r["elapsed"] is None
    assert team.elapsed(iter([])) is None
    cards[0]["observation"] = "<script>alert(1)</script>"
    team.export(team.review(brief, cards), tmp_path / "out")
    page = (tmp_path / "out/team.html").read_text(encoding="utf8")
    assert cards[0]["observation"] not in page and "&lt;script&gt;" in page


@pytest.mark.parametrize("field", team.PRINCIPLES.split())
def test_no_claim_without_mechanics(brief, cards, field):
    brief["principles"].pop(field)
    with pytest.raises(ValueError):
        team.review(brief, cards)


def test_one_changed_question_invalidates_all_cards(brief, cards):
    brief["tasks"]["mentor"]["evidence"].append("Time changed")
    with pytest.raises(ValueError):
        team.review(brief, cards[:1])


@pytest.mark.parametrize(
    "patch",
    [
        dict(role="other"),
        dict(role=[]),
        dict(actor=" "),
        dict(actor="EXAMPLE-2"),
        dict(authorized=True),
        dict(verdict="go"),
        dict(started="Sunday"),
        dict(started="2026-10-01T00:00:00Z"),
        dict(task="changed"),
        dict(observation="a\nb"),
        dict(falsifier=""),
        dict(sources=[]),
        dict(sources=["x", "x"]),
        dict(test_read=True),
        dict(test_read=0),
    ],
)
def test_bad_replies(brief, cards, patch):
    cards[0].update(patch)
    with pytest.raises(ValueError):
        team.review(brief, cards)


def test_dissent(brief, cards):
    assert team.review(brief, cards[-1:])["decision"] == "blocked"
    assert team.review(brief, cards[:2])["decision"] == "wait"
    with pytest.raises(ValueError):
        team.review(brief, [cards[0], cards[0]])
    cards[2]["verdict"] = "advance"
    assert team.review(brief, cards)["decision"] == "resolve"
    cards[1]["verdict"] = "advance"
    assert team.review(brief, cards)["decision"] == "synthesize"


def clock(age):
    return (datetime.now(UTC) - timedelta(seconds=age)).strftime("%Y-%m-%dT%H:%M:%SZ")


class Host:
    def __init__(self, brief, cards):
        self.brief = brief
        self.cards = cards
        self.options = {}
        self.sent = []
        self.cancelled = []
        self.orders = []
        self.age = 0

    def observe(self):
        return dict(
            dict(
                observed=clock(self.age),
                remaining_percent=39,
                reserve_percent=25,
                fresh_minutes=10,
                lead_minutes=80,
                review_minutes=20,
                pools=[dict(pool="one", workers=1, detached=True, basis="past", studies=[])],
            ),
            **self.options,
        )

    def spawn(self, request):
        self.sent.append(request)
        return "label-" + request["role"]

    def cancel(self, actor):
        self.cancelled.append(actor)

    def new(self, **extra):
        return LiveRound(self.brief, observe=self.observe, spawn=self.spawn, cancel=self.cancel, **extra)

    def answer(self, session, n, **extra):
        label = "label-" + self.sent[n]["role"]
        info = dict(self.cards[n], actor=label, task=self.sent[n]["task"], verdict="advance")
        session.receive(label, {**info, **extra})

    def approved(self, session):
        session.start(explicit_user_approval=True)
        for i in range(3):
            self.answer(session, i)
        return session.report()["pin"]

    def audit(self, report):
        return dict(
            report=report["pin"],
            test_read=False,
            matched=True,
            input=digest("frozen"),
            evidence=digest("paired"),
        )

    def submit(self, intent):
        self.orders.append(deepcopy(intent))
        return dict(
            request=intent["pin"],
            binding=intent["binding"],
            jobs=intent["jobs"],
            accepted=True,
            detached=True,
        )

    def order(self, session, pin, **changes):
        params = dict(training_approved=True, audit=self.audit, submit=self.submit, report_pin=pin)
        return session.handoff(**{**params, **changes})


@pytest.fixture
def host(brief, cards):
    return Host(brief, cards)


def register(tmp, **changes):
    plan, package, decisions, registry, project = setup(tmp)
    plan = Plan(**{**plan.definition(), **changes})
    target = tmp / "bound"
    bridge.register(bridge.bind(plan, package, decisions, registry, project), target)
    return dict(folder=target, project=project)


@pytest.fixture
def bound(tmp_path):
    return register(tmp_path)


@pytest.mark.parametrize("flag", [None, False, 1, "yes", {"approval": True}])
def test_explicit_permission(host, flag):
    live = host.new()
    with pytest.raises(PermissionError):
        live.start(explicit_user_approval=flag)
    assert host.sent == []


@pytest.mark.parametrize(
    ("pct", "reserve", "age"),
    [(25, 25, 0), (26, 26, 0), (0, 25, 0), (80, 24, 0), (None, 25, 0), (80, 25, 301), (80, 25, -120)],
)
def test_reserve_before_first_worker(host, pct, reserve, age):
    host.options.update(remaining_percent=pct, reserve_percent=reserve)
    host.age = age
    with pytest.raises(PermissionError):
        host.new().start(explicit_user_approval=True)
    assert not host.sent


@pytest.mark.parametrize("reserve", [False, None, 1.5, -1, 101, "0"])
def test_invalid_user_minimum_never_dispatches(host, reserve):
    with pytest.raises(ValueError):
        host.new(minimum_reserve=reserve)
    assert not host.sent


def test_user_minimum_is_scoped_to_a_single_round(host):
    host.options.update(remaining_percent=1, reserve_percent=0)
    live = host.new(minimum_reserve=0)
    live.start(explicit_user_approval=True)
    assert len(host.sent) == 3
    host.options["remaining_percent"] = 0
    with pytest.raises(PermissionError):
        live.poll()
    assert len(host.cancelled) == 3
    host.options["remaining_percent"] = 1
    with pytest.raises(PermissionError):
        host.new().start(explicit_user_approval=True)
    assert len(host.sent) == 3


@pytest.mark.parametrize("balance,reserve", [(None, 0), (0, 0), (10, 10)])
def test_user_override_respects_stricter_observation(host, balance, reserve):
    host.options.update(remaining_percent=balance, reserve_percent=reserve)
    with pytest.raises(PermissionError):
        host.new(minimum_reserve=0).start(explicit_user_approval=True)
    assert not host.sent


def test_balance_can_drop_immediately(host):
    def spawn(task):
        host.options["remaining_percent"] = 25
        return "actor"

    host.spawn = spawn
    live = host.new()
    with pytest.raises(PermissionError):
        live.start(explicit_user_approval=True)
    live.stop()
    assert host.cancelled == ["actor"] and live.state == "stopped"


def test_poll_cancels_only_outstanding(host):
    live = host.new()
    live.start(explicit_user_approval=True)
    host.answer(live, 0)
    host.options["remaining_percent"] = None
    with pytest.raises(PermissionError):
        live.poll()
    assert host.cancelled == ["label-mentor", "label-reviewer"]
    with pytest.raises(PermissionError):
        live.start(explicit_user_approval=True)


def test_bad_observation_or_cancel(host):
    def cancel(actor):
        if actor.endswith("mentor"):
            raise OSError
        host.cancelled.append(actor)

    host.cancel = cancel
    live = host.new()
    live.start(explicit_user_approval=True)
    host.options["remaining_percent"] = "broken"
    with pytest.raises(ValueError):
        live.poll()
    assert live.cancel_failures == ["label-mentor"] and len(host.cancelled) == 2


def test_duplicate_worker(host):
    host.spawn = lambda _: "same"
    with pytest.raises(ValueError):
        host.new().start(explicit_user_approval=True)
    assert host.cancelled == ["same"]


def test_wrong_transport_and_duplicates(host):
    live = host.new()
    live.start(explicit_user_approval=True)
    with pytest.raises(ValueError):
        host.answer(live, 0, actor="label-mentor")
    assert live.state == "stopped" and len(host.cancelled) == 3


def test_duplicate_message(host):
    live = host.new()
    live.start(explicit_user_approval=True)
    host.answer(live, 1)
    with pytest.raises(ValueError):
        host.answer(live, 1)
    assert len(host.cancelled) == 2


def test_research_only(host):
    live = host.new()
    pin = host.approved(live)
    with pytest.raises(PermissionError):
        host.order(live, pin)
    assert not host.orders


def test_no_confirmatory(host, tmp_path):
    with pytest.raises(ValueError):
        host.new(**register(tmp_path, stage="confirmation", seeds=[1, 42, 529]))
    assert not host.sent


@pytest.mark.parametrize(
    "name",
    [
        "STOP",
        "records.jsonl",
        "interruptions.jsonl",
        "team-dispatch.json",
        "team-accepted.json",
        ".writing",
    ],
)
def test_no_collision(host, bound, name):
    live = host.new(**bound)
    pin = host.approved(live)
    (bound["folder"] / name).touch()
    with pytest.raises((ValueError, OSError)):
        host.order(live, pin)
    assert not host.orders


@pytest.mark.parametrize(
    "field,value",
    [("matched", 0), ("evidence", "x"), ("test_read", True), ("report", "other"), ("input", None)],
)
def test_independent_audit(host, bound, field, value):
    live = host.new(**bound)
    pin = host.approved(live)
    with pytest.raises(ValueError):
        host.order(live, pin, audit=lambda r: {**host.audit(r), field: value})
    assert not host.orders


def test_dissent_and_no_vote_override(host, bound):
    live = host.new(**bound)
    live.start(explicit_user_approval=True)
    for i in range(3):
        host.answer(live, i, verdict="revise" if i == 1 else "advance")
        with pytest.raises(PermissionError):
            host.order(live, live.report()["pin"])
    assert not host.orders


def test_source_changed_by_audit(host, bound):
    live = host.new(**bound)
    pin = host.approved(live)

    def audit(report):
        (bound["project"] / "trainer.py").write_text("changed")
        return host.audit(report)

    with pytest.raises(ValueError):
        host.order(live, pin, audit=audit)
    assert not host.orders


@pytest.mark.parametrize("error", ["jobs", "detached", "accepted", "request", "binding", "timeout"])
def test_uncertain_never_replays(host, bound, error):
    live = host.new(**bound)
    pin = host.approved(live)

    def submit(intent):
        a = host.submit(intent)
        if error == "timeout":
            raise TimeoutError
        return {**a, error: False}

    with pytest.raises((ValueError, TimeoutError)):
        host.order(live, pin, submit=submit)
    assert live.state == "uncertain"
    assert (bound["folder"] / "team-dispatch.json").is_file()
    assert not (bound["folder"] / "team-accepted.json").exists()
    with pytest.raises(RuntimeError):
        host.order(live, pin)
    with pytest.raises(ValueError):
        host.new(**bound).start(explicit_user_approval=True)
    assert len(host.orders) == 1


def test_exactly_one_bound_handoff(host, bound):
    live = host.new(**bound)
    pin = host.approved(live)
    with pytest.raises(PermissionError):
        host.order(live, pin, training_approved=1)
    with pytest.raises(PermissionError):
        host.order(live, "stale")
    ack = host.order(live, pin)
    assert ack["jobs"] == 4 and live.state == "accepted"
    assert read(bound["folder"] / "team-accepted.json") == ack
    assert read(bound["folder"] / "team-dispatch.json") == host.orders[0]
    with pytest.raises(ValueError):
        bridge.run_bound(**bound, train=train, max_jobs=1)
    with pytest.raises(RuntimeError):
        host.order(live, pin)
    live.stop()
    assert len(host.orders) == 1 and host.cancelled == []


def test_stop_inside_observation(host):
    live = host.new()

    def observe():
        live.stop()
        return host.observe()

    live._observe = observe
    with pytest.raises(PermissionError):
        live.start(explicit_user_approval=True)
    assert live.state == "stopped" and host.sent == []


def test_stop_inside_spawn(host):
    live = host.new()

    def spawn(req):
        live.stop()
        return host.spawn(req)

    live._spawn = spawn
    with pytest.raises(PermissionError):
        live.start(explicit_user_approval=True)
    assert live.state == "stopped" and len(host.sent) == 1
    assert host.cancelled == ["label-professor"]


def test_stop_marker_during_review(host, bound):
    live = host.new(**bound)
    live.start(explicit_user_approval=True)
    host.answer(live, 0)
    (bound["folder"] / "STOP").touch()
    with pytest.raises(ValueError):
        live.poll()
    assert live.state == "stopped" and host.cancelled == ["label-mentor", "label-reviewer"]


@pytest.mark.parametrize("case", ["expired", "stop", "quota", "requested", "new_reserve"])
def test_no_queue_order_when_intent_no_longer_fresh(host, bound, case):
    live = host.new(**bound)
    pin = host.approved(live)
    intent = bound["folder"] / "team-dispatch.json"

    def observe():
        if intent.exists():
            if case == "expired":
                host.age = 301
            elif case == "quota":
                host.options["remaining_percent"] = 25
            elif case == "requested":
                live.stop()
            elif case == "stop":
                (bound["folder"] / "STOP").touch()
            else:
                host.options["reserve_percent"] = 30
        return host.observe()

    live._observe = observe
    with pytest.raises(PermissionError):
        host.order(live, pin)
    assert live.state == "uncertain" and host.orders == []
    payload = read(intent)
    assert payload["valid_until"] > payload["observed"] and payload["reserve_percent"] == 25
    with pytest.raises(RuntimeError):
        host.order(live, pin)
