"""Compare retrieval at identical cutoffs and preserve both sides of every disagreement."""

from __future__ import annotations

from collections import defaultdict
import hashlib
import math

from . import semantic
from .fetch import save_json
from .rank import code_options
from .views import cell, link, num, table_page


def reading_fingerprint(row, include_keywords):
    """Pin full local reading fields even when the encoder truncates a long abstract."""
    from .trials import digest as pin

    return pin([row["title"], row["keywords"] if include_keywords else "", row["abstract"] or ""])


def choose_works(db, items):
    """Resolve work IDs against the local index, ignoring any supplied abstracts and links."""
    expected = {}
    for record in items:
        key = record["work"]
        if (
            not isinstance(key, str)
            or not key
            or not isinstance(record.get("title"), str)
            or not record["title"].strip()
        ):
            raise ValueError("Reading list requires indexed work IDs and titles")
        if key in expected:
            raise ValueError("Repeated work in reading list")
        expected[key] = record["title"]
    if not expected:
        raise ValueError("Empty reading list")
    for batch in semantic.batches(db, works=expected):
        for item in batch:
            if item["title"] != expected[item["work"]]:
                raise ValueError("Stale title in reading list")
            expected[item["work"]] = None
    if any(v is not None for v in expected.values()):
        raise ValueError("Reading list includes missing, unresolved or non-public entries")
    return set(expected)


def compare(a, b):
    """Pair by work, preserve deterministic tie order, and leave missing ranks empty."""
    left = {w: (i, s) for i, (s, w) in enumerate(a, 1)}
    right = {w: (i, s) for i, (s, w) in enumerate(b, 1)}
    if len(left) != len(a) or len(a) != len(b) or len(right) != len(b):
        raise ValueError("Provide equally sized rankings of unique works")
    hits = []
    for work in left.keys() | right.keys():
        i, x = left.get(work, (None, None))
        j, y = right.get(work, (None, None))
        delta = None if i is None or j is None else i - j
        hits.append(
            dict(
                work=work,
                title_rank=i,
                extended_rank=j,
                rank_change=delta,
                title_score=x,
                extended_score=y,
                view="both" if i and j else "title" if i else "extended",
            )
        )
    both = len(left.keys() & right.keys())
    return dict(
        cutoff=len(a),
        shared=both,
        title_only=len(left) - both,
        extended_only=len(right) - both,
        union=len(hits),
        jaccard=both / len(hits) if hits else None,
        hits=sorted(
            hits,
            key=lambda x: (min(x["title_rank"] or math.inf, x["extended_rank"] or math.inf), x["work"]),
        ),
    )


def evaluate(db, root, prompts, *, limit=20, threads=4, include_keywords=False, progress=None, **filters):
    """Use a fixed corpus twice. The observed-only contrast removes papers lacking an abstract."""
    import numpy as np

    if (
        not 1 <= len(prompts) <= 256
        or any(not p.strip() for p in prompts)
        or len(set(prompts)) != len(prompts)
    ):
        raise ValueError("Provide one to 256 distinct questions")
    if not 1 <= limit <= 250 or not 1 <= threads <= 64:
        raise ValueError("Use 1 to 250 hits per list and 1 to 64 threads")
    encoder = semantic.Encoder(root, threads=threads)
    # Stable blocks isolate the first questions from later additions and
    # cap similarity memory at 32 columns for each document batch.
    queries = [(i, encoder.encode(prompts[i : i + 32])) for i in range(0, len(prompts), 32)]
    store = semantic.vector_store(root)
    heads = defaultdict(list)
    counts = dict(all=0, observed=0)
    digest = hashlib.sha256()
    try:
        for rows in semantic.batches(db, **filters):
            observed = np.array([i for i, r in enumerate(rows) if (r["abstract"] or "").strip()], dtype=int)
            counts["all"] += len(rows)
            counts["observed"] += len(observed)
            headings = [
                dict(work=r["work"] + "-title", title=r["title"], abstract="", keywords="") for r in rows
            ]
            body = (
                rows
                if include_keywords
                else [
                    dict(
                        work=r["work"] + "-without-keywords",
                        title=r["title"],
                        keywords="",
                        abstract=r["abstract"] or "",
                    )
                    for r in rows
                ]
            )
            for r, p in zip(rows, body, strict=True):
                digest.update(
                    (r["work"] + "\0" + semantic.fingerprint(semantic.document(p)) + "\n").encode()
                )
            for view, entries in (("title", headings), ("extended", body)):
                embedded = semantic.matrix(store, entries, encoder)
                for start, block in queries:
                    sims = embedded @ block.T
                    if not np.isfinite(sims).all():
                        raise ValueError("Non-finite similarity")
                    for subset, indices in (("all", np.arange(len(rows))), ("observed", observed)):
                        for j in range(len(block)):
                            picked = indices[np.argsort(-sims[indices, j], kind="stable")[:limit]]
                            added = [(float(sims[i, j]), rows[i]["work"]) for i in picked]
                            key = (subset, start + j, view)
                            heads[key] = sorted(heads[key] + added, key=lambda x: (-x[0], x[1]))[:limit]
            if progress:
                progress(dict(counts))
    finally:
        store.close()
    if not counts["all"]:
        raise ValueError("No eligible public records in this scope")
    panels = []
    selected = defaultdict(list)
    for i, prompt in enumerate(prompts):
        for scope, total in counts.items():
            stats = compare(heads[scope, i, "title"], heads[scope, i, "extended"])
            result = dict(question=i + 1, prompt=prompt, scope=scope, eligible=total, **stats)
            panels.append(result)
            for e in result["hits"]:
                selected[e["work"]].append(
                    dict(
                        question=i + 1,
                        scope=scope,
                        view=e["view"],
                        title_rank=e["title_rank"],
                        extended_rank=e["extended_rank"],
                    )
                )
    items = []
    for w, evidence in selected.items():
        r = db.execute("SELECT * FROM works WHERE work=?", (w,)).fetchone()
        item = {k: r[k] for k in ("work", "title", "year", "venue", "link", "status", "doi", "doi_count")}
        item.update(
            with_abstract=bool((r["abstract"] or "").strip()),
            reading_fingerprint=reading_fingerprint(r, include_keywords),
            repositories=code_options(db, w),
            appearances=evidence,
        )
        items.append(item)
    return dict(
        space=semantic.SPACE,
        revision=semantic.REVISION,
        examined=counts["all"],
        with_abstract=counts["observed"],
        digest=digest.hexdigest(),
        include_keywords=include_keywords,
        limit=limit,
        comparisons=panels,
        items=items,
    )


def export(result, target, lang="en"):
    def tr(zh, en):
        return zh if lang == "zh" else en

    items = {row["work"]: row for row in result["items"]}
    labels = dict(
        both=tr("共同命中", "Both"),
        title=tr("仅标题路", "Title only"),
        extended=tr("仅扩展路", "Extended only"),
    )
    rows = []
    index = []
    scopes = dict(all=tr("全范围", "All"), observed=tr("带摘要", "With abstract"))
    for t in result["comparisons"]:
        intro = [num(t["question"]), cell(scopes[t["scope"]])]
        index.append(
            [
                *intro,
                cell(t["prompt"]),
                num(t["eligible"]),
                num(t["cutoff"]),
                num(t["shared"]),
                num(t["union"]),
                num(t["jaccard"], 3),
            ]
        )
        for e in t["hits"]:
            item = items[e["work"]]
            sources = [link(r["url"], r["repo"]) for r in item["repositories"][:2]]
            rows.append(
                [
                    *intro,
                    cell(labels[e["view"]]),
                    num(e["title_rank"]),
                    num(e["extended_rank"]),
                    cell(link(item["link"], item["title"]), safe=True),
                    cell(item["year"]),
                    cell(item["venue"]),
                    cell(tr("有", "Yes") if item["with_abstract"] else tr("缺", "Missing")),
                    cell("<br>".join(sources), safe=True),
                ]
            )
    title = tr("检索盲点", "Retrieval blind spots")
    explain = tr("扩展路使用标题和摘要", "Extended view uses title and abstract")
    if result["include_keywords"]:
        explain += tr("及可用关键词", " plus available keywords")
    footer = tr(
        "未进入前列的名次留空。差异只能说明排序敏感，不能估计漏检率或录用率。",
        "Absent ranks are blank. Differences measure sensitivity. They do not estimate recall or acceptance.",
    )
    stats = [
        (tr("范围", "Scope"), result["examined"]),
        (tr("带摘要", "With abstract"), result["with_abstract"]),
        (tr("每路上限", "Limit per route"), result["limit"]),
        (tr("联合阅读清单", "Unique leads"), len(items)),
    ]
    for f, table, headings in [
        (
            "overlap",
            index,
            [
                tr("问题", "Question"),
                tr("范围", "Scope"),
                tr("检索语句", "Prompt"),
                tr("候选", "Eligible"),
                tr("各取", "Cutoff"),
                tr("交集", "Shared"),
                tr("并集", "Union"),
                "Jaccard",
            ],
        ),
        (
            "papers",
            rows,
            [
                tr("问题", "Question"),
                tr("范围", "Scope"),
                tr("命中", "View"),
                tr("标题名次", "Title rank"),
                tr("扩展名次", "Extended rank"),
                tr("文献", "Paper"),
                tr("年份", "Year"),
                tr("来源", "Venue"),
                tr("摘要", "Abstract"),
                tr("代码线索", "Code leads"),
            ],
        ),
    ]:
        page = table_page(title, explain, stats, headings, table, lang=lang, footer=footer)
        target.mkdir(parents=True, exist_ok=True)
        (target / (f + ".html")).write_text(page, encoding="utf8")
    save_json(target / "papers.json", result)
