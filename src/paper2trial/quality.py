"""Audit sampling and exact plateaus without changing observations.

CSV inputs are explicit TRAIN manifests. Flexible hashable observation keys
are accepted by the Python API. In a draw the value zero means a row was
sampled with zero loss weight. Missing rows have no key.
"""

from __future__ import annotations

import csv
from itertools import chain
from math import fsum, isfinite
from pathlib import Path


def _finite(value):
    return type(value) in (int, float) and isfinite(value)


def _mass(draw):
    if not draw or not all(_finite(w) and w >= 0 for w in draw.values()):
        raise ValueError("A draw needs finite nonnegative weights")
    try:
        total = fsum(draw.values())
    except OverflowError as exc:
        raise ValueError("Weight total overflow") from exc
    if total <= 0:
        raise ValueError("Weights must include positive mass")
    return total


def audit_draw(before: dict, after: dict, excluded, *, split: str):
    """Separate intended exclusions, incidental turnover and reweighting.

    Excluded IDs denote newly ineligible observations under the second
    sampler. Materialize the actual draws first, including zero weights.
    """
    if split != "train":
        raise ValueError("Sampling diagnostics require TRAIN")
    left, right = _mass(before), _mass(after)
    excluded = set(excluded)
    shared = before.keys() & after.keys()
    if not excluded.isdisjoint(after):
        raise ValueError("Excluded ID still drawn")
    missing = before.keys() - shared
    intentional = missing & excluded
    overlap = fsum(min(before[k] / left, after[k] / right) for k in shared)

    def summary(p, total):
        return dict(
            drawn=len(p),
            nonzero=sum(w > 0 for w in p.values()),
            weight_sum=total,
            effective_count=1 / fsum((w / total) ** 2 for w in p.values()),
        )

    return dict(
        split=split,
        before=summary(before, left),
        after=summary(after, right),
        same_ids=len(shared) == len(before) == len(after),
        shared=len(shared),
        retained_fraction=len(shared) / len(before),
        jaccard=len(shared) / (len(before) + len(after) - len(shared)),
        removed=len(intentional),
        displaced=len(missing) - len(intentional),
        new=len(after) - len(shared),
        removed_mass=fsum(before[k] / left for k in intentional),
        displaced_mass=fsum(before[k] / left for k in missing - intentional),
        common_mass=min(1.0, overlap),
        total_variation=max(0.0, 1 - overlap),
    )


def plateaus(rows, *, step: int, duration: int, floor: float, split: str):
    """Yield half-open exact constant runs on one chronological series.

    Each (tick, value) describes a bin [tick, tick + step). An absent bin
    breaks a run. Durations and tick values must use the same integer unit.
    """
    if split != "train":
        raise ValueError("Plateau audit requires TRAIN")
    if (
        type(step) is not int
        or type(duration) is not int
        or step <= 0
        or duration < step
        or not _finite(floor)
    ):
        raise ValueError("Use a positive grid step and duration and a finite floor")
    last = start = value = None
    end = object()
    for pair in chain(rows, [end]):
        if pair is end and last is None:
            continue
        if pair is not end:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                raise ValueError("Expected (tick, value) pairs")
            t, v = pair
            if type(t) is not int or not _finite(v):
                raise ValueError("Require integer times and finite readings")
            if last is not None and (t < last + step or (t - last) % step):
                raise ValueError("Overlapping, unordered or off-grid bins")
        if last is not None and (pair is end or v != value or t != last + step):
            if value >= floor and last + step - start >= duration:
                yield dict(start=start, stop=last + step, value=value, bins=(last + step - start) // step)
            start = None
        if pair is not end:
            if start is None:
                start = t
            last, value = t, v


def _rows(path, columns):
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        try:
            reader = csv.DictReader(stream, strict=True)
            if (
                reader.fieldnames is None
                or set(reader.fieldnames) != set(columns)
                or len(reader.fieldnames) != len(columns)
            ):
                raise ValueError(f"Expected CSV columns {columns}")
            for row in reader:
                if (
                    None in row
                    or None in row.values()
                    or row["split"] != "train"
                    or not row["series"].strip()
                ):
                    raise ValueError("Expected complete TRAIN rows with nonempty series IDs")
                yield row
        except csv.Error as e:
            raise ValueError("Malformed CSV") from e


def sample_file(path):
    """One row per ID in the union of source draws or in a wider pool."""
    before, after = {}, {}
    excluded = set()
    seen = set()
    for r in _rows(path, ("split", "series", "tick", "before", "after", "eligible")):
        k = (r["series"], int(r["tick"]))
        if k in seen or r["eligible"] not in ("0", "1"):
            raise ValueError("Duplicate sample or invalid eligibility flag")
        seen.add(k)
        if r["eligible"] == "0":
            excluded.add(k)
        for key, d in (("before", before), ("after", after)):
            if r[key] != "":
                d[k] = float(r[key])
    return audit_draw(before, after, excluded, split="train")


def signal_file(path, step, duration, floor):
    from itertools import groupby

    seen = set()
    result = []
    stream = _rows(path, ("split", "series", "tick", "value"))
    for key, group in groupby(stream, lambda r: r["series"]):
        if key in seen:
            raise ValueError("Group each series together")
        seen.add(key)
        rows = ((int(row["tick"]), float(row["value"])) for row in group)
        runs = plateaus(rows, step=step, duration=duration, floor=floor, split="train")
        result.extend(dict(series=key, **r) for r in runs)
    if not seen:
        raise ValueError("No input rows")
    return dict(
        split="train",
        step=step,
        duration=duration,
        floor=floor,
        series=len(seen),
        flagged_bins=sum(x["bins"] for x in result),
        runs=result,
    )


def export(report, target: Path, lang="en"):
    from .fetch import save_json

    if target.exists() and any(target.iterdir()):
        raise ValueError("Use a fresh output directory")
    zh = lang == "zh"
    if "runs" in report:
        name = "plateaus"
        lines = [
            "# " + ("连续不变的读数" if zh else "Constant training signals"),
            "",
            f"{report['series']} "
            + ("个序列" if zh else "series")
            + " · "
            + f"{len(report['runs'])} "
            + ("段" if zh else "runs")
            + " · "
            + f"{report['flagged_bins']} "
            + ("个标记格" if zh else "flagged bins"),
            "",
            (
                "长时间不变的读数值得回查原始记录。恒定功率、量化和传感器上限也会导致重复。此报告不删除数据。"
                if zh
                else "Recheck the source. Steady loads, quantization and clipping can also explain repeated readings. No samples were removed."
            ),
        ]
    else:
        name = "sampling"
        rows = [
            ("原抽样", "Initial draw", report["before"]["drawn"]),
            ("新抽样", "New draw", report["after"]["drawn"]),
            ("共有时间点", "Shared observations", report["shared"]),
            ("按规则排除", "Excluded by design", report["removed"]),
            ("仍有资格却被替换", "Displaced while eligible", report["displaced"]),
            ("新增时间点", "New observations", report["new"]),
            ("原样本保留比例", "Retention", f"{report['retained_fraction']:.3%}"),
            ("归一化权重重合", "Normalized mass overlap", f"{report['common_mass']:.3%}"),
            ("原权重有效样本数", "Original effective count", f"{report['before']['effective_count']:.1f}"),
            ("新权重有效样本数", "New effective count", f"{report['after']['effective_count']:.1f}"),
        ]
        lines = [
            "# " + ("训练样本变动" if zh else "Training sample changes"),
            "",
            ("|项目|数值|" if zh else "|Measure|Value|"),
            "|---|---:|",
            *[f"|{a if zh else b}|{v}|" for a, b, v in rows],
            "",
            (
                "样本相同仍需核验输入值、顺序和批次。零权重行计入抽样数。有效样本数只反映权重集中程度。"
                if zh
                else "Check input values, ordering and batches separately. Zero-weight rows count as drawn. Effective counts quantify weight concentration only."
            ),
        ]
    save_json(target / (name + ".json"), report)
    (target / (name + ".md")).write_text("\n".join(lines) + "\n", encoding="utf8")
