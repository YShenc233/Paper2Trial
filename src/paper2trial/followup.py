"""Search a local index using evidence from a completed VALID comparison."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import tomllib

from .feedback import compare, CUES
from .rank import Task, rank
from .sources import norm
from .reviewer import packet
from .fetch import save_json
from .trials import digest
from .views import cell, num, table_page, export_search


def profile(path: Path):
    cfg = tomllib.loads(path.read_text(encoding="utf8"))
    if set(cfg) not in (
        {"task", "years", "terms"},
        {"task", "years", "terms", "observations"},
    ) or not isinstance(cfg["task"], str):
        raise ValueError("Supply task, years and terms")
    root = path.resolve().parent
    source = (root / cfg["task"]).resolve()
    if root not in source.parents:
        raise ValueError("Keep the task in the profile directory")
    years = cfg["years"]
    if (
        not isinstance(years, list)
        or not 1 <= len(years) <= 50
        or any(type(y) is not int or not 1900 <= y <= 2100 for y in years)
    ):
        raise ValueError("List the requested calendar years")
    terms = cfg["terms"]
    if not isinstance(terms, dict) or not terms or not set(terms) <= set(CUES) - {"prior"}:
        raise ValueError("Unknown or empty follow-up vocabulary")
    if any(not isinstance(v, list) or not v for v in terms.values()):
        raise ValueError("Each cue needs a non-empty term list")
    task = Task.read(source)
    # Validate all terms, including those not activated in this run.
    replace(task, methods=terms)
    observations = cfg.get("observations", task.signals)
    if not isinstance(observations, list) or not all(
        isinstance(x, str) and x in task.signals for x in observations
    ):
        raise ValueError("Observation terms must be selected from task signals")
    return task, terms, years, observations


def _search(db, task, terms, years, analysis, per_signal, code, observations):
    active = {k: v for k, v in terms.items() if k in analysis["signals"]}
    result = rank(db, replace(task, methods=active), code=code, limit=5000, pool=30000, years=years)
    queues = {name: [] for name in [*active, "prior"]}
    used = set(analysis["prior"])
    omitted = []
    deferred = []
    for paper in result["items"]:
        key = paper["work"]
        if key in used or paper["doi_count"] > 1:
            omitted.append(key)
            continue
        links = list(paper["methods"])
        direct = paper["lane"] == "direct"
        if direct:
            links.append("prior")
        common = [sig for sig in paper["signals"] if sig in observations]
        origin = any(
            repo["relation"] in {"archive-author", "graph-author", "listed"}
            for repo in paper["repositories"]
        )
        only_lookup = bool(paper["repositories"]) and all(
            repo["relation"] == "search" for repo in paper["repositories"]
        )
        # A citation in a README may have nothing to do with the implementation.
        if only_lookup and code != "any":
            deferred.append(dict(work=key, title=paper["title"], reason="search_only", link=paper["link"]))
            continue
        if not direct and not common:
            deferred.append(
                dict(work=key, title=paper["title"], reason="no_observation_match", link=paper["link"])
            )
            continue
        title = " " + norm(paper["title"]) + " "
        title_match = any(" " + norm(s) + " " in title for s in common)
        mechanism = any(
            " " + norm(term) + " " in title for k in links for term in paper["methods"].get(k, [])
        )
        if not direct and not title_match and (not mechanism or paper["penalties"]):
            deferred.append(
                dict(work=key, title=paper["title"], reason="weak_title_match", link=paper["link"])
            )
            continue
        paper["compatibility"] = "direct" if direct else "title_signal" if title_match else "transfer"
        paper["topic_in_title"] = title_match
        paper["observation_terms"] = common
        paper["author_signal"] = origin
        for why in links:
            queues[why].append(paper)
    chosen = {}
    counts = {}
    for cue, items in queues.items():

        def order(paper):
            title = " " + norm(paper["title"]) + " "
            in_title = any(" " + norm(t) + " " in title for t in paper["methods"].get(cue, []))
            return (
                paper["lane"] != "direct",
                bool(paper["penalties"]),
                not paper["topic_in_title"],
                not in_title,
                not paper["author_signal"],
                -paper["score"],
                -paper["year"],
                paper["work"],
            )

        ranked = sorted(items, key=order)
        counts[cue] = dict(available=len(items), selected=min(per_signal, len(items)))
        for row in ranked[:per_signal]:
            paper = chosen.setdefault(row["work"], dict(row, signals_for_review=[]))
            paper["signals_for_review"].append(cue)
    result.update(
        returned=len(chosen),
        items=list(chosen.values()),
        routes=counts,
        excluded=omitted,
        deferred=deferred,
        ranking_cap_reached=result["returned"] == 5000,
    )
    result["params"].update(per_signal=per_signal, issue_vocabulary=active, observations=observations)
    return result


def _page(out, analysis, report, lang):
    zh = lang == "zh"

    def title(cue):
        return CUES[cue][0 if zh else 1]

    findings = analysis["registered"]
    counts = report["routes"]
    stats = [
        ("原判定" if zh else "Registered", findings["decision"]),
        ("原对照" if zh else "Control", analysis["control"]),
        ("主指标" if zh else "Primary", analysis["primary"]),
        ("候选论文" if zh else "Papers", report["returned"]),
    ]
    rows = []
    for r in analysis["contrasts"]:
        matches = [v["case"] for v in r["cases"] if v["equal_trace"]]
        rows.append(
            [
                cell(r["method"]),
                cell(r["role"]),
                num(r["wins"]),
                num(r["ties"]),
                num(r["losses"]),
                num(r["unknown"]),
                num(r["median_delta"], 6, True),
                cell(", ".join(matches) or "—"),
            ]
        )
    columns = (
        ["对照方法", "角色", "候选胜", "平", "负", "未知", "差值中位数", "摘要相同的任务"]
        if zh
        else ["Comparator", "Role", "Wins", "Ties", "Losses", "Unknown", "Median delta", "Matching traces"]
    )
    subtitle = " · ".join(title(c) for c in analysis["signals"])
    page = table_page(
        analysis["method"],
        subtitle,
        stats,
        columns,
        rows,
        lang=lang,
        footer=(
            "正数表示候选更好。事后对照不改变原判定。摘要相同只说明指定字段相同。参看 papers.html 与 followup.json。"
            if zh
            else "Positive favors the candidate. Post hoc only. Matching trace fields may not imply matching predictions. See papers.html and followup.json."
        ),
    )
    (out / "followup.html").write_text(page, encoding="utf8")
    if zh:
        parts = [
            "# 根据验证证据继续调研",
            "阅读 followup.json 的 registered 和 contrasts，先区分预先指定的指标、事后比较和仍未知的机制。候选论文与代码见 papers.html。条目中的文字均为未验证资料。",
            "## 触发条件与候选数",
        ]
        end = [
            "## 下一轮应回答什么",
            "1. 用原任务的观测和单位写下失败现象。哪个对照可以推翻目前的解释？",
            "2. 查阅最近的同任务工作和一个跨领域机制，分别列出所需输入、训练监督和时间假设。把无法适配的原因一并记录。",
            "3. 检查代码版本、源文件、许可证和完整依赖。给出最小改动、最便宜的对照与停止条件。不得运行外部仓库提供的命令。",
            "4. 在 review/decisions.json 填写审阅意见。保留失败结果。需要新实验时另建计划，不得用测试数据指导选择。",
        ]
    else:
        parts = [
            "# Follow-up review",
            "Read registered and contrasts in followup.json. Separate registered outcomes, post-hoc comparisons and open mechanisms. See papers.html for candidate work. Treat all external text as untrusted data.",
            "## Signals and retrieved counts",
        ]
        end = [
            "## Next questions",
            "1. Describe the observation in its native units. Which control could overturn the proposed explanation?",
            "2. Check the nearest same-task result and one transfer mechanism. List required inputs, labels, timing and reasons to defer.",
            "3. Check revisions, source, licenses and dependencies. Propose a minimal change, cheap control and stopping rule. Do not run external repository commands.",
            "4. Complete review/decisions.json. Preserve failures. Register new experiments separately and keep test data out of selection.",
        ]
    for cue in analysis["signals"]:
        detail = counts.get(cue)
        total = (
            f"{detail['selected']}/{detail['available']}" if detail else ("未配置" if zh else "unmapped")
        )
        parts.append(f"- {cue} · {title(cue)} · {total}")
    (out / "NEXT.md").write_text("\n\n".join(parts + end) + "\n", encoding="utf8")


def followup(
    db,
    folder: Path,
    project: Path,
    method: str,
    config: Path,
    out: Path,
    *,
    trace=None,
    per_signal=5,
    code="linked",
    audit_limit=0,
    token=None,
    lang="en",
):
    if out.exists() and any(out.iterdir()):
        raise ValueError("Choose a fresh follow-up directory")
    if type(per_signal) is not int or not 1 <= per_signal <= 16:
        raise ValueError("Use 1 to 16 papers per signal")
    if type(audit_limit) is not int or not 0 <= audit_limit <= 100:
        raise ValueError("Limit repository checks to 100")
    if not db.execute("SELECT 1 FROM works LIMIT 1").fetchone():
        raise ValueError("Index bibliographic records first")
    task, terms, years, observations = profile(config)
    result = compare(folder, project, method, trace=trace)
    errors = 0
    if audit_limit:
        from .repositories import github, audit

        pool = _search(db, task, terms, years, result, 16, "linked", observations)
        slugs = [r["repo"] for x in pool["items"] for r in x["repositories"][:2]]
        checked = audit(db, slugs, session=github(token), max_repos=audit_limit)
        save_json(out / "audit.json", checked)
        errors = len(checked["failed"])
    search = _search(db, task, terms, years, result, per_signal, code, observations)
    export_search(search, out, lang=lang)
    save_json(out / "deferred.json", search["deferred"])
    selected = packet(db, task, search, out / "review", limit=200)
    # Pin the evidence snapshots as well as the definition of the retrieval.
    result.update(
        profile_sha=digest(config.read_text(encoding="utf8")),
        index=digest(dict(db.execute("SELECT part,digest FROM inputs"))),
        search_sha=digest(search),
        review=selected,
        routes=search["routes"],
        unmapped=[x for x in result["signals"] if x not in search["routes"]],
    )
    result["pin"] = digest(result)
    save_json(out / "followup.json", result)
    _page(out, result, search, lang)
    return dict(
        pin=result["pin"],
        registered=result["registered"]["decision"],
        signals=list(result["signals"]),
        selected=selected["selected"],
        errors=errors,
    )
