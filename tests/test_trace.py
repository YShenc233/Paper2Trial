"""Network-free tests for opt-in, repository-first bibliographic evidence."""

import base64
import json

import pytest
import requests

from paper2trial import trace
from paper2trial.cli import parser

TITLE = "Trial-Net: Matched comparisons of neural estimators"
SHA = "d" * 40
REPO = "lab/Trial-Net"


def work(**change):
    return dict(
        dict(
            work="w1",
            title=TITLE,
            link="https://example.org/article",
            doi="10.1000/Trial.42",
            doi_count=1,
            status="accepted",
        ),
        **change,
    )


def matches(**kwargs):
    options = dict(repo=REPO, description="", readme=TITLE, code_count=1)
    options.update(kwargs)
    return trace.match(trace.prepare([work()]), **options)


def test_identity_vs_citation():
    assert matches()[0]["kind"] == "implementation_lead"
    assert matches(code_count=0)[0]["kind"] == "mention"
    assert matches(repo="lab/related")[0]["kind"] == "mention"
    assert matches(repo="x/paper", readme="Source code for " + TITLE)[0]["kind"] == "implementation_lead"
    assert matches(readme="")[0]["kind"] == "name_only"
    assert matches(repo="lab/project", description=TITLE, readme="")[0]["kind"] == "implementation_lead"
    assert not matches(repo="lab/project", readme="a neural estimator")


@pytest.mark.parametrize("suffix", ["23", "x", ".other", "/dataset", "_v2"])
def test_doi_boundaries(suffix):
    assert matches(repo="x/paper", readme="https://doi.org/10.1000/TRIAL.42" + suffix) == []
    assert matches(repo="x/paper", readme="(10.1000/trial.42)")[0]["evidence"] == ["readme_doi"]


def test_review_scope():
    accepted = trace.prepare(
        [
            work(),
            work(work="w2", title="Trial-Net: A different paper"),
            work(work="w3", status="submitted"),
            work(work="w4", doi_count=2),
        ]
    )
    assert [r["work"] for r in accepted] == ["w1", "w2"]
    assert not any(r["key"] for r in accepted)
    assert not trace.match(accepted, repo=REPO, description="", readme="", code_count=1)
    with pytest.raises(ValueError, match="Repeated"):
        trace.prepare([work(), work()])
    with pytest.raises(ValueError, match="Trace requires"):
        trace.prepare([work(status="review")])


class Response:
    def __init__(self, body, status=200):
        self.status_code = status
        self.body = body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError("sample")

    def json(self):
        return self.body


class Offline:
    def __init__(self):
        self.paths = []
        self.limit = None
        self.hidden = False
        self.content = TITLE.encode()
        self.missing = False
        self.truncated = False

    def get(self, url, *, params, allow_redirects, timeout):
        assert not allow_redirects and url.startswith("https://api.github.com/")
        self.paths.append((url, params))
        if self.limit and self.limit in url:
            return Response(None, 429)
        if url.endswith("/search/repositories"):
            assert "is:public" in params["q"] and "Matched" not in params["q"]
            entries = [
                dict(full_name=REPO, private=False, description="Model"),
                dict(full_name="lab/trial-net", private=False),
                dict(full_name="lab/private", private=True),
                dict(full_name="lab/no", private=False, fork=True),
                dict(full_name="lab/end", private=False, archived=True),
                dict(full_name="lab/unknown"),
            ]
            return Response(dict(items=entries, total_count=len(entries), incomplete_results=False))
        if url.endswith("/commits/main"):
            return Response(dict(sha=SHA))
        if url.endswith("/readme"):
            assert params == {"ref": SHA}
            if self.missing:
                return Response(None, 404)
            return Response(
                dict(type="file", encoding="base64", content=base64.b64encode(self.content).decode())
            )
        if "/git/trees/" in url:
            assert url.endswith(SHA) and params["recursive"] == "1"

            def source(path, mode="100644"):
                return dict(type="blob", size=1, path=path, mode=mode)

            return Response(
                dict(
                    truncated=self.truncated,
                    tree=[
                        source("docs/a.py"),
                        source("x.json"),
                        source("train.py", "120000"),
                        source("a/../bad.py"),
                        source("path/<img>.py"),
                    ],
                )
            )
        return Response(
            dict(full_name=REPO, private=self.hidden, default_branch="main", license={"spdx_id": "MIT"})
        )


def run(session, **options):
    return trace.trace([work()], session=session, delay=0, search_delay=0, **options)


def test_read_only(tmp_path):
    client = Offline()
    client.truncated = True
    report = run(client, queries=["estimators"])
    assert report["complete"] and len(client.paths) == 5
    assert trace.summary(report)["leads"] == 1
    snap = report["checked"][0]
    assert snap["revision"] == SHA and snap["spdx"] == "MIT"
    assert snap["code"] == dict(count=1, truncated=True, examples=["path/<img>.py"])
    assert set(snap["readme"]) == {"status", "sha256"}
    trace.export(report, tmp_path, lang="zh")
    html = (tmp_path / "trace.html").read_text("utf8")
    assert "实现线索" in html and "<img>" not in html and "%3Cimg%3E" in html and SHA in html
    assert json.loads((tmp_path / "trace.json").read_text("utf8")) == report


def test_no_hidden_names_or_network_after_private():
    client = Offline()
    client.hidden = True
    out = run(client, repos=["x/private"])
    assert out["checked"] == [dict(state="unavailable", hits=[])]
    assert len(client.paths) == 1 and "x/private" not in json.dumps(out)


@pytest.mark.parametrize("path", ["/search/", "/readme", "/git/trees/", "/commits/"])
def test_quota_stop(path):
    client = Offline()
    client.limit = path
    out = run(client, queries=["generic"], repos=[REPO, "lab/second"])
    assert not out["complete"] and out["errors"][0]["reason"] == "RateLimit"
    assert out["checked"] == []
    assert path in client.paths[-1][0]


@pytest.mark.parametrize(
    "data,status",
    [(None, "missing"), (b"", "unreadable"), (b"a\0", "unreadable"), (b"x" * 262145, "oversize")],
    ids=["missing", "empty", "binary", "long"],
)
def test_no_document(data, status):
    client = Offline()
    client.missing = data is None
    client.content = data
    out = run(client, repos=[REPO])["checked"][0]
    assert out["readme"] == dict(status=status) and out["hits"][0]["kind"] == "name_only"


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"repos": ["x/../secret"]},
        {"queries": ["title org:corp"]},
        {"queries": ["a\nb"]},
        {"queries": ["foo"], "limit": 501},
        {"queries": ["foo"], "pages": 0},
        {"queries": ['"term']},
        {"queries": [" "]},
    ],
)
def test_boundaries(bad):
    client = Offline()
    with pytest.raises(ValueError):
        run(client, **bad)
    assert not client.paths


@pytest.mark.parametrize("word", ["Dataset", "Software", "Benchmarks", "Tutorial", "Overview"])
def test_descriptive_prefix_is_not_an_alias(word):
    papers = trace.prepare([work(title=word + ": Measurements of unknown events")])
    assert not papers[0]["key"]
    assert not trace.match(papers, repo="org/models", description="A " + word, readme="", code_count=3)


def test_related_implementation_is_not_assigned_to_cited_work():
    opening = "## Another paper\nImplementation of the first paper.\n"
    for suffix in ["\n## References\n", "Another study. " * 11]:
        result = matches(repo="other/tools", readme=opening + suffix + TITLE)
        assert result[0]["kind"] == "mention"
    assert matches(repo="other/tools", readme="Code for " + TITLE)[0]["kind"] == "implementation_lead"


def test_command_args():
    parsed = parser().parse_args(
        ["trace-code", "--papers", "sample.json", "--out", "out", "--repo", REPO, "--query", "samples"]
    )
    assert parsed.query == ["samples"] and parsed.repo == [REPO] and not parsed.github_token_env


def indexed(**kwargs):
    return work(repositories=[dict(repo=REPO, relation="listed")], **kwargs)


def test_reuse_checks_complete_paper_identity_and_new_links():
    from paper2trial import linked

    rows = [indexed()]
    previous = run(Offline(), repos=[REPO])
    client = Offline()
    same = linked.collect(rows, [previous], limit=1, session=client, delay=0)
    assert same["complete"] and same["reuse"]["pinned"] == 1 and not client.paths
    assert "inherited_from" not in previous["checked"][0]
    assert same["checked"][0]["hits"] == previous["checked"][0]["hits"]
    options = (dict(title="changed"), dict(link="https://example.org/else"), dict(doi="10.1000/change"))
    for data in options:
        assert linked.plan([indexed(**data)], [same])["pending"] == [REPO]
    extra = indexed(work="w2", title="Alternative experiment")
    added = linked.plan([*rows, extra], [same])
    assert added["pending"] == [REPO] and not added["inherited"]
    revised = linked.collect([*rows, extra], [same], limit=1, session=client, delay=0)
    assert len(client.paths) == 4 and revised["complete"] and revised["reuse"]["pinned"] == 0
    # After the new work is removed the prior matches may be reused on the original scope.
    projected = linked.plan(rows, [revised])
    assert projected["totals"]["pinned"] == 1
    assert all(x["work"] == "w1" for x in projected["inherited"][0]["hits"])


def test_linked_projection_cannot_extrapolate_to_previously_unseen_work():
    from paper2trial import linked

    prior = run(Offline(), repos=[REPO])
    both = [indexed(), work(work="w2", title="Second effort", repositories=[])]
    report = linked.collect(both, [prior], limit=5, session=Offline(), delay=0)
    assert report["checked"][0]["verified_targets"] == ["w1"]
    both[1]["repositories"] = [dict(repo=REPO)]
    assert linked.plan(both, [report])["pending"] == [REPO]
    prior["checked"][0]["revision"] = "main"
    with pytest.raises(ValueError, match="commit"):
        linked.plan([indexed()], [prior])


def test_retry_defers_failures_and_honors_limits():
    from paper2trial import linked

    docs = [work(repositories=[dict(repo="a/first"), dict(repo="b/last")])]
    prev = dict(papers=trace.prepare(docs), checked=[dict(repo="a/first", state="archived")], complete=True)
    assert linked.plan(docs, [prev])["pending"] == ["b/last", "a/first"]
    result = linked.collect(docs, [prev], limit=1, session=Offline(), delay=0)
    assert not result["complete"] and result["reuse"]["deferred"] == ["a/first"]
    assert len(result["checked"]) == 1
    with pytest.raises(ValueError, match="No indexed"):
        linked.collect([work()], [], limit=4, session=Offline())
    with pytest.raises(ValueError, match="limit"):
        linked.collect(docs, [], limit=501, session=Offline())


def test_newest_dated_success_and_corruption():
    from copy import deepcopy
    from paper2trial import linked

    prior = run(Offline(), repos=[REPO])
    latest = deepcopy(prior)
    latest["checked"][0].update(checked=prior["checked"][0]["checked"] + 1, revision="e" * 40)
    for both in [[prior, latest], [latest, prior]]:
        assert linked.plan([indexed()], both)["inherited"][0]["revision"] == "e" * 40
    latest["checked"][0]["hits"] = [dict(work="foreign")]
    with pytest.raises(ValueError, match="hits"):
        linked.plan([indexed()], [latest])


def test_index_only_cli_plan_and_read(tmp_path, monkeypatch):
    from paper2trial import repositories, index, cli
    from paper2trial.sources import Record

    client = Offline()
    monkeypatch.setattr(repositories, "github", lambda token: client)
    db = index.connect(tmp_path / "library.sqlite3")
    doc = Record(
        "curated",
        "row",
        "V",
        2024,
        TITLE,
        "accepted",
        "https://example.org",
        code="https://github.com/" + REPO,
    )
    with db:
        index._upsert(db, "curated", "s1", [doc])
        index.materialize(db)
    path = tmp_path / "papers.json"
    row = indexed(work=index.identity(doc))
    row["repositories"] = [dict(repo="malicious/other")]
    path.write_text(json.dumps(dict(items=[row])), encoding="utf8")
    db.close()
    out = tmp_path / "out"
    args = ["--home", str(tmp_path), "trace-code", "--linked", "--papers", str(path), "--out", str(out)]
    assert cli.main(args + ["--plan-only"]) == 0
    plan = json.loads((out / "project-plan.json").read_bytes())
    assert [s.casefold() for s in plan["pending"]] == [REPO.casefold()] and not client.paths
    assert cli.main(args + ["--query", "invalid"]) == 2
    assert cli.main(args) == 0 and len(client.paths) == 4
    assert all("malicious" not in s[0] for s in client.paths)
    inherit = ["--reuse", str(out / "trace.json")]
    assert cli.main(args + inherit) == 2
    assert cli.main(args[:-1] + [str(tmp_path / "second")] + inherit) == 0
    assert len(client.paths) == 4
