"""Command-line entry point. Only explicit data or audit commands contact a service."""

from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys

from . import __version__
from .coverage import coverage
from .fetch import save_json
from .index import build, connect
from .rank import Task, rank
from .reviewer import check_decisions, packet, reflect
from .streams import scope
from .trials import Plan, review
from .views import export_coverage, export_search, export_review


def json_file(path):
    return path.read_text(encoding="utf8")


def data(path):
    return json.loads(json_file(path))


def years(text):
    try:
        parts = list(map(int, text.split(":")))
        lo, hi = parts[0], parts[-1]
        if len(parts) > 2 or not 1900 <= lo <= hi <= 2100:
            raise ValueError
        return tuple(range(lo, hi + 1))
    except ValueError as error:
        raise argparse.ArgumentTypeError("Use YEAR or START:END, inclusive") from error


def parser():
    root = argparse.ArgumentParser(prog="paper2trial", description=__doc__)
    root.add_argument("--version", action="version", version=__version__)
    root.add_argument("--home", type=Path, default=Path(".paper2trial"), help="Local state and snapshots")
    root.add_argument("--lang", choices=["en", "zh"], default="en")
    root.add_argument("--scope", type=Path, help="Custom JSON venue registry")
    subs = root.add_subparsers(dest="command", required=True)

    def cmd(name, help):
        return subs.add_parser(name, help=help, description=help)

    def timerange(c, required=False):
        c.add_argument("--years", type=years, required=required, default=())

    def venue(c):
        c.add_argument(
            "--venue", action="append", default=[], help="Repeat a canonical name to restrict scope"
        )

    def output(c):
        c.add_argument("--out", type=Path, required=True)

    def task(c, required=True):
        c.add_argument("--task", type=Path, required=required, help="A TOML research contract")

    def tracks(c):
        c.add_argument("--program", type=Path, help="Restrict to this reconciled program.json")
        c.add_argument("--track", action="append", default=[])

    def retrieval(c):
        tracks(c)
        timerange(c)
        venue(c)
        task(c)
        output(c)
        c.add_argument("--code", choices=["any", "linked", "checked", "licensed"], default="any")
        c.add_argument("--limit", type=int, default=100)

    cmd("scope", "Show the registered bibliographic streams")
    c = cmd("followup", "Find papers and counterexamples after a completed registered comparison")
    c.add_argument("run", type=Path)
    c.add_argument("profile", type=Path)
    c.add_argument("--project", type=Path, required=True)
    c.add_argument("--method", required=True)
    c.add_argument("--trace", help="Optional per-method SHA-256 field for overlap checks")
    c.add_argument("--per-signal", type=int, default=5)
    c.add_argument("--code", choices=("any", "linked", "checked", "licensed"), default="linked")
    c.add_argument("--audit-limit", type=int, default=0, help="Optional live GitHub checks")
    c.add_argument("--github-token-env", action="store_true")
    output(c)
    c = cmd("scout", "Run coverage, ranking, repository triage and reviewer handoff from a local index")
    c.add_argument("profile", type=Path)
    c.add_argument("--semantic", action="store_true")
    c.add_argument("--audit", action="store_true", help="Contact GitHub for the bounded live audit")
    c.add_argument("--github-token-env", action="store_true")
    c.add_argument("--previous", type=Path)
    output(c)
    c = cmd("sync", "Refresh public metadata snapshots. Use --refresh for mutable partitions.")
    timerange(c, True)
    venue(c)
    c.add_argument("--dblp", default="", metavar="YYYY-MM-01")
    c.add_argument("--paperlists", action="store_true")
    c.add_argument("--crossref", action="store_true")
    c.add_argument("--pmlr", action="store_true", help="Official PMLR conference volumes (meeting years)")
    c.add_argument(
        "--anthology",
        nargs="?",
        const="master",
        default="",
        metavar="REVISION",
        help="ACL Anthology main volumes. Optional 40-character commit pin",
    )
    c.add_argument(
        "--programs",
        action="store_true",
        help="Reviewed 2026 programs and Crossref conference volumes. See docs/editions.md",
    )
    c.add_argument("--rss", action="store_true", help="Robotics: Science and Systems official volumes")
    c.add_argument("--openreview", action="append", default=[], metavar="VENUE_ID")
    c.add_argument("--pwc", action="store_true")
    c.add_argument("--codegraph", action="store_true")
    c.add_argument("--refresh", action="store_true")
    c = cmd(
        "index", "Reconcile all inputs for a complete target range. Omitted partitions leave the index."
    )
    timerange(c, True)
    c.add_argument(
        "--add", type=Path, action="append", default=[], help="Curated JSONL; repeat on each update"
    )
    c.add_argument("--no-archives", action="store_true")
    c = cmd("enrich", "Look up missing abstracts for DOI records from public feeds via OpenAlex")
    timerange(c, True)
    venue(c)
    c.add_argument("--papers", type=Path, help="Optionally restrict to these ranked work IDs")
    c.add_argument("--limit", type=int, default=500, help="Maximum new DOI lookups")
    c = cmd("coverage", "Count coverage, ambiguous identifiers and repository evidence")
    timerange(c, True)
    output(c)
    c = cmd("kdd", "Reconcile the 2022 through 2026 official KDD tracks with the index")
    timerange(c, True)
    c.add_argument("--refresh", action="store_true")
    output(c)
    c = cmd("rank", "Find paper and repository leads using explicit rules and FTS5")
    retrieval(c)
    c.add_argument("--lane", choices=["direct", "transfer", "both"], default="both")
    c.add_argument("--pool", type=int, default=20000)
    c.add_argument("--per-method", type=int, default=0)
    c.add_argument("--include-secondary", action="store_true")
    c = cmd("blindspots", "Keep the union of title and abstract retrieval at a common cutoff")
    c.add_argument("--papers", type=Path, help="Restrict to an indexed reading list")
    c.add_argument("--prompt", action="append", required=True, help="Local research question, repeatable")
    c.add_argument("--limit", type=int, default=20)
    c.add_argument("--threads", type=int, default=4)
    c.add_argument("--include-keywords", action="store_true")
    timerange(c)
    venue(c)
    tracks(c)
    output(c)
    c = cmd("embed", "Build or refresh the optional local semantic index")
    timerange(c)
    venue(c)
    c.add_argument("--threads", type=int, default=4)
    c.add_argument("--fetch-model", action="store_true")
    c.add_argument("--linked-only", action="store_true")
    c = cmd("hybrid", "Fuse keyword and semantic ranks; each prompt receives its own search")
    retrieval(c)
    c.add_argument("--prompt", action="append", required=True)
    c.add_argument("--per-question", type=int, default=0)
    c.add_argument("--threads", type=int, default=4)
    c.add_argument("--pool", type=int, default=250)
    c = cmd("topics", "Cluster a bounded local corpus and report noise, assignments and year shares")
    timerange(c)
    venue(c)
    tracks(c)
    task(c, False)
    output(c)
    c.add_argument("--engine", choices=["bertopic", "bertopic-centroid", "kmeans"], default="bertopic")
    c.add_argument("--features", choices=["minilm", "lsa"], default="minilm")
    c.add_argument("--limit", type=int, default=5000)
    c.add_argument("--minimum", type=int, default=30)
    c.add_argument("--clusters", type=int, default=30)
    c.add_argument("--seed", type=int, default=42)
    c.add_argument("--threads", type=int, default=4)
    c.add_argument("--title-only", action="store_true")
    c.add_argument("--require-abstract", action="store_true")
    for name, help in (
        ("audit", "Check public repo status, license label and default branch revision"),
        ("find-code", "Send a bounded list of published titles to GitHub for repository discovery"),
    ):
        c = cmd(name, help)
        c.add_argument("--papers", type=Path, required=True)
        c.add_argument("--limit", type=int, default=10)
        c.add_argument(
            "--github-token-env", action="store_true", help="Read GITHUB_TOKEN from this process"
        )
        if name == "audit":
            c.add_argument("--refresh", action="store_true")
        output(c)
    c = cmd("triage", "Deduplicate pinned code leads and prioritize source review offline")
    c.add_argument("--papers", type=Path, required=True)
    c.add_argument("--trace", type=Path, action="append", required=True)
    c.add_argument("--notes", type=Path, help="Optional task-specific judgments for exact revisions")
    c.add_argument("--question", type=int, help="Restrict to one question in a blindspots report")
    output(c)
    c = cmd("handoff", "Prepare task-bound reviews from pinned, annotated code leads")
    task(c)
    c.add_argument("--queue", type=Path, required=True, help="Reviewed triage.json")
    c.add_argument("--pin", required=True, help="Previously recorded triage pin")
    c.add_argument("--watch", type=Path, required=True, help="Local Crossref Retraction Watch CSV")
    c.add_argument("--lane", choices=["direct", "transfer", "both"], default="both")
    c.add_argument("--limit", type=int, default=20)
    output(c)
    c = cmd("deposits", "Preview or look up registered software for 1 to 20 indexed papers")
    c.add_argument("--papers", type=Path, required=True)
    c.add_argument("--watch", type=Path, help="Skip papers with unresolved publication notices")
    c.add_argument("--online", action="store_true", help="Send public title phrases and DOIs to DataCite")
    c.add_argument(
        "--inventory", action="store_true", help="Also read Zenodo file metadata for version DOIs"
    )
    output(c)
    c = cmd("trace-code", "Cross-check local papers against public GitHub projects at pinned commits")
    c.add_argument("--papers", type=Path, required=True)
    c.add_argument(
        "--query", action="append", default=[], help="Public project keywords sent to GitHub, repeatable"
    )
    c.add_argument("--repo", action="append", default=[], help="Explicit public owner/name, repeatable")
    c.add_argument("--linked", action="store_true", help="Trace only links resolved from the local index")
    c.add_argument(
        "--reuse",
        type=Path,
        action="append",
        default=[],
        metavar="TRACE",
        help="Reuse pinned reads for unchanged links with --linked, repeatable",
    )
    c.add_argument(
        "--plan-only", action="store_true", help="Write the linked project plan without contacting GitHub"
    )
    c.add_argument("--pages", type=int, default=1)
    c.add_argument("--limit", type=int, default=10)
    c.add_argument("--github-token-env", action="store_true", help="Use GITHUB_TOKEN only for GitHub")
    output(c)
    c = cmd("packet", "Prepare a local human or AI review packet")
    task(c)
    c.add_argument("--papers", type=Path, required=True)
    c.add_argument("--limit", type=int, default=20)
    c.add_argument("--include-abstract", action="store_true")
    output(c)
    c = cmd("check", "Validate decisions bound to a particular evidence packet")
    c.add_argument("folder", type=Path)
    c = cmd("carry", "Recheck prior decisions against a fresh unreviewed packet")
    c.add_argument("previous", type=Path)
    c.add_argument("current", type=Path)
    c.add_argument(
        "--allow-rank-changes", action="store_true", help="Allow changes confined to retrieval neighbors"
    )
    output(c)
    c = cmd("bind", "Bind reviewed mechanisms and a local source registry to a fixed plan")
    c.add_argument("plan", type=Path)
    c.add_argument("folder", type=Path, help="Reviewed evidence directory")
    c.add_argument("registry", type=Path, help="Local map from methods to reviewed adapter sources")
    c.add_argument("--project", type=Path, required=True, help="Root for the reviewed source files")
    output(c)
    c = cmd("plan", "Create a fixed control-by-case-by-seed job list")
    c.add_argument("plan", type=Path)
    output(c)
    c = cmd("ingest", "Verify externally executed jobs against registered sources and append one batch")
    c.add_argument("folder", type=Path, help="Existing binding directory")
    c.add_argument("records", type=Path, help="New JSONL rows including their binding, plan and job fields")
    c.add_argument("--project", type=Path, required=True, help="Root for the registered sources")
    c = cmd("review", "Verify paired trial results and produce a readable report plus reflection JSON")
    c.add_argument("plan", type=Path)
    c.add_argument("records", type=Path)
    output(c)
    c = cmd("sampling", "Compare actual training IDs and loss weights across two draws")
    c.add_argument("manifest", type=Path)
    output(c)
    c = cmd("plateaus", "Flag exact static spells on a complete training grid")
    c.add_argument("signals", type=Path)
    c.add_argument("--step", type=int, required=True)
    c.add_argument("--duration", type=int, required=True)
    c.add_argument("--floor", type=float, required=True)
    output(c)
    c = cmd("interaction", "Compare the same intervention across four matched validation methods")
    c.add_argument("run", type=Path)
    c.add_argument("--project", type=Path, required=True)
    c.add_argument("--arms", nargs=4, required=True, metavar=("L0", "L1", "R0", "R1"))
    c.add_argument("--match", action="append", required=True, help="Shared per-seed SHA-256 field")
    c.add_argument("--unit", help="Optional higher-level grouping field")
    c.add_argument("--metric", help="Registered metric, defaults to primary")
    output(c)
    c = cmd("identity", "Compare trace identities across paired, registered observations")
    c.add_argument("run", type=Path)
    c.add_argument("--project", type=Path, required=True)
    c.add_argument("--trace", required=True)
    c.add_argument("--upstream")
    c.add_argument("--kind", choices=("artifact", "predictions"), default="artifact")
    output(c)
    c = cmd("exposure", "Audit permutations and minibatch exposure on TRAIN")
    c.add_argument("pool", type=Path)
    c.add_argument("trace", type=Path)
    c.add_argument("--batch-size", type=int, required=True)
    c.add_argument("--epochs", type=int, required=True)
    c.add_argument("--tail-steps", type=int, default=1)
    c.add_argument("--arm", action="append")
    output(c)
    for tool, help_text in (
        ("efficiency", "Seal a TRAIN timing design or audit measurements against its pin"),
        ("isolation", "Check independent TRAIN replays before, during and after concurrency"),
    ):
        c = cmd(tool, help_text)
        c.add_argument("spec", type=Path, help="Design or sealed plan JSON")
        c.add_argument("--observations", type=Path)
        c.add_argument("--pin")
        output(c)
    c = cmd("spans", "Compare duration, request count and label support on a TRAIN calendar")
    c.add_argument("calendar", type=Path)
    c.add_argument("--propose", type=int, metavar="SEED", help="Couple uniform requests across widths")
    c.add_argument("--plan", type=Path)
    c.add_argument("--pin")
    c.add_argument("--labels", type=Path, help="Retrospective TRAIN counts for a sealed plan")
    output(c)
    c = cmd("editions", "Check title collisions and retired repository evidence against an earlier index")
    c.add_argument("--prior", type=Path, required=True, help="Previous library.sqlite3 snapshot")
    output(c)
    c = cmd("notices", "Check DOI records and explicit title notices before code review")
    c.add_argument("--watch", type=Path, required=True, help="Local Crossref Retraction Watch CSV")
    c.add_argument(
        "--papers", type=Path, help="A ranked JSON shortlist. Default covers published index entries."
    )
    output(c)
    c = cmd("populations", "Audit unit identities, shared samples, time order and evaluation claims")
    c.add_argument("design", type=Path)
    output(c)
    c = cmd("support", "Compute TRAIN label-support risk under stratified sampling")
    c.add_argument("design", type=Path)
    output(c)
    c = cmd("eras", "Audit TRAIN coverage across declared source regimes")
    c.add_argument("blocks", type=Path)
    c.add_argument("periods", type=Path)
    c.add_argument(
        "--propose", type=int, metavar="SEED", help="Propose a quota-matched alternative with this seed"
    )
    output(c)
    c = cmd("shortlist", "Seal early choices using the later plan only")
    c.add_argument("rule", type=Path)
    c.add_argument("early", type=Path)
    c.add_argument("late_plan", type=Path)
    output(c)
    c = cmd("replay", "Audit a sealed shortlist on complete VALID trajectories")
    c.add_argument("lock", type=Path)
    c.add_argument("early", type=Path)
    c.add_argument("late", type=Path)
    c.add_argument("--pin", required=True)
    output(c)
    c = cmd("reading-changes", "Compare two fixed-query blindspots reports and isolate new reading")
    c.add_argument("previous", type=Path)
    c.add_argument("current", type=Path)
    output(c)
    c = cmd("changes", "Read only changed studies between two progress inventories")
    c.add_argument("previous", type=Path)
    c.add_argument("current", type=Path)
    output(c)
    c = cmd("cost-window", "Audit common cost ratios under every single group omission")
    c.add_argument("spec", type=Path)
    output(c)
    c = cmd("quota-plan", "Freeze per-stratum priorities before seeing outcomes")
    c.add_argument("spec", type=Path)
    output(c)
    c = cmd("quota-feasibility", "Check whether priorities can shift slots before seeing outcomes")
    c.add_argument("plan", type=Path)
    c.add_argument(
        "--gain-span", type=float, help="Assumed upper bound on the within-stratum range of gains"
    )
    output(c)
    c = cmd("quota-score", "Replay a frozen policy against same-budget random assignment")
    c.add_argument("plan", type=Path)
    c.add_argument("panel", type=Path)
    c.add_argument(
        "--count", action="store_true", help="Enumerate at most 500,000 allocations for up to 128 units"
    )
    output(c)
    c = cmd("quota-contrast", "Compare two allocation plans under the same quotas and missing outcomes")
    c.add_argument("first", type=Path)
    c.add_argument("second", type=Path)
    c.add_argument("panel", type=Path)
    c.add_argument("--bound", type=float, help="Maximum absolute gain per missing pair in metric units")
    output(c)
    c = cmd("allocation", "Bound paired gains at every group coverage level")
    c.add_argument("spec", type=Path)
    c.add_argument("--count", action="store_true", help="Count exact wins and ties for up to 30 groups")
    output(c)
    c = cmd("lineage", "Join reviewed papers to archived validation trials and recompute their screens")
    c.add_argument("inventory", type=Path)
    c.add_argument(
        "--root", type=Path, help="Base for relative inventory paths, default inventory directory"
    )
    output(c)
    c = cmd("prevalence", "Check whether a lower overall loss hides worse event errors")
    c.add_argument("spec", type=Path)
    output(c)
    c = cmd("continuity", "Check whether complete windows can meet period quotas on a fixed grid")
    c.add_argument("spec", type=Path)
    output(c)
    c = cmd("ceiling", "Check if fixed error bounds rule out a planned improvement")
    c.add_argument("spec", type=Path)
    output(c)
    c = cmd("team", "Prepare independent questions or review three evidence cards without dispatch")
    c.add_argument("brief", type=Path)
    c.add_argument("--cards", type=Path, help="List of observed replies, including disagreement")
    c.add_argument("--binding", type=Path, help="Registered comparison folder")
    c.add_argument("--project", type=Path, help="Source root to verify against the binding")
    output(c)
    c = cmd("queue", "Estimate independent training time and plan research under a usage reserve")
    c.add_argument("spec", type=Path)
    c.add_argument("--replay", action="store_true", help="Audit an old snapshot with no live instructions")
    output(c)
    c = cmd("chronology", "Check which label packages a shared model could see at prediction time")
    c.add_argument("spec", type=Path)
    c = cmd("reserve", "Separate active fits from contingent stages and exclude broken dependencies")
    c.add_argument("spec", type=Path)
    c.add_argument("--replay", action="store_true", help="Reconstruct coverage at observation time")
    output(c)
    c = cmd("fleet", "Estimate the first and last parallel queues to finish")
    c.add_argument("spec", type=Path)
    c.add_argument("--replay", action="store_true", help="Align all pools at the latest observation")
    output(c)
    c = cmd("gap-lock", "Commit two forecasts and their tick coordinates")
    c.add_argument("policy", type=Path)
    c = cmd("gap-bound", "Bound paired MAE gain when reference readings are missing")
    c.add_argument("policy", type=Path)
    c.add_argument("observations", type=Path)
    c.add_argument("--pin", required=True, help="Expected forecast policy fingerprint")
    output(c)
    c = cmd("label-lock", "Commit a power band and a fixed reporting clock")
    c.add_argument("policy", type=Path)
    c = cmd("label-scale", "Compare within-block readings and block-average labels")
    c.add_argument("policy", type=Path)
    c.add_argument("observations", type=Path)
    c.add_argument("--pin", required=True, help="Expected label policy fingerprint")
    output(c)
    c = cmd("energy-lock", "Commit the time support and nested energy blocks")
    c.add_argument("policy", type=Path)
    c = cmd("energy-scale", "Compare paired power errors before and after time integration")
    c.add_argument("policy", type=Path)
    c.add_argument("observations", type=Path)
    c.add_argument("--pin", required=True, help="Expected energy policy fingerprint")
    output(c)
    c = cmd("replay-lock", "Commit the loss, units and seeds for a crossed validation audit")
    c.add_argument("policy", type=Path)
    c = cmd("replay-audit", "Separate the effect of replay at training and evaluation")
    c.add_argument("policy", type=Path)
    c.add_argument("observations", type=Path)
    c.add_argument("--pin", required=True, help="Expected replay policy fingerprint")
    output(c)
    c = cmd("choice-lock", "Commit one choice per unit without loading validation losses")
    c.add_argument("policy", type=Path)
    c = cmd("choice", "Check the cost of wrong choices over paired validation periods")
    c.add_argument("policy", type=Path)
    c.add_argument("outcomes", type=Path)
    c.add_argument("--pin", required=True, help="Policy fingerprint recorded before evaluation")
    output(c)
    c = cmd("composition", "Bound paired MAE gains at fixed group prevalence and unit weights")
    c.add_argument("spec", type=Path)
    output(c)
    c = cmd("matching", "Audit eligible opportunities in uniformly random TRAIN pairings")
    c.add_argument("spec", type=Path)
    output(c)
    c = cmd("ordinal", "Allocate a label budget under an uncertain residual SD order")
    c.add_argument("spec", type=Path)
    output(c)
    c = cmd("reuse", "Audit repeated validation coverage across registered studies")
    c.add_argument("manifest", type=Path)
    c.add_argument("panels", nargs="+", type=Path)
    c.add_argument("--pin", required=True, help="Expected validation manifest fingerprint")
    output(c)
    c = cmd("tradeoffs", "Explain what paired validation wins cost under the original checks")
    c.add_argument("folder", type=Path)
    c.add_argument("--pin", required=True, help="Expected plan fingerprint")
    c.add_argument("--project", type=Path, help="Verify bound sources in this project")
    output(c)
    c = cmd("contrast", "Distinguish repeated endpoint gains from proxy improvements")
    c.add_argument("policy", type=Path)
    c.add_argument("panels", nargs="+", type=Path)
    output(c)
    c = cmd("stability", "Test whether cheaper validation ranks agree with a higher budget")
    c.add_argument("policy", type=Path)
    c.add_argument("early", type=Path)
    c.add_argument("late", type=Path)
    output(c)
    c = cmd("demo", "Exercise retrieval and a paired comparison using synthetic in-memory records")
    output(c)
    return root


def run(a):
    mode = a.command
    root = a.home
    catalog = scope(a.scope)
    if mode == "scope":
        return catalog
    if mode == "sync":
        from .sync import sync

        r = sync(
            root,
            a.years,
            release=a.dblp,
            catalog=catalog,
            journals=a.crossref,
            proceedings=a.pmlr,
            anthology=a.anthology,
            robotics=a.rss,
            programs=a.programs,
            lists=a.paperlists,
            archive=a.pwc,
            graph=a.codegraph,
            venue_ids=a.openreview,
            names=a.venue,
            refresh=a.refresh,
        )
        return {"states": dict(Counter(x["state"] for x in r["results"])), "errors": r["errors"]}
    if mode == "interaction":
        from .interaction import compare, export

        report = compare(a.run, a.project, arms=a.arms, match=a.match, unit=a.unit, metric=a.metric)
        export(report, a.out, a.lang)
        return {"pin": report["pin"], **report["summary"]}
    if mode == "identity":
        from .identity import compare, export

        report = compare(a.run, a.project, trace=a.trace, upstream=a.upstream, kind=a.kind)
        export(report, a.out, a.lang)
        return {"pin": report["pin"], **report["summary"]}
    if mode == "exposure":
        from .exposure import audit_files, export

        report = audit_files(
            a.pool, a.trace, batch_size=a.batch_size, epochs=a.epochs, tail_steps=a.tail_steps, arms=a.arm
        )
        export(report, a.out, a.lang)
        return {
            "pin": report["pin"],
            "samples": report["samples"],
            "arms": len(report["arms"]),
            "final_size": report["final_size"],
        }
    if mode == "triage":
        from . import triage

        result = triage.build(
            data(a.papers)["items"],
            [data(path) for path in a.trace],
            decisions=data(a.notes) if a.notes else None,
            question=a.question,
        )
        triage.export(result, a.out, a.lang)
        return {"pin": result["pin"], **result["summary"]}
    if mode in ("efficiency", "isolation"):
        if mode == "efficiency":
            from . import efficiency as measurement
        else:
            from . import isolation as measurement

        design = measurement.read(a.spec)
        if (a.observations is None) != (a.pin is None):
            raise ValueError("Supply observations and the original plan pin together")
        if a.observations is None:
            plan = measurement.seal(design)
            measurement.export(plan, a.out, lang=a.lang)
            return {"pin": plan["pin"], "cells": len(design["cells"])}
        result = measurement.audit(design, measurement.read(a.observations), pin=a.pin)
        measurement.export(design, a.out, report=result, lang=a.lang)
        return {"pin": result["pin"], **result["summary"]}
    if mode == "spans":
        from . import spans

        calendar = data(a.calendar)
        audit = None
        if any(x is not None for x in (a.plan, a.labels, a.pin)):
            if not (a.plan and a.labels and a.pin) or a.propose is not None:
                raise ValueError("Supply --plan, --pin and --labels together without --propose")
            sealed = data(a.plan)
            audit = spans.audit(calendar, sealed, data(a.labels), pin=a.pin)
        else:
            sealed = spans.plan(calendar, seed=a.propose)
        spans.export(sealed, a.out, report=audit, lang=a.lang)
        return {
            "pin": sealed["pin"],
            "calendar": sealed["calendar"],
            "eligible": sealed["eligible"],
            "analysis": audit["pin"] if audit else None,
        }
    if mode == "handoff":
        from . import handoff

        return handoff.run(
            root / "library.sqlite3",
            data(a.queue),
            a.pin,
            Task.read(a.task),
            a.watch,
            a.out,
            lang=a.lang,
            lane=a.lane,
            limit=a.limit,
        )
    if mode == "editions":
        from . import editions

        return editions.run(root / "library.sqlite3", a.prior, a.out, a.lang)
    if mode == "deposits":
        from . import deposits

        return deposits.run(
            root / "library.sqlite3",
            data(a.papers),
            a.watch,
            a.out,
            a.lang,
            online=a.online,
            files=a.inventory,
        )
    if mode == "notices":
        from . import notices

        return notices.run(
            root / "library.sqlite3", a.watch, data(a.papers) if a.papers else None, a.out, a.lang
        )
    if mode == "populations":
        from . import populations

        report = populations.audit(populations.read(a.design))
        populations.export(report, a.out, a.lang)
        return {
            **{k: report[k] for k in ("pin", "cases", "distinct_evaluation_units", "counts", "mixed")},
            "errors": report["flagged_cases"],
        }
    if mode == "support":
        from .support import audit, export

        report = audit(data(a.design))
        export(report, a.out, a.lang)
        return {"pin": report["pin"], "budget": report["budget"], "designs": len(report["designs"])}
    if mode == "eras":
        from .eras import audit_files, export

        report = audit_files(a.blocks, a.periods, seed=a.propose)
        export(report, a.out, a.lang)
        return {"pin": report["pin"], "decision": report["decision"], **report["summary"]}
    if mode in {"sampling", "plateaus"}:
        from .quality import sample_file, signal_file, export as write_quality

        report = (
            sample_file(a.manifest)
            if mode == "sampling"
            else signal_file(a.signals, a.step, a.duration, a.floor)
        )
        write_quality(report, a.out, a.lang)
        return {k: v for k, v in report.items() if k != "runs"}
    if mode in {"shortlist", "replay"}:
        from . import shortlist
        from .stability import read_pair

        if mode == "shortlist":
            try:
                rule = shortlist.Rule(**data(a.rule))
            except TypeError as exc:
                raise ValueError("Invalid shortlist rule") from exc
            locked = shortlist.seal(rule, *read_pair(a.early), Plan.read(a.late_plan))
            shortlist.export_seal(locked, a.out)
            return {"pin": locked["pin"], "cases": len(locked["selections"])}
        result = shortlist.replay(data(a.lock), a.pin, *read_pair(a.early), *read_pair(a.late))
        shortlist.export(result, a.out, a.lang)
        return {k: result[k] for k in ("decision", "expected", "prefixes", "checks")}
    if mode == "reading-changes":
        from .reading_changes import compare as compare_readings, export as write_readings
        from .populations import read

        delta = compare_readings(read(a.previous), read(a.current))
        write_readings(delta, a.out, a.lang)
        return {**delta["summary"], "pin": delta["pin"]}
    if mode == "changes":
        from .changes import compare as compare_inventories, export as write_changes
        from .populations import read

        result = compare_inventories(read(a.previous), read(a.current))
        write_changes(result, a.out, a.lang)
        return {k: result[k] for k in ("changed", "unchanged", "comparable_completions", "concerns", "pin")}
    if mode == "cost-window":
        from .cost_window import analyze as cost_window, export
        from .populations import read

        result = cost_window(read(a.spec))
        export(result, a.out, a.lang)
        return {k: result[k] for k in ("summary", "full", "robust", "pin")}
    if mode == "quota-plan":
        from .populations import read
        from .quota_replay import freeze, save_plan

        plan = freeze(read(a.spec))
        save_plan(plan, a.out)
        return {"pin": plan["pin"], "units": len(plan["rates"])}
    if mode == "quota-feasibility":
        from .populations import read
        from .quota_feasibility import assess, export

        result = assess(read(a.plan), gain_span=a.gain_span)
        export(result, a.out, a.lang)
        return {**result["summary"], "pin": result["pin"]}
    if mode == "quota-score":
        from .populations import read
        from .quota_replay import evaluate, export

        result = evaluate(read(a.plan), read(a.panel), count=a.count)
        export(result, a.out, a.lang)
        return {**result["summary"], "pin": result["pin"]}
    if mode == "quota-contrast":
        from .populations import read
        from .quota_contrast import compare
        from .quota_report import export

        result = compare(read(a.first), read(a.second), read(a.panel), bound=a.bound)
        export(result, a.out, a.lang)
        return {**result["summary"], "pin": result["pin"]}
    if mode == "allocation":
        from .allocation import analyze as analyze_allocation, export as write_allocation
        from .populations import read

        result = analyze_allocation(read(a.spec), count=a.count)
        write_allocation(result, a.out, a.lang)
        return {**result["summary"], "pin": result["pin"]}
    if mode == "lineage":
        from .lineage import build as build_lineage, export as write_lineage
        from .populations import read

        result = build_lineage(read(a.inventory), a.root or a.inventory.parent)
        write_lineage(result, a.out, a.lang)
        return {**result["summary"], "pin": result["pin"]}
    if mode == "prevalence":
        from .populations import read
        from .prevalence import assess as check_mix, export as write_mix

        spec = read(a.spec)
        result = check_mix(spec)
        write_mix(result, a.out, a.lang, spec=spec, pin=result["pin"])
        return {**result["summary"], "pin": result["pin"]}
    if mode == "continuity":
        from .continuity import assess as check_intervals, export as write_intervals
        from .populations import read

        spec = read(a.spec)
        result = check_intervals(spec)
        write_intervals(result, a.out, a.lang, spec=spec, pin=result["pin"])
        return {**result["summary"], "pin": result["pin"]}
    if mode == "ceiling":
        from .ceiling import assess as check_ceiling, export as write_ceiling
        from .populations import read

        result = check_ceiling(read(a.spec))
        write_ceiling(result, a.out, a.lang)
        return {**result["summary"], "pin": result["pin"]}
    if mode == "team":
        from .populations import read
        from .team import export as write_team, review as review_team

        report = review_team(
            read(a.brief), read(a.cards) if a.cards else [], folder=a.binding, project=a.project
        )
        write_team(report, a.out, a.lang)
        return {k: report[k] for k in ("cycle", "decision", "objections", "missing", "authorized", "pin")}
    if mode == "queue":
        from .populations import read
        from .queue import assess, export as write_queue

        outcome = assess(read(a.spec), replay=a.replay)
        write_queue(outcome, a.out, a.lang)
        return {
            k: outcome[k]
            for k in (
                "snapshot",
                "replay",
                "action",
                "stop_research",
                "detached_jobs",
                "review_after_minutes",
                "pin",
            )
        }
    if mode == "chronology":
        from .chronology import audit_chronology
        from .populations import read

        return audit_chronology(read(a.spec))
    if mode == "reserve":
        from .populations import read
        from .reserve_report import summarize, export as write_reserve

        outcome = summarize(read(a.spec), replay=a.replay)
        write_reserve(outcome, a.out, a.lang)
        return {k: v for k, v in outcome.items() if k != "stages"}
    if mode == "fleet":
        from .fleet import assess_fleet
        from .fleet_report import export as write_fleet
        from .populations import read

        result = assess_fleet(read(a.spec), replay=a.replay)
        write_fleet(result, a.out, a.lang)
        return {key: value for key, value in result.items() if key != "pools"}
    if mode in ("gap-lock", "gap-bound"):
        from . import gap_bounds
        from .populations import read

        policy = read(a.policy)
        committed = gap_bounds.lock(policy)
        if mode == "gap-lock":
            return committed
        if a.pin != committed["policy_pin"]:
            raise ValueError("Unexpected forecast policy pin")
        outcome = gap_bounds.analyze(policy, read(a.observations), pin=a.pin)
        gap_bounds.export(outcome, a.out, a.lang)
        return dict(pin=outcome["pin"], **outcome["summary"])
    if mode in ("label-lock", "label-scale"):
        from . import label_scale
        from .populations import read

        policy = read(a.policy)
        committed = label_scale.lock(policy)
        if mode == "label-lock":
            return committed
        if a.pin != committed["policy_pin"]:
            raise ValueError("Unexpected label policy pin")
        outcome = label_scale.analyze(policy, read(a.observations), pin=a.pin)
        label_scale.export(outcome, a.out, a.lang)
        return dict(pin=outcome["pin"], **outcome["summary"])
    if mode in ("energy-lock", "energy-scale"):
        from . import energy_scale
        from .populations import read

        policy = read(a.policy)
        committed = energy_scale.lock(policy)
        if mode == "energy-lock":
            return committed
        if a.pin != committed["policy_pin"]:
            raise ValueError("Unexpected energy policy pin")
        outcome = energy_scale.analyze(policy, read(a.observations), pin=a.pin)
        energy_scale.export(outcome, a.out, a.lang)
        return dict(pin=outcome["pin"], **outcome["summary"])
    if mode in ("replay-lock", "replay-audit"):
        from .populations import read
        from .replay_audit import analyze as replay_audit, lock as replay_lock
        from .replay_report import export as export_replay

        policy = read(a.policy)
        committed = replay_lock(policy)
        if mode == "replay-lock":
            return committed
        if a.pin != committed["policy_pin"]:
            raise ValueError("Unexpected policy pin")
        outcome = replay_audit(policy, read(a.observations), pin=a.pin)
        export_replay(outcome, a.out, a.lang)
        return dict(pin=outcome["pin"], **outcome["summary"])
    if mode in ("choice-lock", "choice"):
        from .choice import analyze as audit_choices, lock as lock_choices
        from .populations import read

        policy = read(a.policy)
        summary = lock_choices(policy)
        if mode == "choice-lock":
            return summary
        if a.pin != summary["policy_pin"]:
            raise ValueError("Policy commitment mismatch")
        from .choice_report import export as write_choices

        outcome = audit_choices(policy, read(a.outcomes), pin=a.pin)
        write_choices(outcome, a.out, a.lang)
        return dict(summary, common=len(outcome["common_units"]), pin=outcome["pin"])
    if mode == "composition":
        from .composition import analyze as analyze_composition
        from .composition_report import export as write_composition
        from .populations import read

        outcome = analyze_composition(read(a.spec))
        write_composition(outcome, a.out, a.lang)
        return {k: v for k, v in outcome.items() if k not in ("rows", "bounds")}
    if mode == "matching":
        from .matching import analyze as matching, export as write_matching
        from .populations import read

        outcome = matching(read(a.spec))
        write_matching(outcome, a.out, a.lang)
        return {k: outcome[k] for k in ("plan", "n", "flagged", "rounds", "pin")}
    if mode == "ordinal":
        from .ordinal import design, verify, export as write_ordinal
        from .populations import read

        spec = read(a.spec)
        outcome = design(spec)
        verify(spec, outcome)
        write_ordinal(outcome, a.out, a.lang)
        return {k: outcome[k] for k in ("plan", "budget", "order", "fraction", "pin")}
    if mode == "reuse":
        from .reuse import inspect, export as write_reuse

        outcome = inspect(a.manifest, a.panels, pin=a.pin)
        write_reuse(outcome, a.out, a.lang)
        return {k: outcome[k] for k in ("manifest", "guidance", "totals", "pin")}
    if mode == "tradeoffs":
        from .tradeoffs import inspect, export as write_tradeoffs

        outcome = inspect(a.folder, pin=a.pin, project=a.project)
        write_tradeoffs(outcome, a.out, a.lang)
        return {k: outcome[k] for k in ("plan", "primary", "expected_cases", "scope", "pin")}
    if mode == "contrast":
        from .contrast import Contrast, compare, export as write_contrast
        from .stability import read_pair

        outcome = compare(Contrast(**data(a.policy)), [read_pair(x) for x in a.panels])
        write_contrast(outcome, a.out, a.lang)
        return {k: outcome[k] for k in ("decision", "joint_wins", "expected", "reasons")}
    if mode == "stability":
        from .stability import Policy, audit as audit_budget, read_pair, export as write_stability

        outcome = audit_budget(Policy(**data(a.policy)), *read_pair(a.early), *read_pair(a.late))
        write_stability(outcome, a.out, a.lang)
        return {
            k: outcome[k]
            for k in ("decision", "completed", "expected", "median_tau", "median_overlap", "reasons")
        }
    if mode == "demo":
        from .example import demo

        return demo(a.out, a.lang)
    if mode == "check":
        accepted = check_decisions(data(a.folder / "evidence.json"), data(a.folder / "decisions.json"))
        return {"adapters": [x["adapter"] for x in accepted], "executed": False}
    if mode == "carry":
        from .renewal import carry

        change = carry(a.previous, a.current, a.out, allow_rank_changes=a.allow_rank_changes, lang=a.lang)
        return {k: change[k] for k in ("counts", "current", "executed")}
    if mode == "bind":
        from .bridge import bind, register

        plan = Plan.read(a.plan)
        receipt = bind(
            plan,
            data(a.folder / "evidence.json"),
            data(a.folder / "decisions.json"),
            data(a.registry),
            a.project,
        )
        register(receipt, a.out)
        return {"pin": receipt["pin"], "methods": len(plan.methods), "executed": False}
    if mode == "plan":
        p = Plan.read(a.plan)
        if (a.out / "jobs.json").exists():
            raise ValueError("Preserve the registered matrix. Choose a new plan directory.")
        save_json(a.out / "jobs.json", {"pin": p.pin, "definition": p.definition(), "jobs": list(p.jobs())})
        return {"pin": p.pin, "jobs": len(p.methods) * len(p.seeds) * len(p.cases)}
    if mode == "ingest":
        from .bridge import ingest_bound

        rows = (json.loads(line) for line in json_file(a.records).splitlines() if line.strip())
        report = ingest_bound(a.folder, a.project, rows, lang=a.lang)
        return {
            "received": report["received"],
            "expected": report["expected"],
            "failures": len(report["failures"]),
        }
    if mode == "review":
        p = Plan.read(a.plan)
        rows = (json.loads(line) for line in json_file(a.records).splitlines() if line.strip())
        report = review(p, rows)
        export_review(report, a.out, lang=a.lang)
        save_json(a.out / "reflection.json", reflect(report))
        return {
            "received": report["received"],
            "expected": report["expected"],
            "failed": len(report["failures"]),
            "decisions": dict(Counter(x["decision"] for x in report["methods"])),
        }
    db = connect(root / "library.sqlite3")
    try:
        if mode == "kdd":
            from .programs import kdd

            return kdd(db, root / "snapshots", a.years, a.out, refresh=a.refresh)
        work_keys = None
        program_info = None
        if mode in ("rank", "hybrid", "topics", "blindspots") and (a.program or a.track):
            from .programs import cohort

            if not (a.program and a.track):
                raise ValueError("Provide --program and --track together")
            work_keys = cohort(db, a.program, a.track)
            program_info = dict(tracks=a.track, pin=data(a.program)["pin"], eligible_program=len(work_keys))
        if mode == "blindspots":
            from . import blindspots

            if a.papers:
                if a.program or a.venue or a.years:
                    raise ValueError("Use a supplied paper list or catalog filters, not both")
                work_keys = blindspots.choose_works(db, data(a.papers)["items"])
            result = blindspots.evaluate(
                db,
                root,
                a.prompt,
                limit=a.limit,
                threads=a.threads,
                include_keywords=a.include_keywords,
                years=a.years,
                venues=a.venue,
                works=work_keys,
            )
            if program_info:
                result["program"] = program_info
            blindspots.export(result, a.out, a.lang)
            return {
                "examined": result["examined"],
                "with_abstract": result["with_abstract"],
                "returned": len(result["items"]),
            }
        if mode == "enrich":
            from .enrichment import enrich

            work_ids = [row["work"] for row in data(a.papers)["items"]] if a.papers else []
            if a.papers and not work_ids:
                raise ValueError("Empty shortlist")
            return enrich(
                db, root / "snapshots", years=a.years, venues=a.venue, works=work_ids, limit=a.limit
            )
        if mode == "followup":
            from .followup import followup

            if a.github_token_env and not os.environ.get("GITHUB_TOKEN"):
                raise ValueError("GITHUB_TOKEN is unset")
            return followup(
                db,
                a.run,
                a.project,
                a.method,
                a.profile,
                a.out,
                trace=a.trace,
                per_signal=a.per_signal,
                code=a.code,
                audit_limit=a.audit_limit,
                token=os.environ.get("GITHUB_TOKEN") if a.github_token_env else None,
                lang=a.lang,
            )
        if mode == "scout":
            from .workflow import scout

            if a.github_token_env and not os.environ.get("GITHUB_TOKEN"):
                raise ValueError("GITHUB_TOKEN is unset")
            return scout(
                db,
                root,
                a.profile,
                a.out,
                lang=a.lang,
                semantic=a.semantic,
                online=a.audit,
                token=os.environ.get("GITHUB_TOKEN") if a.github_token_env else None,
                catalog=catalog,
                previous=a.previous,
            )
        if mode == "index":
            return build(
                db,
                root / "snapshots",
                set(a.years),
                catalog=catalog,
                additions=a.add,
                archive=not a.no_archives,
            )
        if mode == "coverage":
            result = coverage(db, years=a.years, catalog=catalog)
            export_coverage(result, a.out, lang=a.lang)
            return result["totals"]
        if mode in ("rank", "hybrid"):
            t = Task.read(a.task)
            params = dict(
                limit=a.limit, code=a.code, years=a.years, venues=a.venue, pool=a.pool, works=work_keys
            )
            if mode == "rank":
                result = rank(
                    db,
                    t,
                    lane=a.lane,
                    per_method=a.per_method,
                    include_secondary=a.include_secondary,
                    **params,
                )
            else:
                from .semantic import hybrid

                result = hybrid(
                    db, root, t, a.prompt, threads=a.threads, per_question=a.per_question, **params
                )
            if program_info:
                result["program"] = program_info
            export_search(result, a.out, lang=a.lang)
            return {"examined": result["examined"], "returned": len(result["items"])}
        if mode == "embed":
            from .semantic import embed

            return embed(
                db,
                root,
                fetch=a.fetch_model,
                threads=a.threads,
                years=a.years,
                venues=a.venue,
                code_only=a.linked_only,
            )
        if mode == "topics":
            from .topics import cluster, corpus, export

            seen, rows = corpus(
                db,
                task=Task.read(a.task) if a.task else None,
                limit=a.limit,
                seed=a.seed,
                venues=a.venue,
                years=a.years,
                require_abstract=a.require_abstract,
                works=work_keys,
            )
            result = cluster(
                rows,
                root,
                engine=a.engine,
                features=a.features,
                minimum=a.minimum,
                clusters=a.clusters,
                seed=a.seed,
                threads=a.threads,
                title_only=a.title_only,
            )
            result.update(eligible=seen, years=a.years, venues=a.venue, require_abstract=a.require_abstract)
            if program_info:
                result["program"] = program_info
            export(result, a.out, lang=a.lang)
            return {
                "used": len(rows),
                "eligible": seen,
                "assigned_topics": sum(not x["noise"] for x in result["topics"]),
                "noise": result["noise_count"],
            }
        if mode == "packet":
            return packet(
                db, Task.read(a.task), data(a.papers), a.out, a.limit, include_abstract=a.include_abstract
            )
        if mode in ("find-code", "audit", "trace-code"):
            from .repositories import audit, find_links, github

            if a.github_token_env and not os.environ.get("GITHUB_TOKEN"):
                raise ValueError("GITHUB_TOKEN is unset")
            session = github(os.environ.get("GITHUB_TOKEN") if a.github_token_env else None)
            rows = data(a.papers)["items"]
            # Do not let a supplied report replace bibliographic evidence.
            from .rank import code_options

            fresh = []
            for item in rows:
                row = db.execute(
                    "SELECT * FROM works WHERE work=? AND status IN ('accepted','journal','indexed')",
                    (item["work"],),
                ).fetchone()
                if not row or row["title"] != item["title"]:
                    raise ValueError("Search no longer matches the index")
                fresh.append(dict(row) | {"repositories": code_options(db, row["work"])})
            if mode == "trace-code":
                from .trace import export as save_trace, summary, trace

                if a.linked:
                    from . import linked

                    if a.query or a.repo or a.pages != 1:
                        raise ValueError("Linked mode uses indexed repositories only")
                    prior = [data(path) for path in a.reuse]
                    if a.plan_only:
                        todo = linked.plan(fresh, prior)
                        save_json(a.out / "project-plan.json", todo)
                        return todo["totals"]
                    if any(path.resolve() == (a.out / "trace.json").resolve() for path in a.reuse):
                        raise ValueError("Use a fresh output for inherited evidence")
                    report = linked.collect(
                        fresh,
                        prior,
                        limit=a.limit,
                        session=session,
                        progress=lambda state: save_json(a.out / "trace.json", state),
                    )
                else:
                    if a.reuse or a.plan_only:
                        raise ValueError("Use --linked with --reuse or --plan-only")
                    report = trace(
                        fresh,
                        queries=a.query,
                        repos=a.repo,
                        limit=a.limit,
                        pages=a.pages,
                        session=session,
                        progress=lambda state: save_json(a.out / "trace.json", state),
                    )
                save_trace(report, a.out, lang=a.lang)
                if a.linked:
                    return dict(
                        **summary(report),
                        complete=report["complete"],
                        inherited=report["reuse"]["pinned"],
                        deferred=len(report["reuse"]["deferred"]),
                    )
                return summary(report)
            if mode == "audit":
                slugs = [r["repo"] for x in fresh for r in x["repositories"]]
                result = audit(db, slugs, session=session, max_repos=a.limit, refresh=a.refresh)
                save_json(a.out / "audit.json", result)
                return {"checked": len(result["checked"]), "errors": len(result["failed"])}
            result = find_links(db, fresh, session=session, max_papers=a.limit)
            save_json(a.out / "discovery.json", result)
            return {
                "found": len(result["found"]),
                "searched": result["searched"],
                "errors": len(result["errors"]),
            }
        raise ValueError("Unknown command")
    finally:
        db.close()


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        result = run(args)
    except (ValueError, KeyError, OSError, ImportError) as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if result.get("errors") else 0
