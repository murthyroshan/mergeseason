"""The official list of GSoC organisations, and what each one's source link points to."""
from __future__ import annotations

import json
import re
import urllib.request
from dataclasses import dataclass
from pathlib import Path

API = "https://summerofcode.withgoogle.com/api/program/{year}/organizations/"
USER_AGENT = "mergeseason (open-source study of first pull requests)"
_GITHUB = re.compile(r"^https?://(?:www\.)?github\.com/([^/#?\s]+)(?:/([^/#?\s]+))?", re.I)
# First path parts on github.com that are pages, not accounts.
_NOT_OWNERS = frozenset({"search", "orgs", "topics", "collections", "sponsors", "marketplace", "features"})


@dataclass(frozen=True)
class Source:
    kind: str            # "repo", "owner", "not_github" or "unreadable"
    owner: str = ""
    repo: str = ""


def parse_source(url: str | None) -> Source:
    """Classify an organisation's source-code link.

    A link to github.com/owner is an "owner" (an account with many repositories);
    github.com/owner/name is a "repo". Search pages and other hosts are not usable.
    """
    if not url or not url.strip():
        return Source("unreadable")
    m = _GITHUB.match(url.strip())
    if not m:
        return Source("not_github")
    owner, repo = m.group(1), m.group(2)
    if owner.lower() in _NOT_OWNERS:
        # github.com/orgs/NAME/... is still that account's page.
        if owner.lower() == "orgs" and repo:
            return Source("owner", owner=repo)
        return Source("unreadable")
    if repo:
        return Source("repo", owner=owner, repo=repo.removesuffix(".git"))
    return Source("owner", owner=owner)


def fetch_orgs(year: int, cache_dir: Path, refresh: bool = False) -> list[dict]:
    """The accepted organisations for a year, from Google's API.

    The answer is cached in `cache_dir`. If the API cannot be read and a cached
    copy exists, the cached copy is used; a changed shape raises an error rather
    than passing bad data on (design spec, R9).
    """
    cache = cache_dir / f"gsoc_{year}.json"
    if cache.exists() and not refresh:
        return json.loads(cache.read_text(encoding="utf-8"))
    try:
        req = urllib.request.Request(API.format(year=year), headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=30) as resp:
            orgs = json.load(resp)
    except Exception:
        if cache.exists():
            return json.loads(cache.read_text(encoding="utf-8"))
        raise
    check_shape(orgs)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(orgs, ensure_ascii=False), encoding="utf-8")
    return orgs


def check_shape(orgs: object) -> None:
    """Fail loudly if Google's API no longer looks the way this code expects."""
    if not isinstance(orgs, list) or len(orgs) < 50:
        raise ValueError("GSoC API: expected a list of at least 50 organisations")
    for field in ("name", "slug", "source_code"):
        missing = sum(1 for o in orgs if field not in o)
        if missing:
            raise ValueError(f"GSoC API: {missing} organisations have no '{field}' field")
