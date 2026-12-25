"""A read-only handoff for finite validation queues and a separate research budget.

Only already accepted, detached work counts as unattended work. Times describe
two FIFO scenarios at the stated parallelism. Neither is a performance bound.
"""

from __future__ import annotations

from datetime import UTC, datetime
from heapq import heapreplace
from pathlib import Path
import re

from .fetch import save_json
from .populations import _fields, _integer, _name
from .trials import digest
from .views import cell, num, table_page

_HASH = re.compile("[0-9a-f]{64}")
_STAGES = ("running", "queued", "prepared", "investigate", "failed", "review")
_MAX = 100000


def _time(stamp):
    if type(stamp) is not str or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", stamp
    ):
        raise ValueError("Use a UTC timestamp with whole seconds ending in Z")
    return datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def _positive(n, maximum):
    if not 1 <= _integer(n) <= maximum:
        raise ValueError("Quantity outside supported range")
    return n


def _project(items, workers, index):
    # One job occupies one worker. List scheduling uses the next free worker.
    slots = [0] * workers
    for item in items:
        if item["stage"] not in ("running", "queued"):
            continue
        for _ in range(item["jobs"]):
            heapreplace(slots, slots[0] + item["minutes"][index])
    return min(slots), max(slots)


def _study(entry, known):
    if not isinstance(entry, dict) or entry.get("stage") not in _STAGES:
        raise ValueError("Unknown study stage")
    stage = entry["stage"]
    registered = stage not in ("investigate",)
    fields = "id stage question next" + (" evidence protocol control falsifier" if registered else "")
    active = stage in ("running", "queued")
    _fields(entry, fields + (" jobs minutes" if active else ""))
    out = {k: _name(entry[k]) for k in fields.split()}
    if out["id"] in known:
        raise ValueError("Duplicate study ID")
    known.add(out["id"])
    if registered and not _HASH.fullmatch(out["protocol"]):
        raise ValueError("Supply a SHA-256 of the frozen protocol")
    if active:
        times = entry["minutes"]
        if (
            type(times) is not list
            or len(times) != 2
            or not 1 <= _integer(times[0]) <= _integer(times[1]) <= 525600
        ):
            raise ValueError("Supply short and long positive minute scenarios per remaining job")
        out.update(jobs=_positive(entry["jobs"], _MAX), minutes=list(times))
    return out


def _pool(pool, known, lead, age):
    _fields(pool, "pool workers detached basis studies")
    name = _name(pool["pool"])
    workers = _positive(pool["workers"], 1024)
    detached = pool["detached"]
    if type(detached) is not bool or type(pool["studies"]) is not list:
        raise ValueError("Invalid pool")
    studies = [_study(e, known) for e in pool["studies"]]
    if sum(t["jobs"] for t in studies if t["stage"] == "running") > workers:
        raise ValueError("Running work exceeds available workers")
    active = [t for t in studies if t["stage"] in ("running", "queued")]
    if sum(t["jobs"] for t in active) > _MAX:
        raise ValueError("Too many jobs in one pool")
    if any(t["stage"] == "running" for t in active[sum(t["stage"] == "running" for t in active) :]):
        raise ValueError("List running jobs before queued jobs")
    admitted = sum(t["jobs"] for t in active)
    forecasts = [_project(active, workers, i) for i in range(2)] if detached else [(0, 0)] * 2
    first = [max(0, t[0] - age) for t in forecasts]
    last = [max(0, t[1] - age) for t in forecasts]
    return dict(
        pool=name,
        workers=workers,
        basis=_name(pool["basis"]),
        detached=detached,
        studies=studies,
        accepted_jobs=admitted,
        detached_jobs=admitted if detached else 0,
        first_free_minutes=first,
        empty_minutes=last,
        lead_shortfall_minutes=max(0, lead - first[0]),
        needs_review=[t["id"] for t in studies if t["stage"] in ("failed", "review")],
        research=[t["id"] for t in studies if t["stage"] == "investigate"],
        prepared=[t["id"] for t in studies if t["stage"] == "prepared"],
    )


def assess(spec, *, now=None, replay=False):
    """Evaluate a recent observation. A missing, future or expired quota never authorizes more work."""
    _fields(
        spec, "observed remaining_percent reserve_percent fresh_minutes lead_minutes review_minutes pools"
    )
    observed = _time(spec["observed"])
    if type(replay) is not bool:
        raise ValueError("Invalid replay flag")
    at = observed if replay else (datetime.now(UTC) if now is None else now)
    if not isinstance(at, datetime) or at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("Use a timezone-aware clock")
    seconds = int((at.astimezone(UTC).replace(microsecond=0) - observed).total_seconds())
    age = max(0, (seconds + 59) // 60)
    remaining = spec["remaining_percent"]
    if remaining is not None and _integer(remaining) > 100:
        raise ValueError("Invalid balance")
    reserve = _integer(spec["reserve_percent"])
    if reserve > 100:
        raise ValueError("Invalid reserve")
    fresh = _positive(spec["fresh_minutes"], 1440)
    lead = _positive(spec["lead_minutes"], 525600)
    interval = _positive(spec["review_minutes"], 43200)
    if type(spec["pools"]) is not list or not 1 <= len(spec["pools"]) <= 128:
        raise ValueError("Supply resource pools")
    names = set()
    pools = [_pool(p, names, lead, age) for p in spec["pools"]]
    if len({p["pool"] for p in pools}) != len(pools):
        raise ValueError("Repeated resource pool")
    needs = [i for p in pools for i in p["needs_review"]]
    first = min(p["first_free_minutes"][0] for p in pools)
    if remaining is not None and remaining <= reserve:
        action = "stop"
    elif remaining is None or seconds < 0 or seconds > fresh * 60:
        action = "refresh"
    elif needs:
        action = "review"
    elif any(p["accepted_jobs"] and not p["detached"] for p in pools):
        action = "verify"
    elif first < lead:
        action = "prepare"
    else:
        action = "investigate"
    # Status is portable. It never grants authority to submit or to spend.
    paused = action in ("stop", "refresh")
    next_check = (
        None
        if paused
        else (0 if action in ("review", "verify") else min(interval, first) if first else interval)
    )
    outcome = dict(
        schema=1,
        snapshot=digest(spec),
        observed=spec["observed"],
        age_minutes=age,
        replay=replay,
        action=action,
        stop_research=paused or replay,
        remaining_percent=remaining,
        reserve_percent=reserve,
        lead_minutes=lead,
        review_after_minutes=None if replay else next_check,
        detached_jobs=sum(p["detached_jobs"] for p in pools),
        pools=pools,
    )
    return dict(outcome, pin=digest(outcome))


_ACTION = {
    "stop": (
        "额度到达保留线，结束 AI 工作，保留已提交训练。",
        "Stop AI work at the reserve. Leave accepted jobs running.",
    ),
    "refresh": (
        "暂停 AI 工作，先更新额度与队列快照。",
        "Pause AI work until a fresh budget and queue snapshot is available.",
    ),
    "review": (
        "复核失败和已完成的比较，把缺口转成下一批文献问题。",
        "Review failures and completed comparisons. Turn unresolved causes into reading questions.",
    ),
    "verify": ("交接前核对训练能否独立运行。", "Confirm that accepted training can proceed independently."),
    "prepare": (
        "优先为即将空出的资源准备有证据的对照实验。",
        "Prioritize reviewed controls for resources that will be available soon.",
    ),
    "investigate": (
        "训练已经排好，先研究下一批可证伪的问题。",
        "Use the training lead time to investigate the next falsifiable questions.",
    ),
}
_ZH = dict(
    running="正在运行",
    queued="已接收",
    prepared="已准备未提交",
    investigate="待调研",
    failed="失败待查",
    review="结果待审",
)


def export(report, folder: Path, lang="en"):
    if report.get("pin") != digest({k: v for k, v in report.items() if k != "pin"}):
        raise ValueError("Report changed")
    zh = lang == "zh"
    labels = (
        [
            "资源",
            "项目",
            "阶段",
            "可独立作业数",
            "首次空闲（分）",
            "全部结束（分）",
            "问题",
            "下一步",
            "估时依据",
            "对照",
            "否定条件",
            "证据",
            "协议",
        ]
        if zh
        else [
            "Pool",
            "Study",
            "Stage",
            "Detached jobs",
            "First free (min)",
            "Empty (min)",
            "Question",
            "Next",
            "Timing basis",
            "Control",
            "Falsifier",
            "Evidence",
            "Protocol",
        ]
    )
    stats = (
        ["快照 UTC", "剩余额度", "保留线", "已独立提交"]
        if zh
        else ["Observed UTC", "Remaining", "Reserve", "Detached jobs"]
    )
    pct = report["remaining_percent"]
    values = [
        report["observed"],
        "?" if pct is None else f"{pct}%",
        f"{report['reserve_percent']}%",
        report["detached_jobs"],
    ]
    headline = "先调研，再排训练" if zh else "Research ahead of training"
    note = _ACTION[report["action"]][0 if zh else 1]
    if report["replay"]:
        note = (
            "历史回放，禁止据此继续消耗额度。"
            if zh
            else "Replay only. Do not spend against this snapshot. "
        ) + note
    elif report["review_after_minutes"] is not None:
        wait = report["review_after_minutes"]
        note += f" 建议在 {wait} 分钟后复查训练。" if zh else f" Review training in {wait} minutes."
    body = []
    for p in report["pools"]:
        first, empty = [" / ".join(map(str, p[k])) for k in ("first_free_minutes", "empty_minutes")]
        for e in p["studies"] or [{}]:
            status = e.get("stage", "")
            body.append(
                [
                    cell(p["pool"]),
                    cell(e.get("id", "–")),
                    cell(_ZH.get(status, "–") if zh else status),
                    num(e.get("jobs", 0) if p["detached"] else 0),
                    cell(first),
                    cell(empty),
                    cell(e.get("question", "–")),
                    cell(e.get("next", "–")),
                    cell(p["basis"]),
                    *[cell(e.get(k, "–")) for k in ("control", "falsifier", "evidence", "protocol")],
                ]
            )
    foot = (
        "同组时间按池计算，重复行请勿相加。两列数字给出快慢两种假设。请在下一次消耗额度前重新检查。这个页面不会启动、取消或重置任务。"
        if zh
        else "Pool times repeat across rows. Do not add them. Each pair shows two scenarios. Check budget again before spending. This page never starts, cancels or resets work."
    )
    page = table_page(headline, note, list(zip(stats, values)), labels, body, lang=lang, footer=foot)
    folder.mkdir(exist_ok=True, parents=True)
    save_json(folder / "queue.json", report)
    (folder / "queue.html").write_text(page, encoding="utf8")
