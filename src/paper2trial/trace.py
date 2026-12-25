"""Trace public project leads back to local papers. Never trust or execute README content."""

from __future__ import annotations

import base64
from collections import Counter
import hashlib
from pathlib import PurePosixPath
import re
import time
from urllib.parse import quote

import requests

from .fetch import save_json
from .repositories import RateLimit, _api, _contains, _slug, github, inspect, project_key
from .sources import norm
from .views import cell, link, table_page

EXTENSIONS = frozenset(
    ".py .ipynb .c .cpp .cu .cxx .jl .m .r .rs .java .scala .lua .js .ts .go .rb .swift .f90 .pl .kt .cs".split()
)
IGNORED = frozenset(".github vendor third_party node_modules dist docs doc site build .venv venv".split())
MAX_README = 256 * 1024
ADMISSION = frozenset({"accepted", "indexed", "journal"})
SIGNAL = re.compile(
    r"\b(implementation|implemented|implements|source code|code for|official code|training code|reimplementation|reproduces?)\b|代码实现|源码|论文复现"
)


def _doi_exists(doc, doi):
    if not re.fullmatch(r"10\.\d{4,9}/\S+", doi):
        return False
    return bool(re.search(r"(?<![\w.])" + re.escape(doi) + r"(?=$|[\s\]>)},;'\"]|\.(?![\w./]))", doc))


def prepare(rows):
    """Take only resolved works. A report path is never used as a source of search queries."""
    eligible = []
    seen = set()
    for row in rows:
        if row["work"] in seen:
            raise ValueError("Repeated work in trace input")
        seen.add(row["work"])
        if row["status"] not in ADMISSION or row["doi_count"] > 1:
            continue
        title = row["title"]
        eligible.append(
            dict(
                work=row["work"],
                title=title,
                link=row["link"],
                normalized=norm(title),
                key=project_key(title),
                doi=(row["doi"] or "").casefold().strip(),
            )
        )
    if not 1 <= len(eligible) <= 5000:
        raise ValueError("Trace requires 1 to 5,000 public, unambiguous works")
    counts = Counter(item["key"] for item in eligible)
    for item in eligible:
        if counts[item["key"]] != 1:
            item["key"] = ""
    return sorted(eligible, key=lambda z: z["work"])


def match(papers, *, repo, description, readme, code_count):
    """Give independent metadata, README and file evidence for each candidate pair."""
    body = readme.casefold()
    doc = norm(body)
    # A reference to a separate project must not inherit the first implementation claim.
    opening = re.split(
        r"(?im)^\s*(?:#{1,6}\s*)?(?:citations?|references?|related work|bibliography|news|other projects)\s*[:#]*\s*$",
        body[:1800],
        maxsplit=1,
    )[0]
    intro = norm(opening)
    about = norm(description or "")
    slug = norm(repo.split("/")[1])
    hits = []
    for paper in papers:
        title, key = paper["normalized"], paper["key"]
        title_ok = len(title) >= 25 and len(title.split()) >= 4
        signals = []
        if title_ok and _contains(doc, title):
            signals.append("readme_title")
        if title_ok and (_contains(about, title) or title == slug):
            signals.append("project_title")
        if key and (_contains(slug, key) or _contains(about, key)):
            signals.append("project_name")
        doi = paper["doi"]
        if doi and doi in body and _doi_exists(body, doi):
            signals.append("readme_doi")
        if not signals:
            continue
        anchor = "project_title" in signals or "project_name" in signals
        explicit = bool(SIGNAL.search(about) or SIGNAL.search(intro))
        identity = any(k in signals for k in ("readme_title", "project_title", "readme_doi"))
        near_start = title_ok and _contains(intro, title) and len(intro.partition(title)[0].split()) <= 16
        if near_start:
            signals.append("opening_title")
        if code_count and identity and (anchor or (explicit and near_start)):
            status = "implementation_lead"
        elif identity:
            status = "mention"
        else:
            status = "name_only"
        hits.append(
            dict(work=paper["work"], evidence=signals, kind=status, implementation_language=explicit)
        )
    return hits


def _readme(session, repo, sha):
    res = _api(session, "/repos/" + repo + "/readme", params={"ref": sha})
    if res.status_code == 404:
        return "", {"status": "missing"}
    res.raise_for_status()
    blob = res.json()
    if blob.get("type") != "file" or blob.get("encoding") != "base64":
        return "", {"status": "unreadable"}
    data = blob.get("content") or ""
    if len(data) > MAX_README * 2 or blob.get("size", 0) > MAX_README:
        return "", {"status": "oversize"}
    raw = base64.b64decode("".join(data.split()), validate=True)
    if len(raw) > MAX_README:
        return "", {"status": "oversize"}
    if not raw or b"\0" in raw:
        return "", {"status": "unreadable"}
    return raw.decode("utf8", "replace"), {"status": "read", "sha256": hashlib.sha256(raw).hexdigest()}


def _files(session, repo, sha):
    response = _api(session, f"/repos/{repo}/git/trees/{sha}", params={"recursive": "1"})
    response.raise_for_status()
    result = response.json()
    examples, count = [], 0
    for item in result["tree"]:
        if (
            item.get("type") != "blob"
            or item.get("mode") not in ("100644", "100755")
            or not item.get("size")
        ):
            continue
        raw = item["path"]
        path = PurePosixPath(raw)
        if (
            path.is_absolute()
            or ".." in path.parts
            or set(path.parts) & IGNORED
            or path.suffix.lower() not in EXTENSIONS
        ):
            continue
        count += 1
        if len(examples) < 4:
            examples.append(raw)
    return dict(truncated=bool(result["truncated"]), count=count, examples=examples)


def scan(session, slug, papers, *, description=""):
    snapshot = inspect(slug, session)
    state = snapshot["state"]
    if state != "available" or snapshot["info"].get("fork"):
        return {"state": "fork" if state == "available" else state, "hits": []}
    actual = snapshot["info"]["full_name"]
    sha = snapshot["revision"]
    readme, proof = _readme(session, actual, sha)
    files = _files(session, actual, sha)
    hits = match(papers, repo=actual, description=description, readme=readme, code_count=files["count"])
    return dict(
        state="scanned",
        project=actual,
        revision=sha,
        spdx=snapshot["spdx"],
        checked=snapshot["checked"],
        description_sha256=hashlib.sha256(description.encode()).hexdigest(),
        readme=proof,
        code=files,
        hits=hits,
    )


def _sources(queries, repos, pages):
    if not 1 <= pages <= 10 or len(queries) > 10 or len(repos) > 500:
        raise ValueError("Use 1–10 pages per query, up to 10 queries and 500 repositories")
    if not queries and not repos:
        raise ValueError("Specify --query or --repo")
    for query in queries:
        if (
            not re.fullmatch(r'[\w ./+&()"-]{2,150}', query)
            or query.count('"') % 2
            or not query.strip(' "')
        ):
            raise ValueError("Use plain, public keywords or quoted phrases only")
    return list(dict.fromkeys(_slug(r) for r in repos))


def seeds(session, queries, repos, pages, delay):
    """Search by generic project keywords. Never send local titles or research questions."""
    names = {r.lower(): (r, "") for r in _sources(queries, repos, pages)}
    stats = []
    errors = []
    last = None
    for query in dict.fromkeys(queries):
        meta = dict(query=query, pages=0, returned=0, reported=None, incomplete=False)
        stats.append(meta)
        for page in range(1, pages + 1):
            if last is not None:
                wait = delay - (time.monotonic() - last)
                if wait > 0:
                    time.sleep(wait)
            last = time.monotonic()
            params = {
                "q": query + " in:name,description is:public archived:false fork:false",
                "per_page": 100,
                "page": page,
            }
            try:
                result = _api(session, "/search/repositories", params=params)
                result.raise_for_status()
                data = result.json()
                meta.update(
                    reported=data["total_count"],
                    pages=page,
                    returned=meta["returned"] + len(data["items"]),
                    incomplete=meta["incomplete"] or data["incomplete_results"],
                )
                for item in data["items"]:
                    if item.get("private") is not False or item.get("visibility", "public") != "public":
                        continue
                    if item.get("fork") or item.get("archived") or item.get("disabled"):
                        continue
                    slug = _slug(item["full_name"])
                    names.setdefault(slug.lower(), (slug, item.get("description") or ""))
                if len(data["items"]) < 100 or page * 100 >= meta["reported"]:
                    break
            except RateLimit:
                return names, stats, [*errors, dict(stage="search", reason="RateLimit", query=query)]
            except (requests.RequestException, KeyError, ValueError) as exc:
                errors.append(dict(stage="search", reason=type(exc).__name__, query=query))
                break
    return names, stats, errors


def trace(
    rows,
    *,
    queries=(),
    repos=(),
    limit=10,
    pages=1,
    session=None,
    delay=1.05,
    search_delay=6.5,
    progress=None,
):
    """Scan a bounded set of public roots. Results never change index links or the license policy."""
    papers = prepare(rows)
    if not 1 <= limit <= 500:
        raise ValueError("Trace limit must be 1 to 500 repositories")
    session = session or github()
    names, stats, errors = seeds(session, queries, repos, pages, search_delay)
    selected = list(names.values())[:limit]
    snapshots = []
    metadata = dict(
        queries=stats,
        limit=limit,
        found=len(names),
        planned=len(selected),
        papers=papers,
        checked=snapshots,
        errors=errors,
        complete=False,
    )
    if not any(err["reason"] == "RateLimit" for err in errors):
        for index, (slug, description) in enumerate(selected):
            try:
                result = scan(session, slug, papers, description=description)
                if result["state"] == "private":
                    result = dict(state="unavailable", hits=[])
                else:
                    result.update(repo=slug)
                snapshots.append(result)
            except RateLimit:
                errors.append(dict(stage="inspect", position=index, reason="RateLimit"))
                break
            except (requests.RequestException, KeyError, ValueError) as exc:
                errors.append(dict(stage="inspect", position=index, reason=type(exc).__name__))
            if progress and (index + 1) % 10 == 0:
                progress(metadata)
            if delay and index + 1 < len(selected):
                time.sleep(delay)
    metadata["complete"] = not errors and len(snapshots) == len(selected)
    return metadata


def summary(report):
    hits = [h for r in report["checked"] for h in r["hits"]]
    return dict(
        papers=len(report["papers"]),
        found=report["found"],
        planned=report["planned"],
        checked=len(report["checked"]),
        scanned=sum(r["state"] == "scanned" for r in report["checked"]),
        pairs=len(hits),
        works=len({x["work"] for x in hits}),
        leads=sum(x["kind"] == "implementation_lead" for x in hits),
        mentions=sum(x["kind"] == "mention" for x in hits),
        names=sum(x["kind"] == "name_only" for x in hits),
        errors=len(report["errors"]),
    )


def export(report, target, *, lang="en"):
    def tr(zh, en):
        return zh if lang == "zh" else en

    target.mkdir(parents=True, exist_ok=True)
    save_json(target / "trace.json", report)
    stats = summary(report)
    works = {p["work"]: p for p in report["papers"]}
    labels = {
        "implementation_lead": tr("实现线索", "Implementation lead"),
        "mention": tr("提及", "Mention"),
        "name_only": tr("仅名称", "Name only"),
    }
    rows = []
    for snap in report["checked"]:
        for hit in snap["hits"]:
            paper = works[hit["work"]]
            code = snap["code"]
            uri = f"https://github.com/{snap['project']}/tree/{snap['revision']}"
            count = f"{code['count']:,}" + ("+" if code["truncated"] else "")
            files = [
                link(uri.replace("/tree/", "/blob/") + "/" + quote(path, safe="/"), path)
                for path in code["examples"]
            ]
            rows.append(
                (
                    hit["kind"],
                    paper["title"],
                    [
                        cell(labels[hit["kind"]]),
                        cell(link(paper["link"], paper["title"]), safe=True),
                        cell(link(uri, snap["project"]), safe=True),
                        cell(" · ".join(hit["evidence"])),
                        cell(count, "num", code["count"]),
                        cell(snap["spdx"]),
                        cell("<br>".join(files), safe=True),
                    ],
                )
            )
    cards = [
        (tr("论文", "Works"), stats["papers"]),
        (tr("已检查", "Checked"), f"{stats['checked']}/{stats['planned']}"),
        (tr("实现线索", "Implementation leads"), stats["leads"]),
        (tr("出错", "Errors"), stats["errors"]),
    ]
    columns = [
        tr("等级", "Class"),
        tr("论文", "Paper"),
        tr("仓库", "Repository"),
        tr("匹配依据", "Signals"),
        tr("源码文件", "Source files"),
        tr("许可标记", "SPDX hint"),
        tr("抽查路径", "Sample paths"),
    ]
    intro = tr(
        "固定提交的 README 与文件树核对。仓库描述来自搜索当时。加号表示文件树被截断。",
        "README and file paths at pinned commits. Descriptions reflect search time. A plus marks a truncated tree.",
    )
    note = tr(
        "线索须人工核实。文件名不能证明可运行、作者身份或复用权。无命中仓库及错误见 trace.json。",
        "Verify leads manually. Paths establish neither execution, authorship nor reuse rights. See trace.json for misses and errors.",
    )
    if "reuse" in report:
        reused = report["reuse"]["pinned"]
        intro += tr(
            f" 沿用了 {reused} 个已核对版本，只复核索引中的关联。",
            f" Reused {reused} pinned snapshots for indexed links. These are historical checks.",
        )
    if not report["complete"]:
        intro = tr("部分结果。", "Partial result. ") + intro
    page = table_page(
        tr("论文代码线索", "Paper–code leads"),
        intro,
        cards,
        columns,
        [row for _, _, row in sorted(rows, key=lambda x: (list(labels).index(x[0]), x[1]))],
        lang=lang,
        footer=note,
    )
    (target / "trace.html").write_text(page, encoding="utf8")
