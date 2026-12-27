"""Render one observed serial queue. A report cannot grant permission to run it."""

from __future__ import annotations
from pathlib import Path
from .fetch import save_json
from .reserve import assess_reserve
from .trials import digest
from .views import cell, num, table_page


def summarize(spec, *, now=None, replay=False):
    result = assess_reserve(spec, now=now, replay=replay)
    rows = []
    for stage in spec["stages"]:
        reason = result["reasons"].get(stage["id"])
        rows.append(
            {
                **stage,
                "seconds": list(stage["seconds"]),
                "credit": "excluded" if reason else stage["state"],
                "reason": reason,
            }
        )
    report = dict(
        result,
        schema=1,
        workers=spec["workers"],
        fresh_seconds=spec["fresh_seconds"],
        anchor=spec["anchor"],
        input_sha256=digest(spec),
        stages=rows,
    )
    return dict(report, pin=digest(report))


def export(report, folder: Path, lang="en"):
    if report.get("pin") != digest({k: v for k, v in report.items() if k != "pin"}):
        raise ValueError("Reserve report changed")
    zh = lang == "zh"

    def tr(cn, en):
        return cn if zh else en

    def hours(seconds):
        return " / ".join(f"{s/3600:.2f}" for s in seconds)

    labels = tr(
        [
            "批次",
            "现场状态",
            "计入方式",
            "剩余组数",
            "剩余拟合",
            "占用位置",
            "本批小时（快 / 中 / 慢）",
            "排除原因",
            "协议",
            "前驱",
        ],
        [
            "Stage",
            "Observed",
            "Credit",
            "Groups left",
            "Fits left",
            "Busy slots",
            "Stage hours (fast / mid / slow)",
            "Why excluded",
            "Protocol",
            "Predecessor",
        ],
    )
    states = tr(
        dict(complete="已完成", running="运行", waiting="等待", failed="失败", excluded="排除"),
        dict(
            complete="Complete",
            running="Running",
            waiting="Waiting",
            failed="Failed",
            excluded="Excluded",
        ),
    )
    buckets = tr(
        dict(complete="无剩余", running="已接收", waiting="取决于前批", excluded="排除"),
        dict(complete="Finished", running="Accepted", waiting="Conditional", excluded="Excluded"),
    )
    stats = [
        (tr("当前已接收的拟合", "Accepted fits"), report["accepted_fits"]),
        (tr("有前提的后续拟合", "Conditional fits"), report["conditional_fits"]),
        (tr("未计入的拟合", "Excluded fits"), report["blocked_fits"]),
        (tr("快情形缺口 · 秒", "Fast shortfall · seconds"), report["shortfall_seconds"]),
    ]
    rows = []
    for r in report["stages"]:
        rows.append(
            [
                cell(r["id"]),
                cell(states[r["state"]]),
                cell(buckets[r["credit"]]),
                num(r["groups"]),
                num(r["fits"]),
                num(r["workers_busy"]),
                cell(hours(r["seconds"])),
                cell(r["reason"] or "–"),
                cell(r["protocol"]),
                cell(r["previous"] or "–"),
            ]
        )
    active, total = map(hours, (report["accepted_seconds"], report["reserve_seconds"]))
    goal = f"{report['goal_seconds']/3600:.2f}"
    mode = tr("历史回看", "Replay") if report["replay"] else tr("采集快照", "Observation")
    note = f"{mode} · {report['observed']} · " + tr(
        f"目标 {goal} 小时。当前批次剩 {active} 小时。计入前批成功才能接上的工作为 {total} 小时。均按快、中、慢情形排列。",
        f"Target {goal} h. Accepted work has {active} h left. Including dependent stages gives {total} h. All estimates use fast, central and slow scenarios.",
    )
    footer = tr(
        "表内各批用时来自观测瞬间。合计只扣一次经过的时间。缺证据的批次连同后续全部排除。估时无法保证不停机。请另行核对额度和权限。",
        "Stage times refer to observation time. Totals subtract elapsed time once. A broken link excludes its suffix. Estimates do not guarantee uptime. Check budget and permissions separately.",
    )
    if "storage" in report:
        storage = report["storage"]
        labels_by_status = tr(
            dict(clear="容量达标", limited="仅可续当前批", paused="暂停补新",
                 unknown="容量未知", future="时间在未来", stale="快照过期"),
            dict(clear="Both thresholds met", limited="Current stage only",
                 paused="Dispatch paused", unknown="Capacity unknown",
                 future="Future timestamp", stale="Expired observation"),
        )
        status = labels_by_status[storage["status"]]
        credited = hours(storage["credited_seconds"])
        stats[-1] = (tr("计入容量限制后快情形缺口 · 秒", "Storage-adjusted fast shortfall · seconds"),
                     storage["shortfall_seconds"])
        note = tr(
            f"{status}。按观测时容量可计入 {credited} 小时。",
            f"{status}. Storage-adjusted work at observation was {credited} h. ",
        ) + note
        footer = tr(
            "表内保留原清单。容量不足或无法核实时，已启动的工作仍可能继续，等待时间未知。",
            "Rows retain the original inventory. Existing jobs can still run during a pause. The wait is unknown. ",
        ) + footer
    page = table_page(
        tr("训练储备核验", "Training reserve"), note, stats, labels, rows, footer=footer, lang=lang
    )
    folder.mkdir(parents=True, exist_ok=True)
    save_json(folder / "reserve.json", report)
    (folder / "reserve.html").write_text(page, encoding="utf8")
