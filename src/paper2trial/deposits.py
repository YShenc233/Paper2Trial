"""Find registered software even when the authors never used GitHub.

Only explicit live searches send a public title or paper DOI to DataCite.
Never follow a returned URL. Optional Zenodo reads stop at file metadata.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import closing
from hashlib import sha256
import json
import re
import sqlite3
import time

import requests

from . import fetch, notices
from .sources import norm
from .trials import digest
from .views import cell, link, table_page

API = "https://api.datacite.org/dois"
ZENODO = "https://zenodo.org/api/records/"
VERSION = re.compile(r"10[.]5281/zenodo[.]([1-9][0-9]{0,15})")
DOI = re.compile(r"10[.][0-9]{4,9}/[a-z0-9._()/;-]{1,180}")
PREFIX = ("code for ", "software for ", "replication code for ", "source code for ", "implementation of ")
PRIMARY = {"IsSupplementTo", "IsDocumentedBy"}
PAGE = 25


def _field(value):
    if not isinstance(value, str) or len(value) > 2048:
        raise ValueError("Invalid registry field")
    return " ".join(value.split())


def plan(db, ranked, register=None):
    if (
        not isinstance(ranked, dict)
        or not isinstance(ranked.get("items"), list)
        or not 1 <= len(ranked["items"]) <= 20
    ):
        raise ValueError("Choose 1 to 20 papers for an archive search")
    papers = []
    for data in notices.select(db, ranked):
        row = dict(data)
        title = norm(row["title"])
        doi = notices.canon(row["doi"])
        reason = notices.title_signal(row["title"])
        if register is not None:
            group, *_ = notices.classify(row["title"], doi, register, row["doi_count"] > 1)
            if group in {"hold", "review"}:
                reason = group
        if row["doi_count"] > 1:
            reason = "multiple_dois"
        queries = []
        if not reason:
            if 25 <= len(title) <= 400 and len(title.split()) >= 4:
                queries.append(f'titles.title:"{title}"')
            if DOI.fullmatch(doi):
                queries.append(f'relatedIdentifiers.relatedIdentifier:"{doi}"')
        papers.append(
            dict(
                work=row["work"],
                title=row["title"],
                venue=row["venue"],
                year=row["year"],
                doi=doi,
                queries=queries,
                skip=reason or ("" if queries else "no_specific_key"),
            )
        )
    return dict(papers=papers, register=register.metadata["sha256"] if register else None)


def _record(item):
    attr = item["attributes"]
    key = notices.canon(item["id"])
    if (
        item["type"] != "dois"
        or not DOI.fullmatch(key)
        or attr["state"] != "findable"
        or attr["types"]["resourceTypeGeneral"] != "Software"
        or notices.canon(attr["doi"]) != key
    ):
        raise ValueError("Unexpected software registration")
    titles = sorted({_field(t["title"]) for t in attr["titles"] if t.get("title")})
    if not titles or not all(norm(x) for x in titles):
        raise ValueError("No title for software")
    edges = set()
    for r in attr.get("relatedIdentifiers", []):
        if r["relatedIdentifierType"] == "DOI":
            target = notices.canon(r["relatedIdentifier"])
            if target and target != key:
                edges.add((_field(r["relationType"]), target))
    rights = {
        _field(x.get("rightsIdentifier") or x.get("rights") or "") for x in attr.get("rightsList", [])
    }
    return dict(
        doi=key,
        titles=titles,
        relations=[list(x) for x in sorted(edges)],
        rights=sorted(rights - {""}),
        version=_field(attr.get("version") or ""),
    )


def _get(client, url, params):
    time.sleep(1.1)
    with client.get(url, params=params, stream=True, timeout=(10, 35), allow_redirects=False) as resp:
        resp.raise_for_status()
        if resp.status_code != 200:
            raise ValueError("Unexpected service response")
        b = bytearray()
        for part in resp.iter_content(65536):
            if len(b) + len(part) > 4_000_000:
                raise ValueError("Oversize metadata")
            b.extend(part)
        return json.loads(b), sha256(b).hexdigest()


def lookup(client, q):
    body, pin = _get(
        client, API, {"query": q, "resource-type-id": "software", "page[size]": PAGE, "page[number]": 1}
    )
    items = body["data"]
    total = body["meta"]["total"]
    if type(total) is not int or total < 0 or not isinstance(items, list) or len(items) != min(PAGE, total):
        raise ValueError("Incomplete registry page")
    records = [_record(x) for x in items]
    if len({r["doi"] for r in records}) != len(records):
        raise ValueError("Repeated software DOI")
    return dict(
        status="truncated" if total > len(records) else "ok", total=total, sha256=pin, records=records
    )


def inventory(client, record):
    doi = record["doi"]
    found = VERSION.fullmatch(doi)
    if not found:
        raise ValueError("Only fixed Zenodo record numbers have a file adapter")
    key = found[1]
    obj, pin = _get(client, ZENODO + key, None)
    meta = obj["metadata"]
    if (
        str(obj["id"]) != key
        or notices.canon(obj["doi"]) != doi
        or meta["resource_type"]["type"] != "software"
        or norm(meta["title"]) not in {norm(s) for s in record["titles"]}
    ):
        raise ValueError("Mismatched archive version or title")
    parents = {y for x, y in record["relations"] if x == "IsVersionOf" and VERSION.fullmatch(y)}
    if parents and parents != {notices.canon(obj.get("conceptdoi"))}:
        raise ValueError("Mismatched concept record")
    out = dict(
        sha256=pin,
        access=_field(meta["access_right"]),
        license=_field((meta.get("license") or {}).get("id", "")),
        files=[],
    )
    if out["access"] != "open":
        return out
    seen = set()
    if not isinstance(obj.get("files"), list) or len(obj["files"]) > 1000:
        raise ValueError("Unexpected archive manifest")
    for f in obj["files"]:
        name = f["key"]
        size = f["size"]
        if (
            type(size) is not int
            or size < 0
            or not isinstance(name, str)
            or not name
            or len(name) > 512
            or re.search(r"[\x00-\x1f\\]", name)
            or any(q in ("", ".", "..") for q in name.split("/"))
            or name in seen
            or not re.fullmatch(r"(?:md5:[0-9a-f]{32}|sha256:[0-9a-f]{64})", f["checksum"])
        ):
            raise ValueError("Invalid file record")
        seen.add(name)
        out["files"].append(dict(name=name, bytes=size, checksum=f["checksum"]))
    return out


def pair(paper, record):
    evidence = set()
    target = norm(paper["title"])
    if 25 <= len(target) <= 400 and len(target.split()) >= 4:
        for label in map(norm, record["titles"]):
            if label == target:
                evidence.add("exact_title")
            if any(label == prefix + target for prefix in PREFIX):
                evidence.add("software_title")
    if paper["doi"]:
        for relation, other in record["relations"]:
            if other == paper["doi"] and relation in PRIMARY | {"References", "Cites", "IsDerivedFrom"}:
                evidence.add(relation)
    return sorted(evidence)


def resolve(papers, lookups):
    """Do not attach a parent, a reference or a conflicting record as an implementation."""
    records = {}
    conflict = set()
    parents = set()
    for result in lookups.values():
        for r in result.get("records", []):
            doi = r["doi"]
            if records.setdefault(doi, r) != r:
                conflict.add(doi)
            for relation, key in r["relations"]:
                if relation == "HasVersion":
                    parents.add(doi)
                if relation == "IsVersionOf":
                    parents.add(key)
    found = []
    for doi, r in sorted(records.items()):
        claims = {}
        links = {}
        for p in papers:
            if p["skip"]:
                continue
            evidence = pair(p, r)
            if not evidence:
                continue
            links[p["work"]] = evidence
            if set(evidence) & (PRIMARY | {"exact_title", "software_title"}):
                claims[p["work"]] = evidence
        for work, signals in links.items():
            if doi in conflict or len(claims) > 1:
                state = "ambiguous"
            elif doi in parents:
                state = "concept"
            elif work not in claims:
                state = "mention"
            elif set(signals) & PRIMARY:
                state = "linked"
            else:
                state = "title"
            found.append(dict(work=work, artifact=doi, evidence=signals, state=state))
    return found, records


def _attempt(function, *args):
    try:
        return function(*args)
    except (
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        OverflowError,
        OSError,
        requests.RequestException,
    ) as exc:
        return {"status": "failed", "error": type(exc).__name__}


def collect(prepared, client=None, *, files=False):
    if files and client is None:
        raise ValueError("Use --online with --inventory")
    papers = prepared["papers"]
    queries = sorted({q for p in papers for q in p["queries"]})
    live = client is not None
    lookups = {q: _attempt(lookup, client, q) for q in queries} if live else {}
    hits, records = resolve(papers, lookups)
    checked = {}
    if files:
        keys = sorted(
            {
                x["artifact"]
                for x in hits
                if x["state"] in ("title", "linked") and VERSION.fullmatch(x["artifact"])
            }
        )
        for key in keys:
            checked[key] = (
                _attempt(inventory, client, records[key]) if len(checked) < 20 else {"status": "deferred"}
            )
    leads = [x for x in hits if x["state"] in ("title", "linked")]
    errors = sum(x.get("status") == "failed" for x in [*lookups.values(), *checked.values()])
    counts = dict(
        papers=len(papers),
        skipped=sum(bool(p["skip"]) for p in papers),
        planned=len(queries),
        requested=len(lookups),
        truncated=sum(v["status"] == "truncated" for v in lookups.values()),
        errors=errors,
        leads=len(leads),
        with_leads=len({x["work"] for x in leads}),
        concepts=len({x["artifact"] for x in hits if x["state"] == "concept"}),
        inventories=sum("files" in x for x in checked.values()),
        deferred=sum(x.get("status") == "deferred" for x in checked.values()),
    )
    result = dict(
        schema=1,
        plan=prepared,
        online=live,
        inventory_requested=files,
        queries=lookups,
        matches=hits,
        inventories=checked,
        summary=counts,
        observed=int(time.time()) if live else None,
    )
    result["pin"] = digest(result)
    return result


def export(report, out, lang="en"):
    zh = lang == "zh"
    papers = report["plan"]["papers"]
    summary = report["summary"]
    lookup = report["queries"]
    pairs, records = resolve(papers, lookup)
    lines = []
    grouped = defaultdict(list)
    for p in pairs:
        grouped[p["work"]].append(p)
    labels = {
        "concept": "版本总入口",
        "linked": "论文 DOI 关系",
        "title": "题名线索",
        "mention": "仅提及",
        "ambiguous": "冲突",
    }
    for p in papers:
        statuses = Counter(lookup.get(q, {}).get("status", "planned") for q in p["queries"])
        status = p["skip"] or ", ".join(f"{k} × {v}" for k, v in sorted(statuses.items()))
        for match in grouped[p["work"]] or [None]:
            code, signal, rights, files = "—", "—", "—", "—"
            if match:
                mark = match["state"]
                signal = (labels[mark] if zh else mark) + " · " + ", ".join(match["evidence"])
                key = match["artifact"]
                r = records[key]
                code = link("https://doi.org/" + key, key + (" · " + r["version"] if r["version"] else ""))
                rights = ", ".join(r["rights"]) or "—"
                detail = report["inventories"].get(key)
                if detail:
                    files = detail.get("status") or (detail["access"] + " · " + str(len(detail["files"])))
            lines.append(
                [
                    cell(p["title"]),
                    cell(status),
                    cell(signal),
                    cell(code, safe=True),
                    cell(rights),
                    cell(files),
                ]
            )
    intro = (
        "只发送索引中的公开题名或 DOI。版本总入口不重复计数。只核对元数据。许可声明、文件清单均需进一步验证。"
        if zh
        else "Only public titles or DOIs from the index go to DataCite. Concept records stay separate. Verify the source and license before use."
    )
    if not report["online"]:
        intro = ("仅预览，尚未联网。" if zh else "Preview. No requests sent. ") + intro
    page = table_page(
        "软件归档与版本" if zh else "Archived software and versions",
        intro,
        list(
            zip(
                (
                    ["论文", "有线索", "软件线索", "查询失败", "截断"]
                    if zh
                    else ["Papers", "Papers with leads", "Leads", "Errors", "Truncated"]
                ),
                [summary[x] for x in ("papers", "with_leads", "leads", "errors", "truncated")],
            )
        ),
        (
            ["论文", "检索", "匹配依据", "软件 DOI", "声明许可", "文件目录"]
            if zh
            else ["Paper", "Lookup", "Evidence", "Software DOI", "Declared license", "Files"]
        ),
        lines,
        lang=lang,
        footer=report["pin"],
    )
    out.mkdir(exist_ok=True, parents=True)
    fetch.save_json(out / "deposits.json", report)
    (out / "deposits.html").write_text(page, encoding="utf8")


def run(database, ranked, watch, out, lang, *, online=False, files=False):
    if any((out / ("deposits." + ext)).exists() for ext in ("html", "json")):
        raise ValueError("Use a fresh report folder")
    register = notices.read_register(watch) if watch else None
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        prepared = plan(db, ranked, register)
    if online:
        with fetch.client() as client:
            report = collect(prepared, client, files=files)
    else:
        report = collect(prepared, files=files)
    export(report, out, lang)
    return dict(pin=report["pin"], **report["summary"])
