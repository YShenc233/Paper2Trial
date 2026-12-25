"""Task handoff from an offline review uses synthetic metadata only."""

from copy import deepcopy
import csv
import json
import sqlite3
import time

import pytest
from paper2trial import handoff, reviewer, cli, notices, trace, triage
from paper2trial.trials import digest
from paper2trial.rank import Task


@pytest.fixture
def package(tmp_path):
    task = Task(
        "A model", ["disaggregate"], input="load", target="watts", outcomes=["MAE"], unavailable=["labels"]
    )
    db = sqlite3.connect(tmp_path / "library.sqlite3")
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE works(work PRIMARY KEY,title,doi,doi_count,status,year,venue)")
    papers = []
    checked = []
    notes = []
    for i in range(10):
        k = str(i)
        name = f"group/test{i}"
        doi = "" if i in (0, 6) else f"10.1234/x{i}"
        title = "Detailed reading <script>alert(2)</script> on example " + k
        db.execute(
            "INSERT INTO works VALUES (?,?,?,?,?,?,?)",
            (k, title, doi, int(bool(doi)), "accepted", 2025, "Test"),
        )
        papers.append(
            dict(
                title=title,
                work=k,
                doi=doi,
                link="https://example.com/" + k,
                status="accepted",
                doi_count=int(bool(doi)),
                repositories=[dict(repo=name, relation="listed")],
            )
        )
        if i == 9:
            continue

        def add(name):
            row = dict(
                state="scanned",
                repo=name,
                project=name,
                revision=k * 40,
                spdx="MIT" if i != 1 else "NOASSERTION",
                checked=int(time.time()),
                readme=dict(status="read", sha256="c" * 64),
                code=dict(count=1, truncated=i == 4, examples=["item.py"]),
                hits=[
                    dict(
                        work=k,
                        kind="mention" if i == 3 else "implementation_lead",
                        evidence=["readme_title"],
                    )
                ],
            )
            checked.append(row)
            if i != 5:
                notes.append(
                    dict(
                        work=k,
                        project=name,
                        revision=k * 40,
                        scope={0: "direct", 2: "background"}.get(i, "transfer"),
                        reason="Review only",
                        file="src/f 1#.py",
                        first=5,
                        last=11,
                    )
                )

        add(name)
        if i == 0:
            add("group/alternative")
    db.commit()
    q = triage.build(
        papers,
        [dict(papers=trace.prepare(papers), complete=True, checked=checked)],
        decisions=dict(task="A different question", notes=notes),
    )
    watch = tmp_path / "watch.csv"
    with watch.open("w", newline="", encoding="utf8") as out:
        f = csv.writer(out)
        f.writerow(["Record ID", "OriginalPaperDOI", "RetractionDOI", "RetractionDate", "RetractionNature"])
        f.writerows(
            [
                [7, "10.1234/x7", "10.1234/u", "2025", "Retraction"],
                [8, "10.1234/x8", "10.1234/r", "2025", "Correction"],
            ]
        )
    yield db, q, task, watch
    db.close()


def pack(package, **kwargs):
    db, q, task, watch = package
    return handoff.prepare(db, q, q["pin"], task, notices.read_register(watch), **kwargs)


def test_all_works_accounted(package):
    rows, report = pack(package)
    assert len(rows) == 3 and len(report["rows"]) == 11 and report["works"] == 10
    assert report["reasons"] == dict(
        ready=4, other=1, weak=1, partial=1, no_review=1, hold=1, review=1, no_link=1
    )
    assert report["citations"] == 4 and len(rows[0]["repositories"]) == 2
    assert all(x["notice_check"] in ("no_doi", "no_match") for x in rows)
    assert rows[0]["reading_task"] == "A different question" and report["task"]["title"] == "A model"
    assert "%20" in rows[0]["reviewed_lines"][0] and "%23.py#L5-L11" in rows[0]["reviewed_lines"][0]
    assert report["pin"] == digest({k: v for k, v in report.items() if k != "pin"})
    _, again = pack(package)
    assert again == report


def test_limit_and_scope(package):
    data, scope = pack(package, limit=1)
    assert len(data) == 1 and scope["citations"] == 2 and scope["reasons"]["limit"] == 2
    selected, scope = pack(package, lane="transfer")
    assert {r["work"] for r in selected} == {"1", "6"}
    assert not next(v for v in selected if v["work"] == "1")["repositories"][0]["recognized"]
    assert pack(package, lane="direct")[1]["selected"] == ["0"]


@pytest.mark.parametrize("kw", [dict(limit=0), dict(limit=True), dict(limit=201), dict(lane="bad")])
def test_parameters(package, kw):
    with pytest.raises(ValueError):
        pack(package, **kw)


def test_pin_and_contract(package):
    db, q, t, w = package
    sub = deepcopy(q)
    sub["queue"][0]["review"]["first"] += 1
    with pytest.raises(ValueError, match="pin"):
        pack((db, sub, t, w))
    with pytest.raises(ValueError, match="pin"):
        handoff.prepare(db, q, "x", t, notices.read_register(w))
    with pytest.raises(ValueError, match="input"):
        pack((db, q, Task("q", ["x"]), w))
    for k in ("task", "queue", "pin"):
        assert k in q


@pytest.mark.parametrize(
    "column,value", [("title", "Changed"), ("doi", "10.0000/changed"), ("status", "submitted")]
)
def test_stale_index(package, column, value):
    db, *_ = package
    db.execute(f"UPDATE works SET {column}=? WHERE work='1'", (value,))
    with pytest.raises(ValueError):
        pack(package)


def test_multiple_doi_and_conflict(package):
    db, q, *_ = package
    db.execute("UPDATE works SET doi_count=2 WHERE work='1'")
    q["queue"][0]["flags"].append("license_conflict")
    q["pin"] = digest({k: v for k, v in q.items() if k != "pin"})
    rows, ret = pack(package)
    assert ret["reasons"]["conflict"] == 1 and ret["reasons"]["review"] == 2
    assert len(rows[0]["reviewed_lines"]) == 1
    assert "1" not in ret["selected"]


def test_cli_to_decisions(tmp_path, package):
    db, q, t, w = package
    p = tmp_path / "triage.json"
    p.write_text(json.dumps(q))
    c = tmp_path / "task.toml"
    c.write_text('title="Power"\ninput="series"\ntarget="watts"\nanchors=["meter"]\noutcomes=["MAE"]\n')
    folder = tmp_path / "check"
    args = cli.parser().parse_args(
        [
            "--home",
            str(tmp_path),
            "--lang",
            "zh",
            "handoff",
            "--task",
            str(c),
            "--queue",
            str(p),
            "--pin",
            q["pin"],
            "--watch",
            str(w),
            "--out",
            str(folder),
        ]
    )
    ret = cli.run(args)
    assert ret["selected"] == 3 and ret["citations"] == 4
    raw = json.loads((folder / "evidence.json").read_bytes())
    actions = json.loads((folder / "decisions.json").read_bytes())
    html = (folder / "handoff.html").read_text("utf8")
    assert "<script>alert(2)" not in html and "待评审" in html
    assert ret["digest"] == actions["input_digest"] == raw["input_digest"]
    assert reviewer.check_decisions(raw, actions) == []
    card = actions["cards"][0]
    card.update(
        transfer_mechanism="time",
        counterexample="gap",
        cheap_control="zero",
        matched_ablation="permutation",
        falsifier="tie",
        nearest_prior_art=["timing"],
        required_observations=["series"],
        adapter="src/lib.py",
        decision="reimplement",
        license_review="independent code",
    )
    assert reviewer.check_decisions(raw, actions) == [card]
    line0, line1 = card["source_line_references"]
    card["source_line_references"] = ["uncited"]
    with pytest.raises(ValueError, match="line range"):
        reviewer.check_decisions(raw, actions)
    repo = raw["evidence"][0]["repositories"][0]
    card.update(
        decision="adapt",
        license_review="approved",
        repo=repo["repo"],
        revision=repo["revision"],
        license_evidence="manually verified",
        attribution="origin",
        source_line_references=[line1],
    )
    with pytest.raises(ValueError, match="revision"):
        reviewer.check_decisions(raw, actions)
    card["source_line_references"] = [line0]
    assert reviewer.check_decisions(raw, actions) == [card]
    raw["evidence"][0]["register"].clear()
    with pytest.raises(ValueError):
        reviewer.check_decisions(raw, actions)
    with pytest.raises(ValueError, match="fresh"):
        cli.run(args)
