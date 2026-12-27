"""Human and machine reports for a frozen choice audit."""

from pathlib import Path
from .fetch import save_json
from .views import cell, table_page


def _value(x, signed=False):
    if x is None:
        return cell("—", "num", "")
    style = " good" if signed and x > 0 else " bad" if signed and x < 0 else ""
    return cell(format(x, "+.7g" if signed else ".7g"), "num" + style, x)


def export(report, folder: Path, lang="en"):
    def tr(zh, en):
        return zh if lang == "zh" else en

    rows = []
    for panel in report["panels"]:
        for key, scope in (("available", tr("本期", "Available")), ("common", tr("每期都有", "Common"))):
            data = panel[key]
            row = [cell(panel["period"]), cell(scope), _value(data["n"])]
            row += [
                _value(data.get(k))
                for k in ("correct", "wrong", "tied", "chosen", "best_fixed", "headroom", "regret")
            ]
            row += [_value(data.get(k), True) for k in ("gain", "leave_one_out_min", "gain_over_random")]
            rows.append(row)
    columns = tr(
        [
            "时期",
            "范围",
            "对象",
            "选对",
            "选错",
            "并列",
            "选择损失",
            "较好单法",
            "可省",
            "错选代价",
            "净收益",
            "删一最小收益",
            "对组内随机收益",
        ],
        [
            "Period",
            "Scope",
            "Units",
            "Correct",
            "Wrong",
            "Ties",
            "Chosen loss",
            "Best fixed",
            "Headroom",
            "Regret",
            "Gain",
            "Worst deletion",
            "Gain vs group shuffle",
        ],
    )
    stats = [
        (tr("登记对象", "Registered"), report["units"]),
        (tr("共同对象", "Common"), len(report["common_units"])),
        (tr("时期数", "Periods"), len(report["periods"])),
        (tr("指标", "Loss"), report["metric"]),
    ]
    title = tr("选对的次数相同，选错的代价呢？", "How much did a wrong choice cost?")
    note = tr(
        "净收益等于可省的损失减去错选代价。正数表示选择比统一用较好的单法损失更低。每期都有这一行只比较所有时期都有成对记录的对象。",
        "Gain equals headroom minus regret. A positive gain favors the choices over the better fixed method. Common requires paired measurements in every period.",
    )
    footer = tr(
        "删一时重新比较两个固定方法。组内随机保留各组当期的可评分选择数。只有一个对象时不报告删一值。所有对照只用于诊断，不能证明选择在观察损失之前已做出。",
        "Each deletion recomputes the better fixed method. Shuffles retain observed choice counts in each group. Deletion is undefined for a single unit. A fingerprint cannot establish chronology.",
    )
    page = table_page(
        title, note, stats, columns, rows, lang=lang, footer=footer, brand="PAPER2TRIAL / CHOICE"
    )
    folder.mkdir(parents=True, exist_ok=False)
    save_json(folder / "choice.json", report)
    (folder / "choice.html").write_text(page, encoding="utf8")
