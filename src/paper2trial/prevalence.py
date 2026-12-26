"""Paired loss sensitivity to binary event frequency on development data.

Keep measured class-conditional losses fixed. Interpolate only the
prevalence of the event, never predictions, labels or confusion counts.
"""

from __future__ import annotations

from collections import defaultdict
from fractions import Fraction
from pathlib import Path
from statistics import fmean

from .fetch import save_json
from .populations import _fields, _integer, _name
from .trials import digest
from .views import cell, num, table_page

MILLION = 10**6


def _loss(x):
    if type(x) not in (float, int) or not (x == 0 or 1.0e-100 <= x <= 1.0e100):
        raise ValueError("Supply finite nonnegative mean losses within numerical bounds")
    return Fraction(str(x))


def _part(d):
    _fields(d, "count reference candidate")
    n = _integer(d["count"])
    a, b = d["reference"], d["candidate"]
    if n == 0:
        if a is not None or b is not None:
            raise ValueError("An absent class requires null losses")
        return n, None
    return n, _loss(a) - _loss(b)


def _mix(off, on, q):
    if q == 0:
        return off
    if q == 1:
        return on
    if off is None or on is None:
        return None
    return (1 - q) * off + q * on


def _mean(values):
    # A missing stratum cannot quietly change which units are compared.
    return None if None in values else sum(values, Fraction()) / len(values)


def _value(x):
    return None if x is None else float(x)


def _range(off, on, low, high):
    left, right = _mix(off, on, low), _mix(off, on, high)
    crossover = None
    if left is None or right is None:
        verdict = "unsupported"
    elif min(left, right) > 0:
        verdict = "win"
    elif max(left, right) < 0:
        verdict = "loss"
    elif left == right == 0:
        verdict = "tie"
    elif left * right == 0:
        verdict = "touch"
    else:
        verdict = "reversal"
    if off is not None and on is not None and off != on:
        q = off / (off - on)
        if 0 <= q <= 1:
            crossover = dict(prevalence=float(q), exact=str(q), in_range=low <= q <= high)
    return dict(
        background_gain=_value(off),
        event_gain=_value(on),
        low_gain=_value(left),
        high_gain=_value(right),
        break_even=crossover,
        verdict=verdict,
    )


def assess(spec):
    """Compare fixed predictions under one explicit class-mix scenario."""
    _fields(spec, "study split loss event range_ppm cases")
    study, loss, event = (_name(spec[k]) for k in ("study", "loss", "event"))
    if spec["split"] not in ("TRAIN", "DEVELOPMENT"):
        raise ValueError("Use TRAIN or DEVELOPMENT only")
    bounds = spec["range_ppm"]
    if type(bounds) is not list or len(bounds) != 2:
        raise ValueError("Expected two ppm limits")
    low, high = (Fraction(_integer(x), MILLION) for x in bounds)
    if not 0 <= low <= high <= 1:
        raise ValueError("Invalid prevalence interval")
    data = spec["cases"]
    if type(data) is not list or not 1 <= len(data) <= 10000:
        raise ValueError("Supply 1 to 10000 comparisons")
    names = set()
    rows = []
    groups = defaultdict(list)
    for item in data:
        _fields(item, "case unit background event")
        key = _name(item["case"])
        unit = _name(item["unit"])
        if key in names:
            raise ValueError("Duplicate case")
        names.add(key)
        n0, off = _part(item["background"])
        n1, on = _part(item["event"])
        if n0 + n1 == 0:
            raise ValueError("Comparison has no support")
        q = Fraction(n1, n0 + n1)
        gain = _mix(off, on, q)
        groups[unit].append((off, on, float(gain)))
        rows.append(
            dict(
                case=key,
                unit=unit,
                background_n=n0,
                event_n=n1,
                observed_rate=float(q),
                observed_gain=float(gain),
                observed_win=gain > 0,
                win_with_event_loss=gain > 0 and on is not None and on < 0,
                **_range(off, on, low, high),
            )
        )
    units = []
    for key in sorted(groups):
        members = groups[key]
        a, b, w = zip(*members)
        units.append((_mean(a), _mean(b), fmean(w)))
    # Within each unit take equal case weights, then give each unit equal weight.
    a, b, w = zip(*units)
    balanced = dict(observed_gain=fmean(w), **_range(_mean(a), _mean(b), low, high))
    summary = dict(
        cases=len(rows),
        units=len(groups),
        wins=sum(r["observed_win"] for r in rows),
        wins_with_event_loss=sum(r["win_with_event_loss"] for r in rows),
        missing_event=sum(r["event_n"] == 0 for r in rows),
        missing_background=sum(r["background_n"] == 0 for r in rows),
    )
    for name in ("win", "loss", "tie", "touch", "reversal", "unsupported"):
        summary["range_" + name] = sum(r["verdict"] == name for r in rows)
    out = dict(
        schema="prevalence-1",
        study=study,
        split=spec["split"],
        event=event,
        loss=loss,
        range_ppm=list(bounds),
        input_digest=digest(spec),
        summary=summary,
        equal_unit=balanced,
        cases=rows,
    )
    return dict(**out, pin=digest(out))


def verify(report, spec, *, pin):
    fresh = assess(spec)
    if fresh["pin"] != pin or digest(report) != digest(fresh):
        raise ValueError("A result, input, or expected pin changed")
    return fresh


_CONTROL = """
<section class="controls" aria-label="MIX_LABEL">
 <label for="mix">MIX_LABEL</label>
 <input id="mix" type="range" min="LOW_PPM" max="HIGH_PPM" step="1" value="START_PPM">
 <strong id="rate"></strong><span>BALANCED_LABEL</span><strong id="balanced" aria-live="polite"></strong>
</section>
"""


_SCRIPT = """
(()=>{
const mix=document.getElementById("mix"),status=document.getElementById("rate"),
 balanced=document.getElementById("balanced"), all=Array.from(document.querySelectorAll("tbody tr"));
function display(node,a,b,q){
 const missing=(a==null&&q<1)||(b==null&&q>0);
 const d=missing?null:(q===0?a:q===1?b:(1-q)*a+q*b);
 node.textContent=d===null?"—":(d>0?"+":"")+Number(d.toPrecision(6)).toString();
 node.dataset.sort=missing?"":String(d);
 node.className="num"+(d>0?" good":d<0?" bad":"");
}
function update(){
 const q=Number(mix.value)/1000000;
 status.textContent=(q*100).toFixed(4)+"%";
 mix.setAttribute("aria-valuetext",status.textContent);
 display(balanced,BG_VALUE,EVENT_VALUE,q);
 for (const row of all) {
  const read=i=>row.cells[i].dataset.sort===""?null:Number(row.cells[i].dataset.sort);
  display(row.cells[8],read(4),read(5),q);
 }
 const h=document.querySelectorAll('th')[8];
 h.removeAttribute("aria-sort");
}
mix.addEventListener("input",update);update();
})();
"""


def _signed(v):
    if v is None:
        return num(None)
    return cell(f"{v:+.6g}" if v else "0", "num" + (" good" if v > 0 else " bad" if v < 0 else ""), v)


def export(report, folder: Path, lang="en", *, spec, pin):
    """An offline slider changes only the illustrative common frequency."""
    report = verify(report, spec, pin=pin)
    s = report["summary"]
    zh = lang == "zh"
    low, high = report["range_ppm"]
    names = (
        ["比较数", "单位数", "观测改善", "其中事件变差", "区间内翻转", "分母缺失"]
        if zh
        else ["Cases", "Units", "Observed wins", "Wins hurting events", "Reversals", "Unsupported range"]
    )
    stats = [
        s[k]
        for k in ("cases", "units", "wins", "wins_with_event_loss", "range_reversal", "range_unsupported")
    ]
    labels = (
        [
            "组合",
            "单位",
            "事件 / 全部",
            "实测改善",
            "背景改善",
            "事件改善",
            "打平占比",
            "区间判断",
            "指定占比改善",
        ]
        if zh
        else [
            "Case",
            "Unit",
            "Events / all",
            "Observed gain",
            "Background gain",
            "Event gain",
            "Tie rate",
            "Range verdict",
            "Scenario gain",
        ]
    )
    words = dict(
        win="全程胜",
        loss="全程负",
        tie="全程平",
        touch="端点平",
        reversal="区间内翻转",
        unsupported="分母缺失",
    )
    body = []
    for r in report["cases"]:
        tie = r["break_even"]
        t = r["verdict"]
        body.append(
            [
                cell(r["case"]),
                cell(r["unit"]),
                cell(f"{r['event_n']} / {r['event_n']+r['background_n']}", "num", r["observed_rate"]),
                _signed(r["observed_gain"]),
                _signed(r["background_gain"]),
                _signed(r["event_gain"]),
                cell(f"{tie['prevalence']:.5%}" if tie else "—", "num", tie["prevalence"] if tie else ""),
                cell(words[t] if zh else t),
                _signed(r["low_gain"]),
            ]
        )
    note = (
        "对照损失减候选损失，正数为改善。固定两类误差，只改变事件占比。分组等权值包含所有行，筛选不改变它。"
        if zh
        else "Gain is reference loss minus candidate loss. Conditional losses stay fixed. Each unit has equal weight across all rows, including filtered rows."
    )
    foot = (
        "滑块仅作数值演示，精确零点及判据见 JSON。缺少必要样本时保留空值。此处没有显著性或部署保证。"
        if zh
        else "Slider values are approximate. See JSON for exact crossing fractions and decisions. Missing strata stay missing. No inference or deployment guarantee."
    )
    page = table_page(
        report["study"],
        " · ".join([report["split"], report["loss"], report["event"], note]),
        list(zip(names, stats)),
        labels,
        body,
        lang=lang,
        footer=foot + " " + pin,
    )
    control = (
        _CONTROL.replace("LOW_PPM", str(low))
        .replace("HIGH_PPM", str(high))
        .replace("START_PPM", str(low))
        .replace("MIX_LABEL", "假设事件占比" if zh else "Scenario event rate")
        .replace("BALANCED_LABEL", "单位等权改善" if zh else "Equal-unit gain")
    )

    def literal(v):
        return "null" if v is None else repr(v)

    code = _SCRIPT.replace("BG_VALUE", literal(report["equal_unit"]["background_gain"])).replace(
        "EVENT_VALUE", literal(report["equal_unit"]["event_gain"])
    )
    marker = '<div class="frame"'
    page = page.replace(marker, control + marker, 1).replace(
        "</body>", f"<script>{code}</script></body>", 1
    )
    folder.mkdir(exist_ok=True, parents=True)
    if any(folder.iterdir()):
        raise ValueError("Use an empty folder to preserve old evidence")
    save_json(folder / "prevalence.json", report)
    (folder / "prevalence.html").write_text(page, encoding="utf8")
