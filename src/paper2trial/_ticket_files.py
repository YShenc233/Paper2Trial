"""Local checks for a ticket's small, first-party source and report files.

No project modules are loaded and no bytecode is written. This
operates in a trusted, quiescent workspace, not as a sandbox for third-party code.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import stat
import warnings

_FILE_LIMIT = 8 * 1024 * 1024
_BATCH_LIMIT = 32 * 1024 * 1024


def _unique(items):
    answer = {}
    for key, value in items:
        if key in answer:
            raise ValueError("duplicate JSON key")
        answer[key] = value
    return answer


def _finite(token):
    x = float(token)
    if not math.isfinite(x):
        raise ValueError("non-finite JSON number")
    return x


def _check(path, raw):
    suffix = Path(path).suffix.lower()
    if not raw.strip():
        raise ValueError(f"empty evidence file: {path}")
    if suffix in (".py", ".pyi"):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)
                compile(raw, path, "exec", dont_inherit=True, optimize=0)
        except (SyntaxError, ValueError, OverflowError, RecursionError) as exc:
            number = getattr(exc, "lineno", None)
            line = f", line {number}" if number is not None else ""
            raise ValueError(f"invalid Python: {path}{line}") from None
    if suffix in (".json", ".jsonl", ".md", ".txt"):
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ValueError(f"invalid UTF-8: {path}") from None
        if not text.strip():
            raise ValueError(f"empty text: {path}")
        if suffix in (".json", ".jsonl"):
            parts = [text] if suffix == ".json" else text.split("\n")
            if parts and parts[-1] == "":
                parts.pop()
            for i, part in enumerate(parts, 1):
                try:
                    json.loads(part, object_pairs_hook=_unique, parse_float=_finite, parse_constant=_finite)
                except (ValueError, RecursionError) as exc:
                    number = i if suffix == ".jsonl" else getattr(exc, "lineno", None)
                    line = f", line {number}" if number is not None else ""
                    raise ValueError(f"invalid JSON: {path}{line}") from None


def _identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _file(root, name):
    """Caller has already applied the ticket path grammar."""
    if "\\" in name or ":" in name or any(p in ("", ".", "..") for p in name.split("/")):
        raise ValueError("invalid evidence path")
    leaf = root
    for part in name.split("/"):
        leaf = leaf / part
        info = leaf.lstat()
        if (
            stat.S_ISLNK(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError(f"linked evidence path: {name}")
    if not stat.S_ISREG(info.st_mode) or leaf.resolve(strict=True) != leaf:
        raise ValueError(f"expected a regular evidence file: {name}")
    return leaf, _identity(info)


def _checked_snapshot(root: Path, names: list[str]) -> str:
    """Hash a validated ticket path list with the same bytes used for checks."""
    root = Path(root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("evidence root must be a directory")
    total = 0
    digest = hashlib.sha256()
    seen = {}
    for name in sorted(names):
        try:
            leaf, before = _file(root, name)
            size = before[2]
            if size > _FILE_LIMIT or total + size > _BATCH_LIMIT:
                raise ValueError(f"evidence exceeds file or batch limit: {name}")
            with leaf.open("rb") as fh:
                raw = fh.read(size + 1)
            if len(raw) != size or _file(root, name)[1] != before:
                raise ValueError(f"changed during read: {name}")
        except OSError:
            raise ValueError(f"missing or unreadable evidence: {name}") from None
        _check(name, raw)
        total += size
        item = [name, hashlib.sha256(raw).hexdigest()]
        digest.update(json.dumps(item, ensure_ascii=False).encode("utf-8"))
        seen[name] = before
    for name, before in seen.items():
        if _file(root, name)[1] != before:
            raise ValueError(f"changed during checks: {name}")
    return digest.hexdigest()
