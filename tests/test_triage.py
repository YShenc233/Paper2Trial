from copy import deepcopy
import json

import pytest
from paper2trial import trace, triage
from paper2trial.cli import main

SHA = "c" * 40


def paper(w="a", repo="old/name"):
    return dict(
        work=w,
        status="accepted",
        title=f"Compact baselines for an offline retrieval experiment {w}",
        doi_count=0,
        link="https://example.org/" + w,
        doi="",
        repositories=[dict(repo=repo, relation="listed")],
        appearances=[dict(question=1 if w == "a" else 2, title_rank=2, extended_rank=None)],
    )


def run(p, *, name="old/name", project="new/repo", revision=SHA, kind="implementation_lead"):
    rows = [paper()] if p is None else p
    t = dict(
        state="scanned",
        repo=name,
        project=project,
        revision=revision,
        spdx="MIT",
        checked=34,
        readme=dict(status="read", sha256="1" * 64),
        code=dict(count=7, truncated=False, examples=["src/net.py"]),
        hits=[dict(work=x["work"], kind=kind, evidence=["readme_title", "project_name"]) for x in rows]
        if kind
        else [],
    )
    return dict(papers=trace.prepare(rows), complete=True, checked=[t])


def notes(**updates):
    note = dict(
        work="a",
        project="New/REPO",
        revision=SHA,
        scope="transfer",
        reason="Adjust the objective <img>",
        file="src/net.py",
        first=4,
        last=66,
    )
    return dict(task="test <svg>", notes=[{**note, **updates}])


def test_aliases_with_conflicting_signals(tmp_path):
    r = run(None)
    other = run(None, name="new/repo", kind="mention")
    result = triage.build([paper()], [r, other])
    assert result == triage.build([paper()], [other, r])
    assert result["summary"]["pairs"] == 1 and result["summary"]["raw_hits"] == 2
    assert result["summary"]["leads"] == 0 and result["summary"]["flagged"] == 1
    x = result["queue"][0]
    assert x["kind"] == "mention" and x["aliases"] == ["new/repo", "old/name"]
    assert x["relations"] == ["listed"] and "varying_signal" in x["flags"]
    assert set(x["observed_kinds"]) == {"implementation_lead", "mention"}
    result = triage.build([paper()], [r, r, other], decisions=notes())
    assert result["queue"][0]["lane"] == 3
    triage.export(result, tmp_path)
    page = (tmp_path / "triage.html").read_text("utf8")
    assert "<img>" not in page and "<svg>" not in page and "src/net.py#L4-L66" in page


def test_revisions_are_distinct_and_notes_do_not_propagate():
    other = run(None, revision="b" * 40)
    result = triage.build([paper()], [run(None), other], decisions=notes())
    assert result["summary"]["leads"] == 2 and result["summary"]["works_with_leads"] == 1
    assert result["summary"]["reviewed"] == 1
    assert all("multiple_revisions" in r["flags"] for r in result["queue"])
    assert [a["revision"] for a in result["queue"] if a["review"]] == [SHA]


def test_multiple_papers_filter_and_unscanned():
    ps = [paper(), paper("b", "not/here")]
    report = run(ps)
    report["complete"] = False
    report["checked"].append(dict(repo="not/here", state="missing", hits=[]))
    result = triage.build(ps, [report], decisions=notes(), question=2)
    assert set(result["works"]) == {"b"} and result["works"]["b"]["rank"] == 2
    assert result["summary"]["incomplete_traces"] == 1
    assert result["unscanned"][0]["reasons"] == ["missing"]
    assert result["queue"][0]["flags"] == ["multiple_papers"]
    with pytest.raises(ValueError):
        triage.build(ps, [report], question=3)


def test_forensic_conflicts_and_new_signal_without_initial_link():
    left = run(None)
    right = deepcopy(left)
    right["checked"][0].update(spdx="NOASSERTION", code={"count": 77, "truncated": True, "examples": []})
    right["checked"][0]["readme"]["sha256"] = "4" * 64
    x = triage.build([paper(repo="different/cite")], [left, right])
    assert set(x["queue"][0]["flags"]) == {"license_conflict", "tree_conflict", "readme_conflict"}
    assert x["queue"][0]["relations"] == [] and x["unscanned"][0]["reasons"] == ["untraced"]
    assert x["summary"]["recognized_works"] == 0
    alias = triage.build([paper()], [left, run(None, project="different/destination")])
    assert alias["summary"]["flagged"] == 2


def test_no_hit_and_stale_input_or_output():
    r = run(None, kind=None)
    ps = [paper()]
    obj = triage.build(ps, [r])
    assert obj["queue"][0]["kind"] == "unmatched" and obj["summary"]["leads"] == 0
    assert triage.verify(obj, ps, [r], pin=obj["pin"]) == obj
    obj["queue"][0]["kind"] = "implementation_lead"
    with pytest.raises(ValueError):
        triage.verify(obj, ps, [r], pin=obj["pin"])
    r["papers"][0]["title"] = "stale title"
    with pytest.raises(ValueError):
        triage.build(ps, [r])


@pytest.mark.parametrize(
    "changes",
    [
        {"work": "b"},
        {"project": "elsewhere/new"},
        {"revision": "a" * 40},
        {"revision": "HEAD"},
        {"first": True},
        {"last": 1},
        {"scope": "approve"},
        {"scope": "adapt"},
        {"reason": ""},
        {"file": "../readme"},
        {"file": "src/./net.py"},
        {"file": "a\\b"},
        {"file": "/a.py"},
    ],
)
def test_reject_stale_or_unexpected_notes(changes):
    with pytest.raises(ValueError):
        triage.build([paper()], [run(None)], decisions=notes(**changes))


@pytest.mark.parametrize(
    "scope,lane", [("direct", 0), ("transfer", 1), ("background", 5), ("unrelated", 5)]
)
def test_notes_are_for_reading(scope, lane):
    result = triage.build([paper()], [run(None)], decisions=notes(scope=scope))
    assert result["queue"][0]["lane"] == lane
    assert "approved" not in result["queue"][0]


def test_cli_offline(tmp_path):
    def save(name, data):
        p = tmp_path / name
        p.write_text(json.dumps(data), "utf8")
        return str(p)

    paths = [
        save("papers.json", dict(items=[paper()])),
        save("trace.json", run(None)),
        save("trace2.json", run(None, name="new/repo")),
        save("notes.json", notes()),
    ]
    out = tmp_path / "queue"
    cmd = [
        "--home",
        str(tmp_path / "unused"),
        "--lang",
        "zh",
        "triage",
        "--papers",
        paths[0],
        "--trace",
        paths[1],
        "--trace",
        paths[2],
        "--notes",
        paths[3],
        "--question",
        "1",
        "--out",
        str(out),
    ]
    assert main(cmd) == 0 and main(cmd) == 2
    obj = json.loads((out / "triage.json").read_bytes())
    assert obj["summary"]["reviewed"] == 1 and obj["summary"]["leads"] == 1
    assert not (tmp_path / "unused").exists()
