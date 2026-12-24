"""Refreshable metadata snapshots with per-partition receipts and no scheduler."""

from __future__ import annotations

import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import time

from .fetch import checksum, client, save_json


def _partition(dest: Path, query: dict, pages, *, refresh=False) -> Path:
    receipt = dest.with_name(dest.name + ".receipt.json")
    if not refresh and dest.exists() and receipt.exists():
        previous = json.loads(receipt.read_text(encoding="utf8"))
        if previous["query"] == query and previous["sha256"] == checksum(dest):
            return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_name(f".{dest.name}.{os.getpid()}.part")
    n = 0
    seen = set()
    expected = None
    try:
        with gzip.open(partial, "xt", encoding="utf8", compresslevel=4) as out:
            for total, rows in pages:
                if expected is None:
                    expected = total
                if total != expected:
                    raise ValueError(f"Changing result set for {dest.stem}, refresh this partition")
                for row in rows:
                    key = row["DOI"].lower() if "DOI" in row else row["id"]
                    if key in seen:
                        continue
                    seen.add(key)
                    out.write(json.dumps(row, ensure_ascii=False) + "\n")
                    n += 1
        if expected is None or n != expected:
            raise ValueError(f"Incomplete {dest.stem} ({n}/{expected} unique records)")
        partial.replace(dest)
        save_json(
            receipt,
            dict(
                query=query,
                rows=n,
                retrieved=int(time.time()),
                bytes=dest.stat().st_size,
                sha256=checksum(dest),
            ),
        )
    finally:
        partial.unlink(missing_ok=True)
    return dest


def crossref(
    folder: Path,
    issn: str,
    year: int,
    *,
    refresh: bool = False,
    rows: int = 500,
    delay: float = 1.1,
    session=None,
) -> Path:
    """A partition is committed only when distinct DOIs match the advertised count."""
    if not re.fullmatch(r"\d{4}-\d{3}[\dX]", issn) or not 1 <= rows <= 1000:
        raise ValueError("Expected ISSN and 1–1000 rows")
    s = session or client()
    url = f"https://api.crossref.org/journals/{issn}/works"
    query = {
        "filter": f"from-pub-date:{year}-01-01,until-pub-date:{year}-12-31,type:journal-article",
        "select": "title,DOI,container-title,abstract,published,type,URL",
        "rows": rows,
    }

    def pages(params):
        cursor = "*"
        count = 0
        for _ in range(5000):
            time.sleep(max(delay, 1.0))
            r = s.get(url, params={**params, "cursor": cursor}, timeout=(15, 95))
            r.raise_for_status()
            result = r.json()["message"]
            items, total = result["items"], int(result["total-results"])
            yield total, items
            count += len(items)
            if count >= total or not items:
                return
            # Crossref may reuse its opaque cursor across pages.
            cursor = result["next-cursor"]
        raise ValueError("Excessive number of pages")

    def narrow():
        # Retries with non-overlapping date intervals avoid unstable page boundaries.
        from datetime import date, timedelta

        def split(start, stop):
            segment = dict(query)
            segment["filter"] = f"from-pub-date:{start},until-pub-date:{stop},type:journal-article"
            results = pages(segment)
            total, first = next(results)
            if total <= rows or start >= stop:
                merged = first + [entry for _, chunk in results for entry in chunk]
                if len({entry["DOI"].lower() for entry in merged}) != total:
                    raise ValueError("Day-level DOI count mismatch")
                return total, merged
            middle = start + (stop - start) // 2
            left, a = split(start, middle)
            right, b = split(middle + timedelta(days=1), stop)
            if left + right != total:
                raise ValueError("Date partitions differ from source total")
            return total, a + b

        yield split(date(year, 1, 1), date(year, 12, 31))

    path = folder / "crossref" / f"{issn}_{year}.jsonl.gz"
    try:
        return _partition(path, {"url": url, **query}, pages(query), refresh=refresh)
    except ValueError as exc:
        if not str(exc).startswith(("Incomplete ", "Changing result set")):
            raise
        return _partition(path, {"url": url, **query}, narrow(), refresh=True)


def openreview(
    folder: Path, venue_id: str, *, refresh: bool = False, session=None, delay: float = 2.0
) -> Path:
    """Fetch papers assigned to an accepted venue ID, not the blind submission pool."""
    if not re.fullmatch(r"[\w./-]+", venue_id) or ".." in venue_id or not re.search(r"/20\d\d/", venue_id):
        raise ValueError("Supply a venue ID such as ICLR.cc/2025/Conference")
    url = "https://api2.openreview.net/notes"
    s = session or client()
    query = {"content.venueid": venue_id, "limit": 200}

    def pages():
        offset = 0
        for _ in range(2000):
            time.sleep(max(delay, 1.0))
            response = s.get(url, params={**query, "offset": offset}, timeout=(15, 75))
            response.raise_for_status()
            data = response.json()
            notes, total = data["notes"], int(data["count"])
            safe = []
            for note in notes:
                content = note["content"]

                def value(k):
                    item = content.get(k, "")
                    return item.get("value", "") if isinstance(item, dict) else item

                if value("venueid") != venue_id:
                    raise ValueError("Venue ID mismatch")
                safe.append(
                    {
                        "id": note["id"],
                        "title": value("title"),
                        "abstract": value("abstract"),
                        "keywords": value("keywords"),
                        "venue": value("venue"),
                        "venueid": venue_id,
                        "code": value("code"),
                        "forum": note.get("forum", note["id"]),
                    }
                )
            yield total, safe
            offset += len(notes)
            if offset >= total or not notes:
                return
        raise ValueError("Excessive number of pages")

    tag = re.sub(r"\W+", "_", venue_id)[:70] + "_" + hashlib.sha256(venue_id.encode()).hexdigest()[:12]
    return _partition(
        folder / "openreview" / f"{tag}.jsonl.gz", {"url": url, **query}, pages(), refresh=refresh
    )
