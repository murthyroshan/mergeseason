"""The rules from the design spec that need no network: who is a bot, which
repositories are not scored, and whether a date falls in an application period.

Each function here is small and pure, so every rule has its own tests in tests/.
"""
from __future__ import annotations

import re
from datetime import datetime

# R2 · Who is a person -------------------------------------------------------

KNOWN_BOTS = frozenset({
    "dependabot", "renovate", "github-actions", "pre-commit-ci", "codecov",
    "coderabbitai", "coderabbit", "easycla", "k8s-ci-robot", "sympy-bot",
    "allcontributors", "imgbot", "snyk-bot", "greenkeeper", "mergify",
    "netlify", "vercel", "sonarcloud", "copilot",
    # Found in the commenter review of 1 Dec 2026: ordinary accounts that are automated.
    "ap-review",            # ArduPilot's AI review tool
    # Found by screening every commenter's name and profile, 1 Dec 2026. Each profile was read before listing.
    "llvmbot",              # LLVM's backport and automation account
    "rtibblesbot", "mixxxbot", "maitbot",
    "kotlinbuild",          # "Build Server"
    "google-admin",         # an organisation's administrative account, not an individual
    # Found in the review of the full data, 1 Dec 2026 (every heavy account's profile was read).
    "r-ryantm",             # nix-community's update bot: 22,589 PRs, over a third of nixpkgs
    "rustbot", "bors", "rust-timer", "rust-log-analyzer", "craterbot", "rfcbot", "rust-rfcbot",   # rust-lang infrastructure
    "zulipbot", "nixos-discourse", "nixpkgs-review-gha", "claassistant", "codecov-commenter",
    "translatewiki", "weblate", "fossabot",
    "l5io",                 # "Meshery Worker"
    "mttrbrts-agent",       # an AI agent account acting for a maintainer
    "marigold-infrabot",    # infrastructure automation: no profile, only automated pull requests
    "appinventorworkerbee", # posts "Can one of the admins verify this patch?" on every pull request within seconds
})
_BOT_SUFFIXES = ("[bot]", "-bot", "_bot", "-robot", "-ci", "-automation",
                 "-jenkins", "-machine", "-machineaccount", "-ci-runner")      # ceph-jenkins, jabref-machine, freecad-ci-runner


def author_kind(login: str | None, typename: str | None) -> str:
    """Return "person", "bot" or "unknown" for a pull request or comment author.

    A deleted account has no login; it is "unknown", never a person (R2).
    """
    if not login:
        return "unknown"
    name = login.lower()
    if typename == "Bot" or name.endswith(_BOT_SUFFIXES):
        return "bot"
    if login.endswith("Bot"):          # SomeNameBot, with a capital B. A plain "bot" ending is not enough: Talbot and Abbot are surnames
        return "bot"
    if name in KNOWN_BOTS or name.removesuffix("[bot]") in KNOWN_BOTS:
        return "bot"
    return "person"


# R8 · Repositories that are not scored --------------------------------------

_MIRROR_START = re.compile(r"^\s*(read[- ]only\s+)?mirror\s+of\b", re.I)
# Whole name parts that mark a repository as something other than the project's code.
_NOT_CODE_PARTS = frozenset({
    "website", "web-site", "www", "site", "homepage", "docs", "doc", "documentation",
    "gsoc", "gsod", "ideas", "awesome", "meta", "community", "blog", "planning",
    "governance", "outreach", "wiki", "artwork", "branding", "logos", "talks",
    "slides", "events", "meetups", "newsletter", "rfcs", "proposals",
})
_NOT_CODE_TOPICS = frozenset({"website", "documentation", "docs", "blog", "awesome-list"})
_SITE_SUFFIXES = (".github.io", ".org", ".com", ".io", ".dev", ".net")
_YEARLY = re.compile(r"(gsoc|gsod|ideas)(19|20)?\d{2}")
_TEST_NAMES = frozenset({"testrepo", "test-repo", "test", "sandbox", "dummy"})
_TEST_DESCRIPTION = re.compile(r"^\s*(a\s+)?(dummy|test|testing|sample)\s+repo(sitory)?\b", re.I)


def is_not_code(name: str, topics: list[str] | tuple[str, ...] = (), description: str | None = None) -> bool:
    """True for a website, docs, ideas list, GSoC application, event or test repository."""
    low = name.lower()
    if low == ".github" or low.endswith(_SITE_SUFFIXES) or low in _TEST_NAMES:
        return True
    if _TEST_DESCRIPTION.search(description or ""):
        return True
    parts = set(re.split(r"[-_.]", low))
    if parts & _NOT_CODE_PARTS:
        return True
    if any(_YEARLY.fullmatch(part) for part in parts):       # gsoc2026, gsod-2025, ideas2026
        return True
    return bool({t.lower() for t in topics} & _NOT_CODE_TOPICS)


def is_mirror(description: str | None, has_issues: bool, mirror_url: str | None = None) -> bool:
    """True when the real project lives elsewhere.

    GitHub's own mirror flag is false on well-known mirrors (git, FFmpeg), so the
    description is read as well: it must start with "mirror of", or issues must
    be off while the description mentions a mirror.
    """
    text = description or ""
    if mirror_url or _MIRROR_START.search(text):
        return True
    return (not has_issues) and "mirror" in text.lower()


def repo_flag(repo: dict) -> str | None:
    """The first R8 case that applies to a repository, checked in the spec's order.

    `repo` holds: name, is_archived, is_fork, description, has_issues, mirror_url,
    topics. Returns "archived", "fork", "mirror", "not_code" or None.
    The two cases that need pull-request counts are in `activity_flag`.
    """
    if repo.get("is_archived"):
        return "archived"
    if repo.get("is_fork"):
        return "fork"
    if is_mirror(repo.get("description"), repo.get("has_issues", True), repo.get("mirror_url")):
        return "mirror"
    if is_not_code(repo.get("name", ""), repo.get("topics", ()), repo.get("description")):
        return "not_code"
    return None


MIN_CLOSED_FOR_OUTSIDE_CHECK = 20
OUTSIDE_MERGE_SHARE = 0.05


def activity_flag(merged_last_year: int, closed_unmerged_last_year: int, merged_last_90_days: int) -> str | None:
    """R8's last two cases, from pull requests opened by people.

    "merges_outside": at least 20 closed in the last year and under 5% recorded
    as merged. Checked before "quiet", as the spec orders them.
    """
    closed = merged_last_year + closed_unmerged_last_year
    if closed >= MIN_CLOSED_FOR_OUTSIDE_CHECK and merged_last_year / closed < OUTSIDE_MERGE_SHARE:
        return "merges_outside"
    if merged_last_90_days == 0:
        return "quiet"
    return None


# R5 · Application period ----------------------------------------------------

def parse_time(text: str) -> datetime:
    """Parse a GitHub or GSoC timestamp such as 2026-02-19T18:00:00Z (always UTC)."""
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def period_year(opened: datetime, periods: dict[str, dict[str, str]]) -> int | None:
    """The GSoC year whose application period contains `opened`, or None.

    The start is included and the end is excluded.
    """
    for year, span in periods.items():
        if year.startswith("_"):
            continue
        if parse_time(span["start"]) <= opened < parse_time(span["end"]):
            return int(year)
    return None


def in_application_period(opened: datetime, periods: dict, accepted_years: set[int]) -> bool:
    """True only if the PR was opened in a period of a year the organisation was accepted (R5)."""
    year = period_year(opened, periods)
    return year is not None and year in accepted_years
