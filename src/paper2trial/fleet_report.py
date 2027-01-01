"""Render a private, offline fleet report in English or Chinese."""

from .fetch import save_json
from .trials import digest
from .views import cell, num, table_page


def export(report, folder, lang="en"):
    if report.get("pin") != digest({k: v for k, v in report.items() if k != "pin"}):
        raise ValueError("Fleet report changed")

    def tr(zh, en):
        return zh if lang == "zh" else en

    def hours(times):
        return " / ".join(f"{s / 3600:.2f}" for s in times)

    state = tr(
        dict(
            clear="可接续",
            partial="后续依赖中断",
            limited="仅续当前批",
            paused="容量不足",
            unknown="容量未知",
            unverified="未查容量",
            stale="采样过期",
            future="未来时间",
            heartbeat="心跳缺失或过期",
            blocked="依赖中断",
            complete="已完成",
            idle="无执行记录",
        ),
        dict(
            clear="Ready",
            partial="Suffix blocked",
            limited="Current only",
            paused="Low space",
            unknown="Unknown capacity",
            unverified="Storage unchecked",
            stale="Expired",
            future="Future timestamp",
            heartbeat="No fresh heartbeat",
            blocked="Chain blocked",
            complete="Complete",
            idle="Idle",
        ),
    )
    title = tr("多机训练余量", "Parallel training queues")
    subtitle = tr("历史回放", "Historical replay") if report["replay"] else tr("观测核对", "Snapshot check")
    first = hours(report["first_exhausted_seconds"])
    last = hours(report["last_credited_seconds"])
    cur = hours(report["first_current_seconds"])
    target = report["goal_seconds"] / 3600
    note = f"{subtitle} · {report['as_of']} · " + tr(
        f"目标 {target:.2f} 小时。仅算当前批次，最短还剩 {cur} 小时。计入可核实的后续工作，最短覆盖 {first} 小时，最长覆盖 {last} 小时。顺序为快、中、慢。",
        f"Goal {target:.2f} h. Earliest current stage ends in {cur} h. Credited coverage ranges from {first} h to {last} h across pools. Values are fast, central and slow.",
    )
    if report["all_listed_seconds"] is None:
        note += tr(
            " 部分工作无法核实，暂不能估计全部任务的结束时间。",
            " Some work is unverified. The finish time for the entire inventory is unknown.",
        )
    stats = [
        (tr("资源池", "Pools"), len(report["pools"])),
        (tr("设备数", "Devices"), report["resource_count"]),
        (tr("清单中的任务组", "Listed groups"), report["ticket_count"]),
        (tr("快情形缺口 · 秒", "Fast shortfall · seconds"), report["shortfall_seconds"]),
    ]
    labels = tr(
        [
            "资源池",
            "状态",
            "采样距今 · 秒",
            "忙碌槽位 / 总数",
            "当前批任务",
            "有条件接续",
            "被排除",
            "计入小时",
            "快情形缺口 · 秒",
        ],
        [
            "Pool",
            "State",
            "Age · s",
            "Busy / slots",
            "Current groups",
            "Conditional",
            "Excluded",
            "Credited hours",
            "Fast deficit · s",
        ],
    )
    rows = [
        [
            cell(r["id"]),
            cell(state[r["status"]]),
            num(r["age_seconds"]),
            cell(f"{r['workers_busy']} / {r['workers']}"),
            num(r["accepted_groups"]),
            num(r["conditional_groups"]),
            num(r["blocked_groups"]),
            cell(hours(r["credited_seconds"])),
            num(r["shortfall_seconds"]),
        ]
        for r in report["pools"]
    ]
    footer = tr(
        "任务组来自各机记录。心跳和磁盘检查只限制估时。共用磁盘的空间不能相加。队列有活也可能有空槽。零小时可能表示证据不足。详见同目录 JSON。",
        "Groups show chain inventory. Capacity and worker checks constrain time credit. Shared storage is never summed. A pool can have idle slots. Zero time may reflect missing evidence. See the accompanying JSON.",
    )
    page = table_page(title, note, stats, labels, rows, footer=footer, lang=lang)
    folder.mkdir(parents=True, exist_ok=True)
    save_json(folder / "fleet.json", report)
    (folder / "fleet.html").write_text(page, encoding="utf8")
