"""Entirely synthetic evidence for an offline smoke test. No empirical claims."""

import json
from pathlib import Path

from . import index
from .fetch import save_json
from .rank import Task, rank
from .reviewer import reflect
from .sources import Record
from .trials import Plan, review
from .views import export_review, export_search


def demo(path, lang="en"):
    folder = Path(path)
    if folder.exists() and any(folder.iterdir()):
        raise ValueError("Choose a new or empty folder for the synthetic demo")
    folder.mkdir(exist_ok=True, parents=True)
    db = index.connect(Path(":memory:"))
    try:
        records = [
            Record(
                "curated",
                "1",
                "Example",
                2025,
                "Synthetic example of energy disaggregation",
                "journal",
                "https://example.org/paper",
            ),
            Record(
                "curated",
                "2",
                "Example",
                2025,
                "Synthetic sensor time series with missing observations",
                "accepted",
                "https://example.org/transfer",
            ),
            Record(
                "curated",
                "3",
                "Example",
                2025,
                "Withdrawn synthetic energy disaggregation example",
                "withdrawn",
                "https://example.org/withdrawn",
            ),
        ]
        with db:
            index._upsert(db, "demo", "synthetic", records)
            index.materialize(db)
        result = rank(
            db,
            Task(
                "Synthetic examples",
                ["energy disaggregation"],
                ["time series"],
                {"gaps": ["missing observations"]},
            ),
        )
        export_search(result, folder, lang=lang)
    finally:
        db.close()
    plan = Plan(
        question="Synthetic paired experiment",
        hypothesis="Smoothing may reduce noise.",
        falsifier="Fewer false positives at the cost of lost events invalidates the claim.",
        control="raw",
        methods=["raw", "smooth", "silent"],
        cases=["A", "B", "C"],
        seeds=[1],
        primary="mae",
        directions={"mae": "min", "recall": "max"},
        budget={"updates": 50},
        min_wins=2,
        min_gain_pct=2,
        tolerances={"recall": 0.02},
        null_metric="null_mae",
        min_null_wins=2,
        safeguards=[{"name": "activity", "min_cases": 2, "bounds": {"recall": 0.6}}],
        diagnostic_only=["silent"],
    )
    rows = []
    for job in plan.jobs():
        case = job["case"]
        x = {"A": 1.0, "B": 1.5, "C": 0.8}[case]
        err, recall = {"raw": (10, 0.7), "smooth": (9, 0.72), "silent": (8, 0)}[job["method"]]
        null = 8 * x if case == "C" else 12 * x
        metrics = {
            "mae": null if job["method"] == "silent" else err * x,
            "recall": recall,
            "null_mae": null,
        }
        rows.append(
            {
                **job,
                "test_read": False,
                "train_id": "train-" + case,
                "valid_id": "val-" + case,
                "input": "sensor",
                "target": "sequence",
                "status": "ok",
                "metrics": metrics,
                "seconds": 3,
            }
        )
    save_json(folder / "plan.json", plan.definition())
    (folder / "records.jsonl").write_text("".join(json.dumps(x) + "\n" for x in rows), encoding="utf8")
    report = review(plan, rows)
    export_review(report, folder, lang=lang)
    save_json(folder / "reflection.json", reflect(report))
    return {
        "synthetic": True,
        "papers": len(result["items"]),
        "jobs": len(rows),
        "actions": {x["method"]: x["decision"] for x in report["methods"]},
    }
