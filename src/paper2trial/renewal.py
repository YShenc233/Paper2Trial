"""Carry a scientist's completed reviews between two evidence snapshots."""

from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .fetch import save_json
from .reviewer import check_decisions, evidence_digest, REVIEW
from .trials import digest
from .views import cell, h, link, table_page


def _read(directory: Path):
    def read(name):
        return json.loads((directory / name).read_text(encoding="utf8"))

    package = read("evidence.json")
    if package.get("schema") != 2:
        raise ValueError("Both review packets must include the task contract")
    return package, read("decisions.json")


def _proof(item):
    """Exclude retrieval neighbors only. Keep prompt, abstract and all code evidence."""
    signals = item.get("signals")
    if isinstance(signals, dict):
        return {**item, "signals": {k: v for k, v in signals.items() if k != "neighbors"}}
    return item


def reconcile(previous, decisions, current, blank, *, allow_rank_changes=False):
    """A fresh packet is mandatory. Never edit either input or approve a new paper."""
    if previous.get("schema") != 2 or current.get("schema") != 2:
        raise ValueError("Carry requires schema 2 packets")
    # Verify identity and completeness before looking at a single decision.
    # A stale adaptation must not prevent rechecking unrelated work.
    masked = {
        **decisions,
        "cards": [dict(work=c["work"], decision="unreviewed") for c in decisions["cards"]],
    }
    check_decisions(previous, masked)
    check_decisions(current, blank)
    if any(card["decision"] != "unreviewed" for card in blank["cards"]):
        raise ValueError("Supply a fresh, unreviewed destination packet")
    past = {row["work"]: row for row in previous["evidence"]}
    old = {c["work"]: c for c in decisions["cards"]}
    draft = {c["work"]: c for c in blank["cards"]}
    contract = current["task"] == previous["task"] and current.get("policy") == previous.get("policy")
    changes = []
    cards = []
    for row in current["evidence"]:
        work = row["work"]
        same = work in past and digest(past[work]) == digest(row)
        ranks = work in past and not same and digest(_proof(past[work])) == digest(_proof(row))
        if work not in old:
            state = "new"
        elif not contract:
            state = "contract_changed"
        elif not same and not ranks:
            state = "evidence_changed"
        elif ranks and not allow_rank_changes:
            state = "neighbors_changed"
        elif old[work]["decision"] == "unreviewed":
            state = "pending"
        elif (
            any(v for k, v in draft[work].items() if k not in ("decision", "work", "license_review"))
            or draft[work].get("license_review", "pending") != "pending"
        ):
            state = "draft_preserved"
        else:
            pin = evidence_digest(current["task"], [row])
            one = {**current, "evidence": [row], "input_digest": pin}
            try:
                check_decisions(one, dict(input_digest=pin, cards=[old[work]]))
            except (ValueError, KeyError, TypeError, AttributeError):
                state = "review_invalid"
            else:
                state = "reused_after_rerank" if ranks else "reused"
        record = old[work] if state.startswith("reused") else draft[work]
        cards.append(record.copy())
        changes.append(
            dict(
                work=work,
                state=state,
                previous=old.get(work, {}).get("decision"),
                decision=record["decision"],
            )
        )
    for work in sorted(past.keys() - draft.keys()):
        changes.append(dict(work=work, state="absent", previous=old[work]["decision"], decision=None))
    result = dict(input_digest=current["input_digest"], cards=cards)
    check_decisions(current, result)
    audit = dict(
        previous=previous["input_digest"],
        current=current["input_digest"],
        previous_decisions=digest(decisions),
        fresh_decisions=digest(blank),
        result=digest(result),
        allow_rank_changes=allow_rank_changes,
        counts=dict(Counter(a["state"] for a in changes)),
        changes=changes,
        executed=False,
    )
    return result, audit


def render(package, decisions, audit, *, lang):
    """Render the human view from exactly the decisions used by the bridge."""
    accepted = check_decisions(package, decisions)
    zh = lang == "zh"
    changes = {entry["work"]: entry["state"] for entry in audit["changes"]}
    cards = {c["work"]: c for c in decisions["cards"]}
    names = {
        "reimplement": "独立实现",
        "adapt": "适配",
        "defer": "搁置",
        "reject": "排除",
        "unreviewed": "待审",
    }
    reasons = {
        "reused": "证据一致",
        "reused_after_rerank": "仅检索近邻变化",
        "new": "新增",
        "evidence_changed": "证据变化",
        "contract_changed": "任务变化",
        "neighbors_changed": "近邻变化",
        "review_invalid": "旧审阅已失效",
        "pending": "尚未审阅",
        "draft_preserved": "保留手写草稿",
    }

    def links(entries):
        return "<br>".join(
            link(s, str(i + 1)) if str(s).startswith("https://") else h(s) for i, s in enumerate(entries)
        )

    rows = []
    for item in package["evidence"]:
        c = cards[item["work"]]
        title = h(item.get("title", item["work"]))
        sources = item.get("sources", [])
        url = next((s.get("link") for s in sources if s.get("link")), None)
        if url:
            title = link(url, item.get("title", item["work"]))
        status = c["decision"]
        state = changes[c["work"]]
        reason = reasons.get(state, state) if zh else state
        details = h(c.get("repo", "")) + " " + h(str(c.get("revision", ""))[:10])
        rows.append(
            [
                cell(
                    title + "<br>" + h(str(item.get("venue", "")) + " " + str(item.get("year", ""))),
                    safe=True,
                ),
                cell(h(names[status] if zh else status) + "<br>" + h(reason), safe=True),
                cell(c.get("transfer_mechanism", "")),
                cell(c.get("counterexample", "")),
                cell(c.get("cheap_control", "")),
                cell(c.get("matched_ablation", "")),
                cell(c.get("falsifier", "")),
                cell(links(c.get("nearest_prior_art", [])), safe=True),
                cell(details + "<br>" + links(c.get("source_line_references", [])), safe=True),
                cell(c.get("adapter", "")),
            ]
        )
    labels = (
        [
            "论文",
            "处理方式",
            "可迁移机制",
            "反例",
            "低成本对照",
            "匹配消融",
            "推翻条件",
            "前作",
            "来源",
            "适配器",
        ]
        if zh
        else [
            "Paper",
            "Review",
            "Mechanism",
            "Counterexample",
            "Cheap control",
            "Matched ablation",
            "Falsifier",
            "Prior art",
            "Evidence",
            "Adapter",
        ]
    )
    stats = list(
        zip(
            ["文献", "复用审阅", "待审", "可接入"] if zh else ["Works", "Carried", "Pending", "Eligible"],
            [
                len(rows),
                sum(v.startswith("reused") for v in changes.values()),
                sum(v["decision"] == "unreviewed" for v in cards.values()),
                len(accepted),
            ],
        )
    )
    return table_page(
        "机制审阅" if zh else "Mechanism reviews",
        "证据、许可或任务发生变化时重新审阅。适配器需另行核验和绑定。"
        if zh
        else "Changes in evidence, licensing or task require review. Bind the local implementation separately.",
        stats,
        labels,
        rows,
        lang=lang,
        footer=package["input_digest"],
    )


def carry(previous: Path, current: Path, out: Path, *, allow_rank_changes=False, lang="en"):
    if out.exists() or out.is_symlink():
        raise ValueError("Choose a new output directory")
    old, decisions = _read(previous)
    new, blank = _read(current)
    merged, audit = reconcile(old, decisions, new, blank, allow_rank_changes=allow_rank_changes)
    page = render(new, merged, audit, lang=lang)
    out.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=out.parent) as folder:
        staging = Path(folder) / "packet"
        save_json(staging / "evidence.json", new)
        save_json(staging / "decisions.json", merged)
        save_json(staging / "changes.json", audit)
        (staging / "review.html").write_text(page, encoding="utf8")
        (staging / "REVIEW.md").write_text(REVIEW, encoding="utf8")
        check_decisions(*_read(staging))
        if out.exists() or out.is_symlink():
            raise ValueError("Output was created during review")
        staging.rename(out)
    return audit
