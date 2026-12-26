"""Strict improvement intervals and group influence for two additive errors."""

from __future__ import annotations

from collections import defaultdict
from fractions import Fraction
from pathlib import Path
import re

from .allocation import _number
from .fetch import save_json
from .populations import _fields, _integer, _name
from .trials import digest
from .views import cell, num, table_page


def _pairs(spec):
    _fields(spec, "schema question candidate reference base extra ratio seed budget cases observations")
    if type(spec["schema"]) is not int or spec["schema"] != 1:
        raise ValueError("Unsupported cost-window schema")
    for key in ("question", "budget"):
        _name(spec[key])
    candidate, reference = _name(spec["candidate"]), _name(spec["reference"])
    if candidate == reference or _name(spec["base"]) == _name(spec["extra"]):
        raise ValueError("Give methods and components distinct names")
    _integer(spec["seed"])
    if any(type(spec[k]) is not list or not spec[k] for k in ("cases", "observations")):
        raise ValueError("Declare all cases and both observations per case")
    cases = {}
    for r in spec["cases"]:
        _fields(r, "id group support")
        key = _name(r["id"])
        if key in cases or type(r["support"]) is not str or not re.fullmatch("[0-9a-f]{64}", r["support"]):
            raise ValueError("Duplicate case or invalid support digest")
        cases[key] = (_name(r["group"]), r["support"])
    values = {}
    for r in spec["observations"]:
        _fields(r, "case method support base extra budget seed split test_read")
        key, method = _name(r["case"]), _name(r["method"])
        if r["split"] != "valid" or r["test_read"] is not False:
            raise ValueError("Validation only, with no test access")
        if key not in cases or r["support"] != cases[key][1]:
            raise ValueError("Unknown case or changed support")
        if r["budget"] != spec["budget"] or _integer(r["seed"]) != spec["seed"]:
            raise ValueError("Unequal budget or seed")
        if method not in (candidate, reference) or (key, method) in values:
            raise ValueError("Unknown or repeated method")
        value = (_number(r["base"]), _number(r["extra"]))
        if min(value) < 0:
            raise ValueError("Error components must be nonnegative")
        values[key, method] = value
    if len(values) != 2 * len(cases):
        raise ValueError("Missing paired observation. Keep failures in the trial ledger")
    groups = defaultdict(list)
    for key, (group, _) in cases.items():
        groups[group].append(tuple(a - b for a, b in zip(values[key, reference], values[key, candidate])))
    if len(groups) < 2:
        raise ValueError("At least two groups are needed for a deletion audit")
    return {k: tuple(sum(c) / len(rows) for c in zip(*rows)) for k, rows in sorted(groups.items())}


def _window(lines):
    """Intersect strict inequalities a + ratio*b > 0 on the closed half-line."""
    lo, closed, hi = Fraction(0), True, None
    for a, b in lines:
        if b == 0:
            if a <= 0:
                return None
        elif b > 0 and -a / b >= lo:
            lo, closed = -a / b, False
        elif b < 0:
            hi = -a / b if hi is None else min(hi, -a / b)
    if hi is not None and hi <= lo:
        return None
    return dict(
        lower=str(lo), include_lower=closed, upper=None if hi is None else str(hi), include_upper=False
    )


def analyze(spec):
    """Hold predictions fixed and average cases within groups, then groups equally."""
    pairs = _pairs(spec)
    r = _number(spec["ratio"])
    if r < 0:
        raise ValueError("Relative cost must be nonnegative")
    n = len(pairs)
    x, y = map(sum, zip(*pairs.values()))
    mean = (x / n, y / n)
    drops = {k: ((x - a) / (n - 1), (y - b) / (n - 1)) for k, (a, b) in pairs.items()}

    def gain(line):
        return line[0] + r * line[1]

    rows = [
        dict(
            group=k,
            base_gain=float(v[0]),
            extra_gain=float(v[1]),
            gain=float(gain(v)),
            omitted_gain=float(gain(drops[k])),
            omitted_window=_window([drops[k]]),
        )
        for k, v in pairs.items()
    ]
    full = _window([mean])
    robust = _window([mean, *drops.values()])
    stats = dict(
        groups=n,
        cases=len(spec["cases"]),
        ratio=str(r),
        gain=float(gain(mean)),
        wins=sum(gain(v) > 0 for v in pairs.values()),
        ties=sum(gain(v) == 0 for v in pairs.values()),
        losses=sum(gain(v) < 0 for v in pairs.values()),
        minimum=float(min(map(gain, drops.values()))),
        maximum=float(max(map(gain, drops.values()))),
        strict_at_ratio=gain(mean) > 0 and all(gain(v) > 0 for v in drops.values()),
    )
    meta = {k: spec[k] for k in ("question", "base", "extra", "candidate", "reference", "seed", "budget")}
    result = dict(
        schema=1, input_pin=digest(spec), **meta, summary=stats, full=full, robust=robust, rows=rows
    )
    return {**result, "pin": digest(result)}


def _label(window):
    if window is None:
        return "∅"
    return (
        ("[" if window["include_lower"] else "(") + window["lower"] + ", " + (window["upper"] or "∞") + ")"
    )


def export(result, folder: Path, lang="en"):
    if digest({k: v for k, v in result.items() if k != "pin"}) != result["pin"]:
        raise ValueError("Changed report")
    zh = lang == "zh"
    s = result["summary"]
    headers = (
        [
            "组",
            "基础收益",
            "加权项收益（乘倍数前）",
            "组内收益",
            "去掉此组的平均收益",
            "去掉此组后胜出的范围",
        ]
        if zh
        else [
            "Group",
            "Base gain",
            "Extra gain before weighting",
            "Group gain",
            "Mean without group",
            "Winning range without group",
        ]
    )
    cards = (
        ["倍数", "改善 / 持平 / 退步", "平均收益", "全部组的均值胜出", "去任一组后仍胜出"]
        if zh
        else [
            "Ratio",
            "Wins / ties / losses",
            "Mean gain",
            "Full mean wins",
            "Robust to any one omission",
        ]
    )
    stats = list(
        zip(
            cards,
            [
                s["ratio"],
                f"{s['wins']} / {s['ties']} / {s['losses']}",
                f"{s['gain']:+.6g}",
                _label(result["full"]),
                _label(result["robust"]),
            ],
        )
    )
    rows = [
        [
            cell(d["group"]),
            *[num(d[k], 6, True) for k in ("base_gain", "extra_gain", "gain", "omitted_gain")],
            cell(_label(d["omitted_window"])),
        ]
        for d in result["rows"]
    ]
    text = (
        "收益为对照代价减去候选代价，正数表示改善。∅ 表示没有符合条件的倍数。固定预测，只描述本批验证数据。"
        if zh
        else "Positive gains favor the candidate. ∅ means no qualifying ratio. Fixed validation predictions only."
    )
    note = f"{result['reference']} − {result['candidate']} · {result['base']} + r × {result['extra']} · {text} {result['pin']}"
    page = table_page(
        "代价变化与逐组复核" if zh else "Relative costs and group influence",
        result["question"],
        stats,
        headers,
        rows,
        lang=lang,
        footer=note,
    )
    folder.mkdir(parents=True, exist_ok=True)
    if any(folder.iterdir()):
        raise ValueError("Use an empty output folder")
    save_json(folder / "cost-window.json", result)
    (folder / "cost-window.html").write_text(page, encoding="utf8")
