"""Read only public GitHub metadata. No git clone, file execution or shell."""

from __future__ import annotations

import json
import re
import time
from urllib.parse import quote, urlsplit
import requests

from .fetch import client
from .rank import STALE_SECONDS
from .sources import norm, repos

ENDPOINT = "https://api.github.com"


BLAND = frozenset(
    (
        "towards toward learning training survey review model results analysis introduction abstract overview "
        "dataset datasets benchmark benchmarks method methods appendix paper papers project projects "
        "workshop evaluation experiment experiments tutorial report framework implementation software"
    ).split()
)


def _contains(haystack, needle):
    return bool(needle) and f" {needle} " in f" {haystack} "


def project_key(title):
    head, sep, _ = title.partition(":")
    key = norm(head)
    if sep and 5 <= len(key) <= 32 and " " not in head.strip() and key not in BLAND:
        return key
    return ""


class RateLimit(Exception):
    """A partial result is useful. Do not retry a depleted quota."""


def github(token=None):
    session = client()
    session.headers.update({"Accept": "application/vnd.github+json"})
    if token:
        session.headers["Authorization"] = "Bearer " + token
    return session


def _api(session, endpoint, *, params=None):
    url = ENDPOINT + endpoint
    for _ in range(3):
        parts = urlsplit(url)
        if (
            parts.scheme != "https"
            or parts.netloc != "api.github.com"
            or not parts.path.startswith(("/repos/", "/repositories/", "/search/repositories"))
        ):
            raise ValueError("Unsafe GitHub API address")
        res = session.get(url, params=params, allow_redirects=False, timeout=(10, 35))
        if res.status_code in (301, 302, 307, 308):
            url = res.headers["Location"]
            continue
        if res.status_code in (403, 429):
            raise RateLimit(
                f"GitHub refused this request ({res.status_code}). Check permissions and quota."
            )
        return res
    raise ValueError("Excessive redirects")


def _slug(repo):
    found = repos("https://github.com/" + repo)
    if found != [repo]:
        raise ValueError(f"Expected an owner/name repository slug, got {repo!r}")
    return repo


def inspect(repo, session):
    result = {
        "repo": _slug(repo),
        "state": "unchecked",
        "spdx": "",
        "revision": "",
        "checked": int(time.time()),
        "info": {},
    }
    response = _api(session, f"/repos/{repo}")
    if response.status_code in (404, 410, 451):
        result["state"] = "missing"
        return result
    response.raise_for_status()
    data = response.json()
    if data.get("private") or data.get("visibility", "public") != "public":
        result["state"] = "private"
        return result
    actual = _slug(data["full_name"])
    info = {
        k: data.get(k)
        for k in (
            "full_name",
            "default_branch",
            "archived",
            "fork",
            "language",
            "pushed_at",
            "size",
            "disabled",
        )
    }
    result["info"] = info
    result["spdx"] = (data.get("license") or {}).get("spdx_id") or "NOASSERTION"
    if data.get("disabled") or data.get("archived"):
        result["state"] = "archived"
        return result
    branch = quote(data.get("default_branch") or "main", safe="")
    ref = _api(session, f"/repos/{actual}/commits/{branch}")
    if ref.status_code in (404, 409, 422):
        result["state"] = "empty"
        return result
    ref.raise_for_status()
    sha = ref.json()["sha"]
    if not re.fullmatch("[a-f0-9]{40,64}", sha):
        raise ValueError("Unexpected GitHub commit identifier")
    result.update(state="available", revision=sha)
    return result


def audit(db, slugs, *, session=None, max_repos=15, refresh=False, delay=1.05):
    """Commit each audit separately so quota exhaustion preserves finished work."""
    if max_repos < 1:
        raise ValueError("Specify a positive audit limit")
    session = session or github()
    visited = set()
    done = []
    errors = []
    for repo in slugs:
        if len(done) + len(errors) >= max_repos:
            break
        if repo.lower() in visited:
            continue
        visited.add(repo.lower())
        last = db.execute("SELECT checked FROM repos WHERE repo=?", (repo,)).fetchone()
        if not refresh and last and time.time() - last[0] < STALE_SECONDS:
            continue
        try:
            item = inspect(repo, session)
        except RateLimit as error:
            errors.append({"repo": repo, "error": str(error)})
            break
        except (requests.RequestException, ValueError, KeyError) as error:
            errors.append({"repo": repo, "error": type(error).__name__})
        else:
            with db:
                db.execute(
                    "INSERT OR REPLACE INTO repos VALUES(?,?,?,?,?,?)",
                    (
                        repo,
                        item["checked"],
                        item["state"],
                        item["spdx"],
                        item["revision"],
                        json.dumps(item["info"], allow_nan=False),
                    ),
                )
            done.append(item)
        if delay:
            time.sleep(delay)
    return {"checked": done, "failed": errors}


def find_links(db, rows, *, session=None, max_papers=5, delay=6.5):
    """Conservative candidate discovery by title in public GitHub READMEs.

    Ranking only gives 'search' evidence after explicit inspection. Never
    conclude the repository is author-maintained from this search.
    """
    session = session or github()
    found = []
    failures = []
    checked = 0
    for row in rows:
        title = norm(row["title"])
        if (
            checked >= max_papers
            or row["repositories"]
            or row["doi_count"] > 1
            or not 25 <= len(title) <= 185
            or row["status"] not in {"accepted", "indexed", "journal"}
        ):
            continue
        checked += 1
        try:
            response = _api(
                session,
                "/search/repositories",
                params={"q": f'"{title}" in:readme is:public archived:false fork:false', "per_page": 8},
            )
            response.raise_for_status()
            for item in response.json()["items"]:
                slug = _slug(item["full_name"])
                if item.get("private") or "awesome" in slug.lower():
                    continue
                title_terms = {w for w in title.split() if len(w) > 3}
                about = norm((item.get("description") or "") + " " + item["name"])
                acronym = project_key(row["title"])
                if not (_contains(about, acronym) or len(title_terms.intersection(about.split())) >= 3):
                    continue
                with db:
                    db.execute(
                        "INSERT OR IGNORE INTO links VALUES(?,?,?,?,?)",
                        ("discovery", row["work"], slug, "search", "https://github.com/" + slug),
                    )
                found.append({"work": row["work"], "repo": slug})
        except RateLimit as error:
            failures.append(str(error))
            break
        except (requests.RequestException, ValueError, KeyError) as error:
            failures.append(type(error).__name__)
        if delay:
            time.sleep(delay)
    return {"searched": checked, "found": found, "errors": failures}
