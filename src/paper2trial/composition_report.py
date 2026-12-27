"""Local, offline reports for the fixed-marginal composition check."""

from pathlib import Path

from .fetch import save_json
from .views import cell, table_page


def _value(x, *, signed=False):
    # Show very small positive tie budgets without rounding them to zero.
    value = format(x, "+.7g" if signed else ".7g")
    color = " good" if signed and x > 0 else " bad" if signed and x < 0 else ""
    return cell(value, "num" + color, x)


def export(report, folder: Path, lang="en"):
    def tr(zh, en):
        return zh if lang == "zh" else en

    def verdict(item):
        if item["both_rankings"]:
            return tr("两种排名都可能", "Either order")
        if item["includes_tie"]:
            return tr("可持平", "Tie attainable")
        if item["lower"] > 0:
            return tr("候选方法占优", "Candidate ahead")
        return tr("对照方法占优", "Control ahead")

    def bound(item, title, gain=None):
        return [
            cell(title),
            _value(item["budget"]),
            _value(item["lower"], signed=True),
            _value(item["upper"], signed=True),
            cell(verdict(item)),
            cell("—") if gain is None else _value(gain, signed=True),
        ]

    common = report["standardized"]
    rows = [bound(x, tr("预算上限", "Budget cap")) for x in report["bounds"]]
    rows.append(bound(common, tr("组内统一比例", "Common rate per group"), common["gain"]))
    rows.append(bound(report["unrestricted"], tr("全部允许范围", "Full feasible range")))
    tie = report["tie_budget"]
    stats = [
        (tr("对象数", "Units"), report["units"]),
        (tr("原始优势", "Observed gain"), format(report["observed"], "+.7g")),
        (tr("统一比例后的优势", "Gain at common rates"), format(common["gain"], "+.7g")),
        (
            tr("持平所需最小份额", "Least mass to tie"),
            tr("不可达", "Unreachable") if tie is None else format(tie, ".7g"),
        ),
    ]
    columns = tr(
        ["情景", "份额上限", "最低优势", "最高优势", "可能结果", "指定分配的优势"],
        ["Scenario", "Mass cap", "Low gain", "High gain", "Possible order", "Specific gain"],
    )
    note = tr(
        "正值表示候选方法的平均绝对误差更小。每个对象等权。各组开机总份额固定，只改变组内由谁开机更多。",
        "Positive values favor the candidate in mean absolute error. Each unit has equal weight. "
        "Active mass can move within each group while its weighted total stays fixed.",
    )
    footer = tr(
        "份额 0.01 表示总权重的 1%。末列只给统一比例这一种分配，同行上下界覆盖相同预算内所有可行分配。"
        "假设两种状态的条件误差不变。结果只作敏感性分析。逐行持平方案见 JSON 文件。",
        "A mass of 0.01 is 1% of total weight. The last column shows one allocation. Its row bounds "
        "cover every allocation up to that cost. Conditional errors stay fixed. This is a sensitivity "
        "analysis. The JSON file contains the tie allocation when attainable.",
    )
    title = f"{report['candidate']} · {report['control']}"
    page = table_page(
        title, note, stats, columns, rows, lang=lang, footer=footer, brand="PAPER2TRIAL / COMPOSITION"
    )
    folder.mkdir(parents=True, exist_ok=True)
    save_json(folder / "composition.json", report)
    (folder / "composition.html").write_text(page, encoding="utf8")
