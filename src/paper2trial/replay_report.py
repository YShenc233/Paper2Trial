"""Bilingual offline table of crossed training and validation losses."""

from pathlib import Path

from .fetch import save_json
from .views import cell, table_page


def export(report, folder: Path, lang="en"):
    def tr(zh, en):
        return zh if lang == "zh" else en

    def sign(v):
        return format(v, "+.7g") if v is not None else "—"

    s = report["summary"]
    stats = [
        (tr("损失", "Loss"), report["policy"]["metric"]),
        (tr("单位数", "Units"), s["n"]),
        (tr("评估差", "Reporting"), sign(s["reporting"])),
        (tr("训练差", "Training"), sign(s["training"])),
        (tr("总差", "Total"), sign(s["total"])),
        (tr("单位内反转", "Unit reversals"), s["unit_reversals"]),
        (tr("删一评估差范围", "Omit one unit"), sign(s["deletion_min"]) + " … " + sign(s["deletion_max"])),
    ]
    columns = tr(
        [
            "单位",
            "NN",
            "NS",
            "SN",
            "SS",
            "评估差",
            "训练差",
            "总差",
            "原样模型评估差",
            "模拟评估下训练差",
            "方向相反",
            "排名反转",
        ],
        [
            "Unit",
            "NN",
            "NS",
            "SN",
            "SS",
            "Reporting",
            "Training",
            "Total",
            "Reporting on native fit",
            "Training on replay view",
            "Opposed",
            "Rank reversal",
        ],
    )
    rows = []
    for u in report["rows"]:
        row = [cell(u["unit"])]
        row.extend(cell(format(u[k], ".7g"), "num", u[k]) for k in ("nn", "ns", "sn", "ss"))
        row.extend(
            cell(sign(u[k]), "num", u[k])
            for k in ("reporting", "training", "total", "native_reporting", "replay_training")
        )
        row.extend(cell(tr("是", "Yes") if u[k] else tr("否", "No")) for k in ("opposed", "reversed"))
        rows.append(row)
    page = table_page(
        tr("模拟输入让误差看起来变小了吗？", "Does replay understate the loss?"),
        tr(
            "N 为原样，S 为模拟。首字母是训练输入，次字母是评估输入。先对种子平均，再让每个单位占一票。评估差 SS−SN 为负，表示模拟数据让同一模型显得更准。训练差 SN−NN 为正，表示用模拟输入训练后在原样数据上表现更差。",
            "N is native and S is replay. The first letter denotes training, the second evaluation. Average seeds, then units. Negative SS−SN understates the loss for the same replay-trained model. Positive SN−NN means training on replay hurts on native validation.",
        ),
        stats,
        columns,
        rows,
        lang=lang,
        brand="PAPER2TRIAL / REPLAY AUDIT",
        footer=tr(
            "总差等于两项之和。方向相反表示两项互相抵消。排名反转要求切换验证输入后两种训练方式的优劣严格对调。指纹一致只说明记录相符。单个单位无删一结果。",
            "The two shifts sum to the total. Opposite signs imply cancellation. A reversal requires a strict change of winner across validation inputs. Trace checks verify recorded consistency. A single unit has no deletion range.",
        ),
    )
    folder.mkdir(parents=True, exist_ok=False)
    save_json(folder / "replay.json", report)
    (folder / "replay.html").write_text(page, encoding="utf8")
