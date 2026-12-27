"""Local, bilingual reports for a paired allocation contrast."""

from .fetch import save_json
from .quota_replay import _folder
from .trials import digest
from .views import cell, num, table_page


def export(result, folder, lang="en"):
    if digest({k: v for k, v in result.items() if k != "pin"}) != result["pin"]:
        raise ValueError("Report changed before export")
    zh = lang == "zh"
    s = result["summary"]

    def fmt(x):
        return f"{x:.6g}" if x is not None else "—"

    limit = s["tie_bound"]["value"]
    tie = fmt(limit) if limit is not None else ("不能打平" if zh else "Impossible")
    if s["identification"] == "unknown":
        interval = "缺少假设" if zh else "Unbounded"
    else:
        interval = f"{fmt(s['full_mean_low'])} … {fmt(s['full_mean_high'])}"
    labels = (
        ["可评分", "名额", "已知平均优势", "全体平均优势范围", "打平所需的最小上限"]
        if zh
        else ["Observed", "Slots", "Observed gain", "Full mean range", "Smallest bound for a tie"]
    )
    stats = list(
        zip(labels, [f"{s['observed']} / {s['units']}", s["slots"], fmt(s["observed_mean"]), interval, tie])
    )
    columns = (
        ["组", "单位", "方案一概率", "方案二概率", "概率差", "延长的收益", "对总优势的贡献"]
        if zh
        else ["Stratum", "Unit", "Plan 1", "Plan 2", "Difference", "Extension gain", "Contribution"]
    )
    rows = [
        [
            cell(r["stratum"]),
            cell(r["id"]),
            num(r["first_probability"], 6),
            num(r["second_probability"], 6),
            num(r["probability_delta"], 6, True),
            num(r["gain"], 6, True),
            num(r["contribution"], 6, True),
        ]
        for r in result["rows"]
    ]
    title = "缺失的结果能改变排序吗？" if zh else "Could missing outcomes change the ranking?"
    bound = fmt(result["bound"])
    note = (
        f"正数支持方案一。已知平均值只计可评分单位。全体范围保留全部名额，假设每个缺失单位的延长收益绝对值不超过 {bound}。"
        "横线表示未提供。范围表示可能的最好和最差情况。打平上限为零只说明已知贡献相抵。"
        if zh
        else f"Positive gains favor plan 1. The observed mean uses complete pairs. The full range keeps every slot and "
        f"bounds each missing absolute extension gain by {bound}. A dash means unavailable. This range measures "
        "sensitivity to missing pairs. A zero tie threshold means the known contributions cancel."
    )
    page = table_page(
        title,
        "  /  ".join(result["questions"][k] for k in ("first", "second")),
        stats,
        columns,
        rows,
        lang=lang,
        footer=f"{note} {result['metric']} · {result['pin']}",
    )
    _folder(folder)
    save_json(folder / "contrast.json", result)
    (folder / "contrast.html").write_text(page, encoding="utf8")
