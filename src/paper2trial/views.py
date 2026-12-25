"""Dependency-free, offline reports with searchable accessible tables."""

from __future__ import annotations

from html import escape
from pathlib import Path

from .fetch import save_json
from .sources import web_url

STYLE = """
:root{color-scheme:light;--ink:#162d38;--muted:#526470;--line:#dae2e4;--paper:#fbfaf6;--teal:#00675a;--warm:#a43b18}
*{box-sizing:border-box}
body{margin:0;font:15px/1.55 Inter,Segoe UI,system-ui,sans-serif;background:var(--paper);color:var(--ink)}
main{max-width:1500px;margin:0 auto;padding:36px clamp(14px,4vw,60px) 60px}
h1{font-size:clamp(25px,4vw,40px);line-height:1.14;letter-spacing:-.035em;margin:14px 0}
header{border-top:4px solid var(--teal);padding:20px 0 14px}
label,.tag,.meta,small{color:var(--muted);font-size:13px}
.tag{font-weight:700;color:var(--teal);letter-spacing:.11em}
p{max-width:86ch}
.numbers{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));border-bottom:1px solid var(--line);gap:14px;padding:6px 0 22px}
.numbers strong{display:block;font-size:25px;letter-spacing:-.03em;font-variant-numeric:tabular-nums}
.controls{display:flex;align-items:center;gap:16px;flex-wrap:wrap;padding:20px 0 12px}
input{font:inherit;background:white;color:var(--ink);border:1px solid #879da3;border-radius:6px;width:min(430px,100%);padding:9px 12px}
.frame{border:1px solid var(--line);border-radius:8px;overflow:auto;max-height:72vh;background:#fff}
table{border-collapse:separate;border-spacing:0;min-width:100%;font-size:14px}
td,th{padding:11px 14px;text-align:left;vertical-align:top;border-bottom:1px solid #e5ebed}
th{position:sticky;top:0;color:#fff;background:#1d404a;font-size:13px;white-space:nowrap}
td{overflow-wrap:anywhere;min-width:68px}tr:last-child td{border-bottom:0}tbody tr:hover{background:#edf7f4}
th button{font:inherit;color:inherit;background:none;border:0;padding:0;cursor:pointer;font-weight:600}
a{color:#075d8f;text-decoration-thickness:1px;text-underline-offset:3px}
td.num{font-variant-numeric:tabular-nums;text-align:right;white-space:nowrap}
.good{color:var(--teal)}.bad{color:var(--warm)}.wide{min-width:300px}.mid{min-width:180px}
small{display:block}summary{cursor:pointer}details{max-width:76ch}code{font-family:ui-monospace,monospace}
:focus-visible{outline:3px solid #db891c;outline-offset:3px}footer{padding-top:20px;color:var(--muted);font-size:13px}
@media print{body{font-size:11px}.frame{max-height:none;overflow:visible}.controls{display:none}main{padding:0}th{position:static;color:black}}
"""
SCRIPT = """
const body=document.querySelector('tbody'), filter=document.querySelector('input');
const rows=Array.from(body.rows), count=document.querySelector('output');
function show(){
 const terms=filter.value.toLowerCase().trim().split(/\\s+/);
 let n=0;
 for (const row of rows){
  const s=row.textContent.toLowerCase();row.hidden=!terms.every(t=>s.includes(t));
  if(!row.hidden)n++;
 }
 count.textContent=n+' / '+rows.length;
}
filter.addEventListener('input',show);show();
for (const [i,button] of Array.from(document.querySelectorAll('th button')).entries()){
 button.addEventListener('click',()=>{
  const dir=button.parentElement.getAttribute('aria-sort')==='ascending'?-1:1;
  for(const h of document.querySelectorAll('th'))h.removeAttribute('aria-sort');
  button.parentElement.setAttribute('aria-sort',dir===1?'ascending':'descending');
  const val=r=>r.cells[i].dataset.sort??r.cells[i].textContent;
  rows.sort((a,b)=>{
   const x=val(a),y=val(b);
   if(x===''||y==='')return Number(x==='')-Number(y==='');
   if(Number.isFinite(Number(x))&&Number.isFinite(Number(y)))return dir*(Number(x)-Number(y));
   return dir*x.localeCompare(y,undefined,{numeric:true});
  });
  body.append(...rows);
 });
}
"""


def h(text):
    return escape(str(text), quote=True)


def link(url, name):
    return (
        f'<a rel="noopener noreferrer" target="_blank" href="{h(url)}">{h(name)}</a>'
        if web_url(url)
        else h(name)
    )


def cell(text, style="", sort=None, *, safe=False):
    attr = "" if sort is None else f' data-sort="{h(sort)}"'
    body = text if safe else h(text)
    return f'<td class="{h(style)}"{attr}>{body}</td>'


def num(value, digits=None, signed=False):
    if value is None:
        return cell("—", "num", "")
    display = f"{value:,}" if digits is None else f"{value:,.{digits}f}"
    if signed and value > 0:
        display = "+" + display
    style = "num" + (" good" if signed and value > 0 else " bad" if signed and value < 0 else "")
    return cell(display, style, value)


def table_page(title, subtitle, stats, columns, rows, *, lang="en", footer="", brand="PAPER2TRIAL"):
    """Column cells must be built with cell() or num(). Escape all external text."""
    zh = lang == "zh"
    heading = "筛选" if zh else "Filter"
    hint = (
        "输入关键词，用空格组合条件。点击列名排序。"
        if zh
        else "Filter by any words. Select a heading to sort."
    )
    cards = "".join(f"<div><span class='meta'>{h(k)}</span><strong>{h(v)}</strong></div>" for k, v in stats)
    heads = "".join(f"<th scope='col'><button>{h(t)} ↕</button></th>" for t in columns)
    body = "".join("<tr>" + "".join(r) + "</tr>" for r in rows)
    return f"""<!doctype html><html lang="{h(lang)}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>{h(title)}</title><style>{STYLE}</style></head>
<body><main><header><div class="tag">{h(brand)}</div><h1>{h(title)}</h1><p>{h(subtitle)}</p></header>
<div class="numbers">{cards}</div>
<div class="controls"><label for="q">{heading}</label><input type="search" id="q" placeholder="{hint}"><output aria-live="polite"></output></div>
<div class="frame" tabindex="0"><table aria-label="{h(title)}"><thead><tr>{heads}</tr></thead><tbody>{body}</tbody></table></div>
<footer>{h(footer)}</footer></main><script>{SCRIPT}</script></body></html>"""


def export_search(result, target, *, lang="en"):
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    save_json(target / "papers.json", result)
    items = result["items"]
    zh = lang == "zh"
    rows = []
    for paper in items:
        repo_links = []
        for repo in paper["repositories"][:4]:
            text = link(repo["url"], repo["repo"])
            evidence = h(
                " · ".join(
                    (
                        repo["relation"],
                        repo["state"],
                        repo.get("spdx") or "?",
                        (repo.get("revision") or "")[:8],
                    )
                )
            )
            repo_links.append(f"{text}<small>{evidence}</small>")
        label = " / ".join([paper["venue"], str(paper["year"])])
        explanation = " · ".join(
            paper.get("anchors", []) + paper.get("signals", []) + list(paper.get("methods", {}))
        ) or paper.get("prompt", "")
        if paper.get("compatibility") in {"direct", "title_signal", "transfer"}:
            levels = {"direct": "直接任务", "title_signal": "标题含匹配词", "transfer": "跨任务机制"}
            category = paper["compatibility"]
            role = levels[category] if zh else category.replace("_", " ")
            explanation = role + " · " + explanation
        score = paper.get("score", paper.get("similarity"))
        info = (
            link(paper["link"], paper["title"])
            + "<small>"
            + h(paper["status"] + " · " + paper["work"][:10])
            + "</small>"
        )
        rows.append(
            [
                num(score, 3 if "similarity" in paper else 0),
                cell(label),
                cell(info, "wide", safe=True),
                cell(explanation, "mid"),
                cell("".join(repo_links) or "—", "mid", safe=True),
                cell(", ".join(paper.get("penalties", [])) or "—"),
            ]
        )
    recognized = sum(any(r["recognized"] for r in x["repositories"]) for x in items)
    labels = (
        ["候选池", "结果", "含代码", "许可有记录"]
        if zh
        else ["Examined", "Returned", "With links", "License signal"]
    )
    counts = [result["examined"], len(items), sum(bool(x["repositories"]) for x in items), recognized]
    cols = (
        ["分值", "来源", "论文", "匹配线索", "候选仓库", "风险词"]
        if zh
        else ["Score", "Venue", "Paper", "Match evidence", "Repository leads", "Risks"]
    )
    subtitle = (
        "分数只表示检索匹配度。需核实标题、作者关系、代码版本和实际许可。"
        if zh
        else "Scores measure retrieval fit. Inspect the paper, relationship, pinned revision and license before reuse."
    )
    html = table_page(
        result.get("task", "Semantic retrieval"),
        subtitle,
        list(zip(labels, counts)),
        cols,
        rows,
        lang=lang,
        footer="papers.json · GitHub metadata is a dated observation. No external code was run.",
    )
    (target / "papers.html").write_text(html, encoding="utf8")


def export_coverage(result, target, *, lang="en"):
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    save_json(target / "coverage.json", result)
    zh = lang == "zh"
    fields = [
        "public",
        "accepted",
        "indexed",
        "journal",
        "abstracts",
        "linked",
        "live",
        "licensed",
        "ambiguous",
        "secondary",
        "rejected",
        "withdrawn",
        "unverified",
    ]
    stats = (
        ["覆盖来源", "发表或收录", "有摘要", "代码线索"]
        if zh
        else ["Venues", "Visible works", "Abstracts", "Repository links"]
    )
    totals = result["totals"]
    numbers = [result["with_public"], totals["public"], totals["abstracts"], totals["linked"]]
    labels = (
        [
            "来源",
            "年份",
            "公开",
            "录用标签",
            "会议索引",
            "期刊",
            "摘要",
            "代码线索",
            "可访问",
            "许可有记录",
            "DOI冲突",
            "其他分轨",
            "拒稿",
            "撤稿",
            "未核实",
        ]
        if zh
        else ["Venue", "Year", *fields]
    )
    rows = [[cell(r["venue"]), cell(r["year"]), *[num(r[k]) for k in fields]] for r in result["cells"]]
    title = "论文覆盖与缺口" if zh else "Corpus coverage"
    subtitle = (
        "按来源、年份和规范化标题分组。零记录可能源于隔年举办、索引滞后或采集缺口。会议索引不等于主会录用。"
        if zh
        else result["note"]
    )
    html = table_page(title, subtitle, zip(stats, [f"{i:,}" for i in numbers]), labels, rows, lang=lang)
    (target / "coverage.html").write_text(html, encoding="utf8")


def export_review(report, target, *, lang="en"):
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    save_json(target / "review.json", report)
    zh = lang == "zh"
    labels = (
        ["候选", "配对", "胜", "胜过空模型", "中位改善 %", "最差改善 %", "处理", "原因"]
        if zh
        else [
            "Method",
            "Cases",
            "Wins",
            "Null wins",
            "Median gain %",
            "Worst gain %",
            "Decision",
            "Reasons",
        ]
    )
    has_checks = any(m.get("safeguards") for m in report["methods"])
    if has_checks:
        labels.insert(-2, "联合达标组数" if zh else "Joint checks")
    tr = {"replicate": "独立复核", "incomplete": "未齐", "hold": "暂缓"}
    rows = []
    for m in report["methods"]:
        status = tr[m["decision"]] if zh else m["decision"]
        rows.append(
            [
                cell(m["method"]),
                cell(f"{m['completed']} / {m['expected']}"),
                num(m["wins"]),
                num(m["null_wins"]),
                num(m["median_gain"], 2, True),
                num(m["worst_gain"], 2, True),
                cell(status, "good" if m["decision"] == "replicate" else "bad"),
                cell(" · ".join(m["reasons"]), "mid"),
            ]
        )
        if has_checks:
            texts = []
            for check in m.get("safeguards", []):
                rule = check["rule"]
                status_text = f"{rule['name']} {len(check['passed'])}/{check['expected']}"
                status_text += f" (需 {rule['min_cases']} 组) " if zh else f" (need {rule['min_cases']}) "
                if check["incomplete"]:
                    status_text += ("缺 " if zh else "missing ") + str(len(check["incomplete"]))
                texts.append(status_text.strip())
            rows[-1].insert(-2, cell(" · ".join(texts)))
    labels2 = ["参照", "指标", "已收", "失败"] if zh else ["Control", "Metric", "Received", "Failures"]
    values = [
        report["control"],
        report["primary"],
        f"{report['received']} / {report['expected']}",
        len(report["failures"]),
    ]
    html = table_page(
        report["question"],
        report["hypothesis"],
        zip(labels2, values),
        labels,
        rows,
        lang=lang,
        footer=report["warning"] + " · " + report["plan"],
    )
    (target / "review.html").write_text(html, encoding="utf8")


def export_topics(data, target, *, lang="en", title=None):
    """Display local assignments by share of each year's selected documents."""
    zh = lang == "zh"

    def tr(cn, en):
        return cn if zh else en

    topics = data["topics"]
    years = sorted({y for t in topics for y in t["years"]})
    peak = max((v["share"] for t in topics if not t["noise"] for v in t["years"].values()), default=0)
    columns = ["ID", tr("关键词和样例", "Terms and examples"), tr("篇数", "Papers"), *years]
    rows = []
    for t in topics:
        terms = t["terms"]
        if not terms:
            terms = [tr("未归类", "Unassigned")]
        examples = "".join("<li>" + link(p["link"], p["title"]) + "</li>" for p in t["examples"])
        label = f"<strong>{h(' · '.join(terms[:3]))}</strong><small>{h(' · '.join(terms[3:]))}</small>"
        if examples:
            label += f"<details><summary>{tr('查看样例', 'View examples')}</summary><ul>{examples}</ul></details>"
        row = [num(t["id"]), cell(label, "wide", " ".join(terms), safe=True), num(t["documents"])]
        for y in years:
            v = t["years"].get(y)
            if not v:
                row.append(num(None))
                continue
            share = v["share"]
            bar = ""
            if not t["noise"] and peak > 0:
                width = round(100 * share / peak, 2)
                bar = f'<span aria-hidden="true" style="display:block;height:4px;background:#007865;width:{width}%"></span>'
            note = f"<small>{v['count']:,} / {v['denominator']:,}</small>"
            row.append(cell(f"{share:.2%}" + note + bar, "num", share, safe=True))
        rows.append(row)
    label = title or tr("论文主题与年度占比", "Topics and yearly shares")
    subtitle = tr(
        "分母为当年入选样本，含未归类论文。条长按全表已归类主题的最高占比缩放。展开查看样例。",
        "Each year includes unassigned papers. Bars share a scale set by the largest assigned share. Expand any topic to see examples.",
    )
    stats = [
        (tr("入选文献", "Selected"), f"{data['used']:,}"),
        (tr("有摘要", "With abstracts"), f"{data['with_abstract']:,}"),
        (tr("已归类主题", "Topics"), sum(not t["noise"] for t in topics)),
        (tr("未归类文献", "Unassigned"), f"{data['noise_count']:,}"),
    ]
    note = tr(
        "收录范围、摘要可得性和聚类参数都会改变占比。这些数据无法估算投稿录用率。",
        "Venue mix, abstract availability and clustering parameters affect every share. These data cannot estimate acceptance rates.",
    )
    footer = f"{data['engine']} · {note}"
    target.mkdir(parents=True, exist_ok=True)
    page = table_page(label, subtitle, stats, columns, rows, lang=lang, footer=footer)
    (target / "topics.html").write_text(page, encoding="utf8")
