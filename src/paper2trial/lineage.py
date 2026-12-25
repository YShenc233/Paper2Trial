"""Read-only map from exact reviewed cards to registered validation trials.

This is a provenance query on saved receipts, not a new source verification.
It neither resolves recorded training paths nor imports or calls the trainer.
"""

from __future__ import annotations

from collections import defaultdict
import json
from pathlib import Path, PurePosixPath
import re

from .fetch import save_json
from .populations import _fields, _name, _unique, read
from .reviewer import check_decisions
from .trials import Plan, digest, review
from .views import cell, h, link, num, table_page


def _portable(value):
    if not isinstance(value, str) or not value or ":" in value or "\\" in value or "\x00" in value:
        raise ValueError("Expected a relative path")
    path = PurePosixPath(value)
    if not path.parts or path.is_absolute() or ".." in path.parts or value != path.as_posix():
        raise ValueError("Expected a canonical path under the inventory root")
    return path


def _local(root, rel, *, directory=False):
    path = root / _portable(rel)
    resolved = path.resolve(strict=True)
    if (
        resolved != path
        or not resolved.is_relative_to(root)
        or not (path.is_dir() if directory else path.is_file())
    ):
        raise ValueError("Use regular inventory entries without symlinks")
    return path


def _array(items):
    if not isinstance(items, list) or not items:
        raise ValueError("Expected a nonempty list")
    return items


def _reviews(root, entries):
    # One evidence packet may have several coherent reviews (e.g. different
    # adapters). A union of their cards could invent a review nobody made.
    bundles = defaultdict(list)
    known = set()
    for item in _array(entries):
        _fields(item, "evidence decisions")
        package = read(_local(root, item["evidence"]))
        decisions = read(_local(root, item["decisions"]))
        accepted = check_decisions(package, decisions)
        fingerprint = digest(decisions)
        if fingerprint in known:
            raise ValueError("Repeated review")
        known.add(fingerprint)
        evidence = {p["work"]: p for p in package["evidence"]}
        by_card = {digest(c): (c, evidence[c["work"]]) for c in accepted}
        bundles[package["input_digest"]].append((fingerprint, by_card))
    return bundles


def _match(definition, bundles, plan):
    methods = definition["entries"]
    if not isinstance(methods, dict) or set(methods) != set(plan.methods):
        raise ValueError("Changed method matrix")
    used = set()
    sources = {}
    for name, entry in methods.items():
        _fields(entry, "role rationale evidence sources")
        role = entry["role"]
        if role not in ("control", "candidate", "negative", "ablation") or (role == "control") != (
            name == plan.control
        ):
            raise ValueError("Invalid control or method role")
        if not isinstance(entry["rationale"], str) or not entry["rationale"].strip():
            raise ValueError("Missing role explanation")
        if not isinstance(entry["sources"], dict) or not entry["sources"]:
            raise ValueError("Missing implementation manifest")
        for rel, sha in entry["sources"].items():
            _portable(rel)
            if (
                not isinstance(sha, str)
                or not re.fullmatch(r"[0-9a-f]{64}", sha)
                or sources.setdefault(rel, sha) != sha
            ):
                raise ValueError("Conflicting or invalid source fingerprint")
        refs = entry["evidence"]
        if not isinstance(refs, list) or (role == "candidate" and not refs):
            raise ValueError("Expected evidence for each candidate")
        seen = set()
        for ref in refs:
            _fields(ref, "work adapter decision card")
            if ref["work"] in seen:
                raise ValueError("Repeated work in method")
            seen.add(ref["work"])
            used.add(ref["card"])
    if not any(e["role"] == "candidate" for e in methods.values()):
        raise ValueError("Missing candidate")
    options = [
        (pin, cards) for pin, cards in bundles.get(definition["evidence"], []) if used <= cards.keys()
    ]
    if not options:
        raise ValueError("No single supplied review covers every registered card")
    for entry in methods.values():
        for ref in entry["evidence"]:
            card = options[0][1][ref["card"]][0]
            if any(card[key] != ref[key] for key in ("work", "adapter", "decision")):
                raise ValueError("Binding disagrees with approved card")
    return sorted(k for k, _ in options), options[0][1]


def _rows(folder, name, pin):
    if (folder / ".writing").exists():
        raise ValueError("Active writer, take another snapshot later")
    file = folder / name
    if not file.exists() and not file.is_symlink():
        return []
    with _local(folder, name).open(encoding="utf8") as f:
        rows = [json.loads(line, object_pairs_hook=_unique) for line in f]
    if any(not isinstance(r, dict) or r.get("binding") != pin for r in rows):
        raise ValueError("Observation refers to another binding")
    return rows


def _trial(folder, name, bundles, cards):
    receipt = read(_local(folder, "binding.json"))
    _fields(receipt, "pin definition")
    spec = receipt["definition"]
    _fields(spec, "schema plan evidence entries")
    if type(spec["schema"]) is not int or spec["schema"] != 1 or digest(spec) != receipt["pin"]:
        raise ValueError("Changed binding")
    plan = Plan(**spec["plan"])
    if digest(read(_local(folder, "plan.json"))) != digest(spec["plan"]):
        raise ValueError("Plan file disagrees with receipt")
    matches, index = _match(spec, bundles, plan)
    records = _rows(folder, "records.jsonl", receipt["pin"])
    interruptions = _rows(folder, "interruptions.jsonl", receipt["pin"])
    for job in interruptions:
        if (
            job.get("split") != "valid"
            or job.get("plan") != plan.pin
            or job.get("budget_id") != plan.budget_id
        ):
            raise ValueError("Invalid interruption metadata")
        if (
            job.get("case") not in plan.cases
            or job.get("method") not in plan.methods
            or type(job.get("seed")) is not int
            or job.get("seed") not in plan.seeds
        ):
            raise ValueError("Unknown interrupted job")
    if (folder / ".writing").exists():
        raise ValueError("Active writer, take another snapshot later")
    # Never use a possibly stale review.json, and never average decisions over
    # distinct seeds, protocols, variants, or repeated observations here.
    report = review(plan, records)
    failures = len(report["failures"])
    missing = len(report["missing"])
    state = (
        "failed" if failures else ("registered" if not records else "partial" if missing else "complete")
    )
    outcomes = {m["method"]: m for m in report["methods"]}
    rows = []
    for method in plan.methods:
        entry = spec["entries"][method]
        refs = []
        for ref in entry["evidence"]:
            key = ref["card"]
            card, paper = index[key]
            # The same card may be reviewed against different metadata snapshots.
            identity = digest([spec["evidence"], key])
            cards[identity] = dict(
                work=card["work"],
                card=key,
                packet=spec["evidence"],
                title=paper.get("title") or card["work"],
                year=paper.get("year"),
                venue=paper.get("venue"),
                decision=card["decision"],
                adapter=card["adapter"],
                mechanism=card["transfer_mechanism"],
                counterexample=card["counterexample"],
                cheap_control=card["cheap_control"],
                matched_ablation=card["matched_ablation"],
                falsifier=card["falsifier"],
                requires=card["required_observations"],
                references=card["source_line_references"],
                repo=card.get("repo"),
                revision=card.get("revision"),
                license_review=card.get("license_review"),
            )
            refs.append(identity)
        score = outcomes.get(method)
        diagnostic = method in plan.diagnostic_only
        role = entry["role"]
        if role == "control":
            decision = "reference"
        elif state != "complete" or score["decision"] == "incomplete":
            decision = "incomplete"
        elif role != "candidate" or diagnostic:
            decision = "diagnostic"
        else:
            decision = score["decision"]
        rows.append(
            dict(
                method=method,
                role=role,
                diagnostic=diagnostic,
                decision=decision,
                rationale=entry["rationale"],
                cards=refs,
                source_manifest=digest(entry["sources"]),
                pairs=score["completed"] if score else None,
                wins=score["wins"] if score else None,
                null_wins=score["null_wins"] if score else None,
                median_gain=score["median_gain"] if score and decision != "incomplete" else None,
                reasons=score["reasons"] if score else [],
            )
        )
    return dict(
        id=name,
        binding=receipt["pin"],
        packet=spec["evidence"],
        consistent_reviews=matches,
        plan=plan.pin,
        stage=plan.stage,
        control=plan.control,
        primary=plan.primary,
        direction=plan.directions[plan.primary],
        question=plan.question,
        falsifier=plan.falsifier,
        cases=len(plan.cases),
        seeds=list(plan.seeds),
        state=state,
        received=report["received"],
        expected=report["expected"],
        missing=missing,
        interruptions=len(interruptions),
        interruption_pin=digest(interruptions),
        failures=failures,
        observations=digest(records),
        methods=rows,
    )


def build(inventory: dict, root: Path):
    """Join only the listed local snapshots. Reject accidental double counting."""
    root = root.resolve(strict=True)
    _fields(inventory, "schema reviews runs")
    if type(inventory["schema"]) is not int or inventory["schema"] != 1:
        raise ValueError("Unsupported lineage inventory")
    trials, cards, seen = {}, {}, set()
    try:
        bundles = _reviews(root, inventory["reviews"])
        for item in _array(inventory["runs"]):
            _fields(item, "id folder superseded_by" if "superseded_by" in item else "id folder")
            label = _name(item["id"])
            if label in trials:
                raise ValueError("Duplicate run identifier")
            folder = _local(root, item["folder"], directory=True)
            run = _trial(folder, label, bundles, cards)
            if run["binding"] in seen:
                raise ValueError("Duplicate bound experiment")
            seen.add(run["binding"])
            run["superseded_by"] = _name(item["superseded_by"]) if "superseded_by" in item else None
            if run["superseded_by"] is not None:
                for row in run["methods"]:
                    row["archived_decision"] = row["decision"]
                    row["decision"] = "superseded"
            trials[label] = run
        for label in trials:
            visited = set()
            while label is not None:
                if label not in trials or label in visited:
                    raise ValueError("Missing or circular replacement")
                visited.add(label)
                label = trials[label]["superseded_by"]
    except (TypeError, AttributeError, KeyError, IndexError) as exc:
        raise ValueError("Malformed review or experiment record") from exc
    return _assemble(trials, cards)


def _assemble(trials, cards):
    works = defaultdict(list)
    for name, t in sorted(trials.items()):
        for row in t["methods"]:
            for key in row["cards"]:
                works[cards[key]["work"]].append(dict(run=name, method=row["method"], card=key))
    summary = dict(
        works=len(works),
        cards=len({c["card"] for c in cards.values()}),
        runs=len(trials),
        interruptions=sum(r["interruptions"] for r in trials.values()),
        superseded=sum(v["superseded_by"] is not None for v in trials.values()),
        complete=sum(v["state"] == "complete" for v in trials.values()),
        registered=sum(v["state"] == "registered" for v in trials.values()),
        partial=sum(v["state"] == "partial" for v in trials.values()),
        failed=sum(v["state"] == "failed" for v in trials.values()),
        received=sum(v["received"] for v in trials.values()),
        expected=sum(v["expected"] for v in trials.values()),
    )
    record = dict(
        schema=1,
        scope="validation receipts only",
        summary=summary,
        works=dict(sorted(works.items())),
        cards=dict(sorted(cards.items())),
        runs=dict(sorted(trials.items())),
    )
    return dict(**record, pin=digest(record))


def _entry(card):
    title = card["title"]
    references = card["references"]
    source = link(references[0], title) if references else h(title)
    repo = card.get("repo")
    rev = card.get("revision")
    if (
        isinstance(repo, str)
        and isinstance(rev, str)
        and re.fullmatch(r"[\w.-]+/[\w.-]+", repo)
        and re.fullmatch(r"[a-f0-9]{40}", rev)
    ):
        source += "<br>" + link(f"https://github.com/{repo}/tree/{rev}", repo + " · " + rev[:9])
    return source + "<br><small>" + h(card["adapter"]) + "</small>"


def export(result, folder: Path, lang="en"):
    """Write an offline index. Source material stays in the caller's archive."""
    if result.get("pin") != digest({k: v for k, v in result.items() if k != "pin"}):
        raise ValueError("Changed lineage result")
    zh = lang == "zh"
    names = dict(
        registered="未收录观测",
        superseded="已替换",
        partial="未收齐",
        failed="有失败或停止",
        complete="已收齐",
        replicate="初筛通过，需复核",
        hold="暂缓",
        diagnostic="仅诊断",
        incomplete="未齐",
        reference="参照",
        control="对照",
        negative="负对照",
        candidate="候选",
        ablation="消融",
    )

    def show(word):
        return names.get(word, word) if zh else word

    stats = result["summary"]
    labels = (
        ["论文", "审阅卡", "协议", "已收齐", "失败或停止", "标记替换"]
        if zh
        else ["Papers", "Cards", "Runs", "Complete", "Failed or stopped", "Superseded"]
    )
    columns = (
        [
            "协议",
            "问题与参照",
            "方法",
            "中断次数",
            "依据与适配",
            "矩阵记录",
            "结果",
            "配对胜数",
            "胜空模型",
            "主指标",
            "中位改善 %",
            "限制",
        ]
        if zh
        else [
            "Run",
            "Question and control",
            "Method",
            "Interruptions",
            "Sources and adapters",
            "Records",
            "Screen",
            "Paired wins",
            "Null wins",
            "Metric",
            "Median gain %",
            "Limits",
        ]
    )
    body = []
    used = defaultdict(lambda: defaultdict(set))
    for uid, t in result["runs"].items():
        for row in t["methods"]:
            role = row["role"]
            if role == "candidate" and row["diagnostic"]:
                role = "diagnostic"
            for c in row["cards"]:
                used[c][role].add(uid)
            if role != "candidate":
                continue
            cites = "<hr>".join(_entry(result["cards"][c]) for c in row["cards"])
            got = f"{t['received']}/{t['expected']}"
            wins = None if row["pairs"] is None else f"{row['wins']}/{t['cases']}"
            replacement = t["superseded_by"]
            decision = row["decision"]
            body.append(
                [
                    cell(uid + " → " + replacement if replacement else uid),
                    cell(h(t["question"]) + "<br><small>" + h(t["control"]) + "</small>", safe=True),
                    cell(row["method"]),
                    num(t["interruptions"]),
                    cell(cites or "—", safe=True),
                    cell(got + " · " + show(t["state"])),
                    cell(show(decision)),
                    cell(wins if wins and decision not in ("incomplete", "superseded") else "—"),
                    cell(
                        f"{row['null_wins']}/{t['cases']}"
                        if row["null_wins"] is not None and decision not in ("incomplete", "superseded")
                        else "—"
                    ),
                    cell(t["primary"]),
                    num(None if replacement else row["median_gain"], 3, signed=True),
                    cell(" · ".join(row["reasons"]) or "—"),
                ]
            )
    title = "从论文到实验" if zh else "From papers to trials"
    subtitle = (
        "一行一项非诊断候选，可能参考多篇论文。同一协议的记录数会重复显示。所有角色见论文页。"
        "结果只重算登记的验证指标，复核提示不替代研究者的完整判断。"
        if zh
        else "Search papers, repositories, methods or runs. Each row is a non-diagnostic candidate. Other roles appear on the papers page. Record counts repeat across a run. Recomputed validation screens still require a scientific review."
    )
    note = (
        "仅核对已存的绑定、审阅与记录。未重新读取训练源码。不能将组合方法的表现归因于其中某篇论文，也不可把多个协议视作独立样本。"
        if zh
        else "Receipt audit only. Current training files were not checked. A trial cannot attribute a composite outcome to a single paper. Runs can share observations."
    )
    numbers = list(
        zip(labels, [stats[k] for k in ("works", "cards", "runs", "complete", "failed", "superseded")])
    )
    page = table_page(
        title,
        subtitle,
        numbers,
        columns,
        body,
        lang=lang,
        footer=note + " " + result["pin"],
    )
    sources = []
    for key, card in sorted(result["cards"].items(), key=lambda kv: (str(kv[1]["title"]), kv[0])):
        roles = used[key]

        def show_ids(category):
            return cell(", ".join(sorted(roles[category])) or "—")

        details = "<br>".join(
            h(show(role)) + " · " + h(", ".join(sorted(roles[role])))
            for role in ("control", "negative", "diagnostic", "ablation")
            if roles[role]
        )
        cites = "<br>".join(
            link(url, ("材料 " if zh else "Ref ") + str(i + 1)) for i, url in enumerate(card["references"])
        )
        sources.append(
            [
                cell(_entry(card), safe=True),
                cell(" · ".join(str(x) for x in [card["venue"], card["year"]] if x is not None) or "—"),
                cell(card["mechanism"]),
                show_ids("candidate"),
                cell(details or "—", safe=True),
                cell(card["cheap_control"]),
                cell(card["counterexample"]),
                cell(card["falsifier"]),
                cell(cites + "<br><small>" + h(card["card"][:14]) + "</small>", safe=True),
            ]
        )
    title2 = "论文与实验角色" if zh else "Papers and registered roles"
    subtitle2 = (
        "每行对应一份证据包中的一张已核对审阅卡。候选、对照与诊断分列。登记本身不代表已经运行或成功。"
        if zh
        else "One row per packet and approved card. The same study can cite a paper in several roles. Registration alone says nothing about execution or success."
    )
    heads = (
        [
            "论文与适配",
            "来源",
            "借鉴机制",
            "候选协议",
            "其他角色",
            "简易对照",
            "反例",
            "否定条件",
            "核对依据",
        ]
        if zh
        else [
            "Paper and adapter",
            "Venue",
            "Mechanism",
            "Candidate runs",
            "Other roles",
            "Cheap control",
            "Counterexample",
            "Falsifier",
            "References",
        ]
    )
    second = table_page(
        title2, subtitle2, numbers, heads, sources, lang=lang, footer=note + " " + result["pin"]
    )

    def nav(page, file, label):
        return page.replace("</header>", f'<p><a href="{file}">{label} →</a></p></header>', 1)

    page = nav(page, "lineage-papers.html", title2)
    second = nav(second, "lineage.html", title)
    folder.mkdir(parents=True, exist_ok=True)
    if any(folder.iterdir()):
        raise ValueError("Use an empty output folder")
    save_json(folder / "lineage.json", result)
    (folder / "lineage.html").write_text(page, encoding="utf8")
    (folder / "lineage-papers.html").write_text(second, encoding="utf8")
