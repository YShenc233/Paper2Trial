"""Bounded, streaming downloads into a local cache. Never unpack or execute code."""

from __future__ import annotations

from . import __version__

import hashlib
import json
import os
from pathlib import Path
import re
import time
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

if TYPE_CHECKING:
    import requests


def client() -> requests.Session:
    # Reading or exporting a local report never needs the network stack.
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry

    session = requests.Session()
    session.headers.update({"User-Agent": f"Paper2Trial/{__version__} (bibliographic research)"})
    retries = Retry(
        total=3,
        backoff_factor=1,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=frozenset(["GET", "HEAD"]),
        respect_retry_after_header=True,
    )
    session.mount("https://", HTTPAdapter(max_retries=retries))
    return session


def checksum(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def save_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        partial.write_text(
            json.dumps(payload, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf8"
        )
        # A short-lived reader can hold the destination open on Windows.
        # Reuse the finished temporary file and never unlink the prior record.
        for delay in (0, 0.025, 0.05, 0.1, 0.2):
            if delay:
                time.sleep(delay)
            try:
                partial.replace(path)
                break
            except PermissionError:
                if delay == 0.2:
                    raise
    finally:
        partial.unlink(missing_ok=True)


def download(
    url: str,
    dest: Path,
    *,
    expected: str | None = None,
    max_bytes: int = 2_000_000_000,
    magic: bytes = b"",
    refresh: bool = False,
    session: requests.Session | None = None,
    validate=None,
) -> Path:
    """Cache by URL and digest, rejecting HTML, redirects to HTTP and short transfers."""
    if urlsplit(url).scheme != "https" or urlsplit(url).username or urlsplit(url).query:
        raise ValueError("Cache only public HTTPS URLs without credentials or query strings")
    dest.parent.mkdir(parents=True, exist_ok=True)
    receipt = dest.with_name(dest.name + ".receipt.json")
    if dest.exists() and receipt.exists() and not refresh:
        r = json.loads(receipt.read_text(encoding="utf8"))
        if (
            url == r["url"]
            and r["sha256"] == (expected or r["sha256"])
            and dest.stat().st_size == r["bytes"]
            and checksum(dest) == r["sha256"]
        ):
            return dest
    session = session or client()
    temp = dest.with_name(f".{dest.name}.{os.getpid()}.part")
    try:
        with session.get(
            url, stream=True, timeout=(15, 100), headers={"Accept-Encoding": "identity"}
        ) as response:
            response.raise_for_status()
            if response.status_code != 200 or urlsplit(response.url).scheme != "https":
                raise ValueError("Unexpected response, refusing partial data")
            size = int(response.headers.get("Content-Length", 0))
            if size > max_bytes:
                raise ValueError("Remote file exceeds limit")
            hasher = hashlib.sha256()
            total = 0
            with temp.open("xb") as f:
                for chunk in response.iter_content(1024 * 512):
                    if not total and (not chunk.startswith(magic) or chunk.lstrip().startswith(b"<")):
                        raise ValueError("Unexpected file format (HTML or wrong content type)")
                    total += len(chunk)
                    if total > max_bytes:
                        raise ValueError("Download exceeds configured limit")
                    hasher.update(chunk)
                    f.write(chunk)
            if not total or (size and not response.headers.get("Content-Encoding") and total != size):
                raise ValueError("Incomplete download")
            sha = hasher.hexdigest()
            if expected and sha != expected:
                raise ValueError("Digest differs from source manifest")
            if validate is not None:
                validate(temp)
            temp.replace(dest)
            save_json(
                receipt,
                {
                    "url": url,
                    "sha256": sha,
                    "bytes": total,
                    "last_modified": response.headers.get("Last-Modified"),
                },
            )
            return dest
    finally:
        temp.unlink(missing_ok=True)


def dblp_snapshot(folder: Path, release: str) -> Path:
    if not re.fullmatch(r"20\d\d-(?:0[1-9]|1[0-2])-01", release):
        raise ValueError("Use the first day of a release month, YYYY-MM-01")
    name = f"dblp-{release}.xml.gz"
    return download("https://dblp.org/xml/release/" + name, folder / name, magic=b"\x1f\x8b")


def pwc_snapshot(folder: Path) -> Path:
    origin = "https://huggingface.co/datasets/pwc-archive/links-between-paper-and-code"
    revision = "56cc5c1938678c33dedebf5f74fc4e62e2c35381"
    return download(
        f"{origin}/resolve/{revision}/data/train-00000-of-00001.parquet",
        folder / "pwc-links-2025.parquet",
        magic=b"PAR1",
    )


def copilot_snapshot(
    folder: Path, slug: str, year: int, revision: str = "main", refresh: bool = False
) -> Path:
    """Follow the Git LFS pointer and verify the content digest."""
    if not re.fullmatch(r"[a-z0-9_]+", slug) or not re.fullmatch(r"main|[0-9a-f]{40}", revision):
        raise ValueError("Invalid Paper Copilot identifier")
    ref = f"papercopilot/paperlists/{revision}/{slug}/{slug}{int(year)}.json"
    dest = folder / "paperlists" / f"{slug}{int(year)}.json"
    session = client()
    raw = "https://raw.githubusercontent.com/" + ref
    with session.get(raw, stream=True, timeout=30) as response:
        response.raise_for_status()
        head = next(response.iter_content(512), b"")
    if head.startswith(b"version https://git-lfs.github.com/spec/v1"):
        oid = re.search(rb"oid sha256:([a-f0-9]{64})", head)
        if not oid:
            raise ValueError("Missing LFS digest")
        return download(
            "https://media.githubusercontent.com/media/" + ref,
            dest,
            expected=oid.group(1).decode(),
            session=session,
            refresh=refresh,
        )
    return download(raw, dest, session=session, refresh=refresh)


GRAPH_REVISION = "d5d0fe2b5ac41eba4a3c7a5ecc11f075a337868f"
GRAPH_FILES = {
    "paper_repositories.parquet": "677184d50fba7b00dc255cd0f8c2f79a3880ac717f269b433e8e93339917e2fb",
    "repositories.parquet": "84d05b721a5cff744a257ef2a073b867c0a7da223a01c04dcfbb89ddfd9681a3",
    "papers.parquet": "9e422ef13709d50aa5494290213f513b227e24d48ee5ae9a8885a1850afb4ed4",
}


def graph_snapshot(folder: Path):
    origin = "https://huggingface.co/datasets/codeofpaper/paper-code-graph"
    return [
        download(
            f"{origin}/resolve/{GRAPH_REVISION}/{name}",
            folder / "codegraph" / name,
            expected=digest,
            magic=b"PAR1",
        )
        for name, digest in GRAPH_FILES.items()
    ]
