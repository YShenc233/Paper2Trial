"""Inspect what changed between two complete, like-for-like blindspots reports.

A change in the top-k set has no implication about the publication date,
license validity, or the presence of a work in the underlying collection.
"""

from __future__ import annotations

from collections import Counter, defaultdict
import re

from .blindspots import compare as overlap
from .fetch import save_json
from .populations import _fields
from .trials import digest
from .views import cell, link, num, table_page

_SCOPES = ("all", "observed")
_VIEWS = ("title", "extended")
_IDENTITY = ("title", "year", "venue", "link", "doi", "doi_count")
_CODE = ("relation", "evidence_url", "state", "revision", "spdx", "recognized")
_REASON = {
    "entered": ("新进候选", "Entered shortlist"),
    "identity": ("核对身份", "Check identity"),
    "status": ("收录状态", "Status changed"),
    "code": ("复核代码", "Check code"),
    "abstract": ("摘要覆盖", "Abstract coverage"),
    "text": ("阅读文本", "Reading text changed"),
    "routes": ("检索路径", "Routes changed"),
    "rank": ("仅名次", "Rank only"),
    "left": ("退出候选", "Left shortlist"),
}
_RECHECK = ("identity", "status", "code", "abstract", "text", "entered")


def _int(value, lo=0, hi=10**12):
    if type(value) is not int or not lo <= value <= hi:
        raise ValueError("Invalid retrieval count or rank")
    return value


def _text(value, blank=False):
    if not isinstance(value, str) or (not blank and not value.strip()):
        raise ValueError("Expected text in the retrieval report")
    return value


def _repos(options):
    if type(options) is not list:
        raise ValueError("Missing repository observations")
    result = {}
    for r in options:
        _fields(r, "repo relation evidence_url checked state spdx revision recognized url points")
        key = _text(r["repo"]).casefold()
        if key in result or _text(r["url"]) != "https://github.com/" + r["repo"]:
            raise ValueError("Duplicate repository or inconsistent repository URL")
        for name in ("relation", "state"):
            _text(r[name])
        for name in ("evidence_url", "spdx", "revision"):
            if r[name] is not None:
                _text(r[name], blank=True)
        if r["checked"] is not None:
            _int(r["checked"])
        if type(r["recognized"]) is not bool:
            raise ValueError("Invalid license indicator")
        _int(r["points"], -10000, 10000)
        result[key] = {k: r[k] for k in _CODE}
    return result


def _catalog(report):
    if type(report["items"]) is not list:
        raise ValueError("Expected a candidate list")
    items = {}
    repos = {}
    for v in report["items"]:
        has_digest = isinstance(v, dict) and "reading_fingerprint" in v
        _fields(
            v,
            "work title year venue link status doi doi_count with_abstract repositories appearances"
            + (" reading_fingerprint" if has_digest else ""),
        )
        if has_digest and not re.fullmatch("[a-f0-9]{64}", _text(v["reading_fingerprint"])):
            raise ValueError("Bad reading fingerprint")
        work = _text(v["work"])
        if work in items or len(work) > 256:
            raise ValueError("Malformed or repeated work ID")
        _int(v["year"], 1, 9999)
        _int(v["doi_count"], 0, 1)
        for key in ("title", "venue", "link", "doi", "status"):
            _text(v[key], blank=key in ("doi", "link"))
        if v["status"] not in ("indexed", "journal", "accepted") or type(v["with_abstract"]) is not bool:
            raise ValueError("Unsupported record status or abstract flag")
        items[work] = v
        repos[work] = _repos(v["repositories"])
    if len({"reading_fingerprint" in v for v in items.values()}) > 1:
        raise ValueError("Partial reading fingerprints in one snapshot")
    return items, repos


def _panel(panel, eligible, limit, items):
    _fields(
        panel, "question prompt scope eligible cutoff shared title_only extended_only union jaccard hits"
    )
    _text(panel["prompt"])
    cutoff = min(eligible, limit)
    if _int(panel["eligible"]) != eligible or _int(panel["cutoff"]) != cutoff:
        raise ValueError("Retrieval denominators disagree")
    hits = panel["hits"]
    if type(hits) is not list or len(hits) > 2 * cutoff:
        raise ValueError("Malformed top-k union")
    sides = {key: {} for key in _VIEWS}
    for r in hits:
        _fields(r, "work title_rank extended_rank rank_change title_score extended_score view")
        work = _text(r["work"])
        if r["rank_change"] is not None:
            _int(r["rank_change"], -cutoff, cutoff)
        if work not in items or panel["scope"] == "observed" and not items[work]["with_abstract"]:
            raise ValueError("Hit is missing from the candidate list or lacks an abstract")
        for side, order in sides.items():
            rank, score = r[side + "_rank"], r[side + "_score"]
            if rank is None and score is None:
                continue
            _int(rank, 1, cutoff)
            if rank in order or type(score) not in (float, int) or not -1.0001 <= score <= 1.0001:
                raise ValueError("Duplicate rank or invalid similarity")
            order[rank] = (score, work)
    left, right = ([order[i] for i in sorted(order)] for order in sides.values())
    if len(left) != cutoff or len(right) != cutoff:
        raise ValueError("Missing ranks in one retrieval route")
    for values in left, right:
        if any(x[0] < y[0] for x, y in zip(values, values[1:])):
            raise ValueError("Score order disagrees with rank")
    expected = overlap(left, right)
    if any(type(panel[k]) is not type(v) or panel[k] != v for k, v in expected.items()):
        raise ValueError("Reported overlap does not match the two rankings")


def validate(r):
    """Check all ranks and their reverse index without loading any model."""
    _fields(r, "space revision examined with_abstract digest include_keywords limit comparisons items")
    _text(r["space"])
    _text(r["revision"])
    count = _int(r["examined"], 1)
    observed = _int(r["with_abstract"], 0, count)
    limit = _int(r["limit"], 1, 250)
    if type(r["include_keywords"]) is not bool or not re.fullmatch("[a-f0-9]{64}", _text(r["digest"])):
        raise ValueError("Missing corpus fingerprint or retrieval configuration")
    panels = r["comparisons"]
    if type(panels) is not list or not 2 <= len(panels) <= 512 or len(panels) % 2:
        raise ValueError("Expected an all-works and an abstract-only list for every prompt")
    items, repos = _catalog(r)
    have = sum(x["with_abstract"] for x in items.values())
    if have > observed or len(items) - have > count - observed:
        raise ValueError("Too many candidates for the stated coverage")
    questions = []
    appearances = defaultdict(list)
    paths = defaultdict(dict)
    for i, panel in enumerate(panels):
        q = i // 2 + 1
        scope = _SCOPES[i % 2]
        _panel(panel, observed if i % 2 else count, limit, items)
        if _int(panel["question"]) != q or panel["scope"] != scope:
            raise ValueError("Unexpected question order")
        if not i % 2:
            if panel["prompt"] in questions:
                raise ValueError("Repeated prompt")
            questions.append(panel["prompt"])
        elif questions[-1] != panel["prompt"]:
            raise ValueError("The two scopes have different prompts")
        for h in panel["hits"]:
            work = h["work"]
            appearances[work].append(
                dict(
                    question=q,
                    scope=scope,
                    view=h["view"],
                    title_rank=h["title_rank"],
                    extended_rank=h["extended_rank"],
                )
            )
            for side in _VIEWS:
                if h[side + "_rank"] is not None:
                    paths[work][(q, scope, side)] = h[side + "_rank"]
    if set(items) != set(appearances) or any(
        digest(items[w]["appearances"]) != digest(a) for w, a in appearances.items()
    ):
        raise ValueError("Candidate appearances disagree with the rankings")
    return questions, items, repos, paths


def compare(previous, current):
    """Distinguish changes in the work list, evidence and rank under fixed queries."""
    old, first, prev, old_paths = validate(previous)
    new, second, now, new_paths = validate(current)
    keys = ("space", "revision", "include_keywords", "limit")
    if old != new or any(previous[k] != current[k] for k in keys):
        raise ValueError("Use identical ordered prompts, model revision, keyword setting and cutoff")
    old_keys, new_keys = set(first), set(second)
    compared_text = 0
    unchanged = 0
    changes = []
    counts = Counter()
    review = []
    for work in sorted(old_keys | new_keys):
        original, latest = first.get(work), second.get(work)
        reasons = []
        project_changes = []
        fields = []
        if not original:
            reasons.append("entered")
        elif not latest:
            reasons.append("left")
        else:
            fields = [k for k in _IDENTITY if original[k] != latest[k]]
            if fields:
                reasons.append("identity")
            if original["status"] != latest["status"]:
                reasons.append("status")
            for name in sorted(set(prev[work]) | set(now[work])):
                a, b = prev[work].get(name), now[work].get(name)
                if a != b:
                    project_changes.append(dict(repo=name, previous=a, current=b))
            if project_changes:
                reasons.append("code")
            if original["with_abstract"] != latest["with_abstract"]:
                reasons.append("abstract")
            if "reading_fingerprint" in original and "reading_fingerprint" in latest:
                compared_text += 1
                if original["reading_fingerprint"] != latest["reading_fingerprint"]:
                    reasons.append("text")
            if old_paths[work].keys() != new_paths[work].keys():
                reasons.append("routes")
            elif old_paths[work] != new_paths[work]:
                reasons.append("rank")
        if not reasons:
            unchanged += 1
            continue
        before = old_paths.get(work, {})
        after = new_paths.get(work, {})
        routes = [
            dict(
                question=q,
                scope=scope,
                view=view,
                previous=before.get((q, scope, view)),
                current=after.get((q, scope, view)),
            )
            for q, scope, view in sorted(set(before) | set(after))
            if before.get((q, scope, view)) != after.get((q, scope, view))
        ]

        def brief(item):
            return (
                {k: item.get(k) for k in (*_IDENTITY, "status", "with_abstract", "reading_fingerprint")}
                if item
                else None
            )

        seen = now.get(work, {})
        changes.append(
            dict(
                work=work,
                reasons=reasons,
                previous=brief(original),
                current=brief(latest),
                code_changes=project_changes,
                fields=fields,
                routes=routes,
                projects=len(seen),
                current_repos=sorted(seen) if "entered" in reasons else [],
            )
        )
        counts.update(reasons)
    priority = list(_RECHECK) + ["routes", "rank", "left"]
    changes.sort(key=lambda r: (min(priority.index(reason) for reason in r["reasons"]), r["work"]))
    for entry in changes:
        if any(tag in _RECHECK for tag in entry["reasons"]):
            review.append(dict(work=entry["work"], title=entry["current"]["title"]))
    summary = {reason: counts[reason] for reason in _REASON}
    summary.update(
        previous=len(first),
        current=len(second),
        retained=len(new_keys & old_keys),
        text_compared=compared_text,
        unknown_text=len(new_keys & old_keys) - compared_text,
        changed=len(changes),
        unchanged=unchanged,
        to_recheck=len(review),
        rank_only=sum(r["reasons"] == ["rank"] for r in changes),
    )
    scope = [{k: v[k] for k in ("digest", "examined", "with_abstract")} for v in (previous, current)]
    report = dict(
        schema=1,
        model={k: previous[k] for k in keys},
        questions=old,
        corpora=scope,
        inputs=[digest(previous), digest(current)],
        summary=summary,
        items=review,
        changes=changes,
    )
    report["pin"] = digest(report)
    return report


def export(report, folder, lang="en"):
    def tr(zh, en):
        return zh if lang == "zh" else en

    if digest({k: v for k, v in report.items() if k != "pin"}) != report.get("pin"):
        raise ValueError("Changed reading report")
    folder.mkdir(exist_ok=True, parents=True)
    if any(folder.iterdir()):
        raise ValueError("Use a new output folder to preserve earlier readings")
    c = report["summary"]
    summary = [
        (tr("本次候选", "Current shortlist"), f"{c['current']:,}"),
        (tr("新进", "Entered"), str(c["entered"])),
        (tr("退出", "Left"), str(c["left"])),
        (tr("代码变化", "Code changed"), str(c["code"])),
        (tr("需复核", "Recheck"), str(c["to_recheck"])),
        (tr("仅名次", "Rank only"), str(c["rank_only"])),
        (tr("缺逐篇指纹", "No paired text pin"), str(c["unknown_text"])),
    ]
    rows = []
    todo = {item["work"] for item in report["items"]}
    for v in report["changes"]:
        doc = v["current"] or v["previous"]
        reasons = ", ".join(tr(*_REASON[k]) for k in v["reasons"])
        source = ", ".join(sorted({str(q["question"]) for q in v["routes"]}, key=int))
        projects = ", ".join(v["current_repos"] or [u["repo"] for u in v["code_changes"]])
        rows.append(
            [
                cell(tr("复核", "Review") if v["work"] in todo else "—"),
                cell(reasons),
                cell(link(doc["link"], doc["title"]), safe=True),
                cell(doc["venue"]),
                num(doc["year"]),
                cell(source or "—"),
                cell(projects or "—"),
            ]
        )
    page = table_page(
        tr("本轮需要重看的论文", "Reading changes"),
        tr(
            "先复核文献信息或代码出现变化的记录，再读新增候选。排名退出不能证明论文已被撤回。",
            "Check changed evidence before new candidates. Leaving a shortlist does not imply withdrawal.",
        ),
        summary,
        [
            tr("处理", "Action"),
            tr("变化", "Changes"),
            tr("题名", "Title"),
            tr("来源", "Venue"),
            tr("年份", "Year"),
            tr("路径或名次变动的问题编号", "Question IDs with changed routes or ranks"),
            tr("新增或变化涉及的项目", "Projects for entries or changed observations"),
        ],
        rows,
        lang=lang,
        footer=tr(
            "以作品编号配对。只比较两份固定问题的检索记录。题名未变不保证摘要内容或外部声明未变。代码地址、许可和时效须另行核实。报告指纹 ",
            "Matched by work ID. Unchanged titles do not guarantee unchanged abstracts or external claims. Recheck projects, licenses and freshness. Report fingerprint ",
        )
        + report["pin"],
    )
    save_json(folder / "reading-changes.json", report)
    save_json(folder / "to-review.json", dict(reading_pin=report["pin"], items=report["items"]))
    (folder / "reading-changes.html").write_text(page, encoding="utf8")
