"""Audit equal membership, group concentration and the final batch of TRAIN schedules.

The logs describe model inputs in optimizer order, one population per call.
An equally weighted average of minibatch means is an explicit diagnostic.
No inference about the magnitude of the true parameter update is implied.
"""

from __future__ import annotations

from collections import Counter
import csv
from itertools import groupby
import math
from pathlib import Path
from statistics import fmean

from .fetch import save_json
from .trials import digest

POOL = ("split", "sample", "group", "value", "activity")
TRACE = ("arm", "epoch", "sample")


def _label(v):
    if not isinstance(v, str) or not v or not v.isprintable() or v.strip() != v or len(v) > 256:
        raise ValueError("Expected a printable nonempty identifier")
    return v


def _number(v):
    if type(v) not in (float, int, str):
        raise ValueError("Expected a number")
    try:
        x = float(v)
    except (OverflowError, ValueError) as e:
        raise ValueError("Invalid number") from e
    if not math.isfinite(x) or abs(x) > 1e100:
        raise ValueError("Expected finite values of magnitude <=1e100")
    return x


def _positive(v):
    if type(v) is int and v > 0:
        return v
    if isinstance(v, str) and v.isascii() and v.isdecimal() and not v.startswith("0"):
        return int(v)
    raise ValueError("Expected a positive integer")


def _pool(rows):
    result = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != set(POOL) or row["split"] != "train":
            raise ValueError("Expected TRAIN rows with " + ", ".join(POOL))
        name = _label(row["sample"])
        if name in result:
            raise ValueError("Duplicate TRAIN ID")
        rate = _number(row["activity"])
        if not 0 <= rate <= 1:
            raise ValueError("Activity must be a fraction")
        result[name] = (_label(row["group"]), _number(row["value"]), rate)
    if not result:
        raise ValueError("Empty TRAIN pool")
    return result


def _traces(rows):
    for row in rows:
        if not isinstance(row, dict) or set(row) != set(TRACE):
            raise ValueError("Expected order columns " + ", ".join(TRACE))
        yield (_label(row["arm"]), _positive(row["epoch"])), _label(row["sample"])


def _epoch(part, pool, size, last, global_counts):
    n = len(pool)
    seen = set()
    order = []
    for _, name in part:
        if name not in pool or name in seen:
            raise ValueError("Unknown or repeated sample within epoch")
        seen.add(name)
        order.append(name)
    if len(order) != n:
        raise ValueError("Missing TRAIN samples within epoch")
    batches = [order[i : i + size] for i in range(0, n, size)]
    steps = len(batches)
    if last > steps:
        raise ValueError("Tail longer than schedule")
    groups = Counter()
    values = []
    rates = []
    tail = Counter()
    empty = 0
    membership = []
    for i, batch in enumerate(batches):
        membership.append(digest(sorted(batch)))
        counts = Counter(pool[s][0] for s in batch)
        for group, k in counts.items():
            groups[group] += k / len(batch) / steps
        if i >= steps - last:
            tail.update(counts)
        values.append(fmean(pool[s][1] for s in batch))
        rates.append(fmean(pool[s][2] for s in batch))
        empty += int(all(pool[s][2] == 0 for s in batch))
    top = min(tail, key=lambda label: (-tail[label], label))
    total = tail.total()
    outside = {g: k / n for g, k in global_counts.items()}

    def tv(shares):
        return 0.5 * math.fsum(abs(shares.get(g, 0.0) - freq) for g, freq in outside.items())

    tail_shares = {g: v / total for g, v in sorted(tail.items())}
    weighted = {g: groups[g] for g in sorted(groups)}

    def dispersion(seq):
        center = fmean(seq)
        return math.sqrt(fmean((v - center) ** 2 for v in seq))

    return dict(
        order_sha=digest(order),
        batch_order_sha=digest(membership),
        partition_sha=digest(sorted(membership)),
        final_batch_sha=digest(sorted(batches[-1])),
        final_order_sha=digest(batches[-1]),
        empty_steps=empty,
        step_mean=fmean(values),
        step_activity=fmean(rates),
        step_sd=dispersion(values),
        activity_sd=dispersion(rates),
        step_group_shares=weighted,
        step_tv=tv(weighted),
        tail_group_shares=tail_shares,
        tail_tv=tv(tail_shares),
        tail_top=top,
        tail_share=tail_shares[top],
        tail_mean=fmean(values[-last:]),
        tail_activity=fmean(rates[-last:]),
    )


def audit(pool, trace, *, batch_size, epochs, tail_steps=1, arms=None):
    """Accept an ordered iterable per file. Only one epoch of IDs is held at once."""
    batch_size, epochs, tail_steps = map(_positive, (batch_size, epochs, tail_steps))
    data = _pool(pool)
    counts = Counter(v[0] for v in data.values())
    n = len(data)
    size = min(batch_size, n)
    steps = (n + size - 1) // size
    final = n - (steps - 1) * size
    if arms is not None:
        if not isinstance(arms, (list, tuple)) or not arms or len(set(map(_label, arms))) != len(arms):
            raise ValueError("Declare unique arms")
    runs = {}
    prior = None
    for (key, e), entries in groupby(_traces(trace), key=lambda item: item[0]):
        if key != prior and key in runs:
            raise ValueError("Keep all epochs of each arm together")
        track = runs.setdefault(key, [])
        if e != len(track) + 1 or e > epochs:
            raise ValueError("Require complete epochs in order starting at one")
        track.append(dict(epoch=e, **_epoch(entries, data, size, tail_steps, counts)))
        prior = key
    if not runs or any(len(v) != epochs for v in runs.values()):
        raise ValueError("Missing epochs")
    if arms is not None and set(arms) != set(runs):
        raise ValueError("Wrong set of arms")
    summaries = []
    for key, v in sorted(runs.items()):
        summaries.append(
            dict(
                arm=key,
                unique_orders=len({x["order_sha"] for x in v}),
                unique_partitions=len({x["partition_sha"] for x in v}),
                unique_final_batches=len({x["final_batch_sha"] for x in v}),
                empty_steps=sum(x["empty_steps"] for x in v),
                mean_step_sd=fmean(x["step_sd"] for x in v),
                mean_step_tv=fmean(x["step_tv"] for x in v),
                mean_tail_tv=fmean(x["tail_tv"] for x in v),
                single_group_tails=sum(len(x["tail_group_shares"]) == 1 for x in v),
                **{
                    name: digest([x[field] for x in v])
                    for name, field in (
                        ("orders", "order_sha"),
                        ("partitions", "partition_sha"),
                        ("batch_orders", "batch_order_sha"),
                        ("final_batches", "final_batch_sha"),
                        ("final_orders", "final_order_sha"),
                    )
                },
            )
        )
    pool_values = [v for _, v in sorted(data.items())]
    result = dict(
        schema=1,
        split="train",
        pool_sha=digest(data),
        samples=n,
        group_shares={g: k / n for g, k in sorted(counts.items())},
        value=fmean(v[1] for v in pool_values),
        activity=fmean(v[2] for v in pool_values),
        epochs=epochs,
        batch_size=batch_size,
        steps=steps,
        tail_steps=tail_steps,
        final_size=final,
        final_to_full_ratio=size / final if steps > 1 else None,
        declared_arms=sorted(arms) if arms is not None else None,
        arms=summaries,
        details=runs,
    )
    return {**result, "pin": digest(result)}


def verify(report, pool, trace, *, pin):
    """Rebuild from both original inputs and compare with a previously saved pin."""
    if not isinstance(report, dict) or report.get("pin") != pin:
        raise ValueError("Exposure pin mismatch")
    regenerated = audit(
        pool,
        trace,
        epochs=report.get("epochs"),
        batch_size=report.get("batch_size"),
        tail_steps=report.get("tail_steps"),
        arms=report.get("declared_arms"),
    )
    if regenerated["pin"] != pin or digest(regenerated) != digest(report):
        raise ValueError("Exposure inputs or report changed")
    return True


def _read(path, fields):
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream, strict=True)
        try:
            if rows.fieldnames != list(fields):
                raise ValueError("Expected CSV header " + ",".join(fields))
            yield from rows
        except csv.Error as exc:
            raise ValueError("Malformed exposure CSV") from exc


def audit_files(pool, trace, **args):
    return audit(_read(pool, POOL), _read(trace, TRACE), **args)


def export(report, target: Path, lang="en"):
    from .views import cell, num, table_page

    if target.exists() and any(target.iterdir()):
        raise ValueError("Use a fresh exposure directory")
    if digest({k: v for k, v in report.items() if k != "pin"}) != report["pin"]:
        raise ValueError("Exposure report changed")
    zh = lang == "zh"
    title = "同一批数据，训练顺序有何不同？" if zh else "Same samples, different order?"
    note = (
        "每轮逐项核验训练样本。末段指最后 "
        + str(report["tail_steps"])
        + " 步。各步等权时，短批中每个样本的系数更大。"
        if zh
        else f"Each TRAIN sample occurs once per epoch. Tail covers the last {report['tail_steps']} steps. Equal step weights give shorter batches more weight per sample."
    )

    def choose(en, cn):
        return cn if zh else en

    stats = [
        (choose("Samples", "样本"), report["samples"]),
        (choose("Epochs", "轮数"), report["epochs"]),
        (choose("Steps per epoch", "每轮步数"), report["steps"]),
        (choose("Final size", "末批大小"), report["final_size"]),
    ]
    rows = []
    for arm, items in sorted(report["details"].items()):
        for x in items:
            rows.append(
                [
                    cell(arm),
                    num(x["epoch"]),
                    num(x["empty_steps"]),
                    num(x["step_mean"], 4),
                    num(x["step_sd"], 4),
                    num(x["step_tv"], 4),
                    cell(x["tail_top"]),
                    num(100 * x["tail_share"], 2),
                    num(x["tail_tv"], 4),
                    num(x["tail_mean"], 4),
                    num(100 * x["tail_activity"], 2),
                    cell(x["partition_sha"][:12]),
                    cell(x["final_batch_sha"][:12]),
                ]
            )
    columns = (
        [
            "方案",
            "轮",
            "无活动批",
            "步均值",
            "步间标准差",
            "步权 TV",
            "末段最多组",
            "末段占比 %",
            "末段 TV",
            "末段步均值",
            "末段活动 %",
            "分批指纹",
            "末批指纹",
        ]
        if zh
        else [
            "Arm",
            "Epoch",
            "Inactive steps",
            "Step mean",
            "Step SD",
            "Step TV",
            "Tail leader",
            "Tail share %",
            "Tail TV",
            "Tail step mean",
            "Tail activity %",
            "Partition",
            "Final set",
        ]
    )
    footer = choose(
        "TV compares group proportions with the pool. Tail TV counts samples. Step TV gives each batch equal weight. Use full digests in JSON. Batch order alone cannot predict the optimizer's response.",
        "TV 表示相对总体分组比例的总变差距离。末段按样本计，步权按每批等权计。完整指纹见 JSON。顺序本身不能说明优化器实际更新了多少。",
    )
    html = table_page(title, note, stats, columns, rows, lang=lang, footer=footer)
    save_json(target / "exposure.json", report)
    (target / "exposure.html").write_text(html, encoding="utf-8")
