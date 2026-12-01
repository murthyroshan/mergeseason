"""Choose the one repository to study for each GSoC organisation (design spec, section 2).

The result is a CSV for a person to review. Nothing here decides silently: every
row carries the reason for its pick, and config/overrides.csv can replace any of them.
"""
from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import rules
from .gh import Client, GitHubError, NotFound
from .gsoc import parse_source

MIN_PRS = 20          # a repository needs this many PRs in 12 months to be picked
CANDIDATES = 300      # repositories read per GitHub account, most recently pushed first (three pages of 100)
COUNT_BATCH = 20      # repositories whose PRs are counted in one call
# Until 1 Dec 2026 only the 8 most recently pushed of 30 were counted, which missed the main repository of
# large accounts (Jenkins, openSUSE, Mifos, OpenWISP). Every usable candidate is counted now.
# Left out of the PR counts so busy dependency bots do not decide the pick.
_NO_BOTS = "-author:app/dependabot -author:app/renovate -author:app/github-actions -author:app/pre-commit-ci"

FIELDS = ["slug", "name", "status", "repo", "prs_12m", "merged_12m", "closed_unmerged_12m",
          "merged_90d", "pr_policy", "pr_total", "reason", "source_code"]

_REPO_FIELDS = """name nameWithOwner isArchived isFork isMirror mirrorUrl hasIssuesEnabled description
  pullRequestCreationPolicy pullRequests { totalCount }
  repositoryTopics(first: 10) { nodes { topic { name } } }"""


def _as_rule_input(node: dict) -> dict:
    return {
        "name": node["name"],
        "is_archived": node["isArchived"],
        "is_fork": node["isFork"],
        "description": node.get("description"),
        "has_issues": node["hasIssuesEnabled"],
        "mirror_url": node.get("mirrorUrl"),
        "topics": [t["topic"]["name"] for t in node["repositoryTopics"]["nodes"]],
    }


def _search_count(alias: str, query: str) -> str:
    return f'{alias}: search(query: "{query}", type: ISSUE) {{ issueCount }}'


def _candidates(client: Client, owner: str) -> list[dict]:
    nodes, cursor = [], None
    while len(nodes) < CANDIDATES:
        after = ', after: "%s"' % cursor if cursor else ""
        data = client.query(
            '{ repositoryOwner(login: "%s") { repositories(first: 100%s, ownerAffiliations: OWNER, '
            'orderBy: {field: PUSHED_AT, direction: DESC}) { pageInfo { hasNextPage endCursor } nodes { %s } } } }' % (owner, after, _REPO_FIELDS)
        )
        if not data.get("repositoryOwner"):
            raise NotFound(f"no GitHub account named {owner}")
        page = data["repositoryOwner"]["repositories"]
        nodes += page["nodes"]
        info = page.get("pageInfo") or {}
        if not info.get("hasNextPage"):
            break
        cursor = info["endCursor"]
    return nodes


def who_opens(client: Client, full_name: str) -> str:
    """A warning for the reviewer when the last 100 PRs are mostly from bots or from one person, else "".

    Such a repository can have the most PRs and still be the wrong place to look
    for first-time contributors. The picker does not decide; it says so in the reason.
    """
    owner, name = full_name.split("/", 1)
    try:
        data = client.query('{ repository(owner: "%s", name: "%s") { pullRequests(last: 100) { nodes { author { login __typename } } } } }' % (owner, name))
    except GitHubError:
        return ""
    nodes = ((data.get("repository") or {}).get("pullRequests") or {}).get("nodes") or []
    if len(nodes) < 20:
        return ""
    people: dict[str, int] = {}
    bots = 0
    for n in nodes:
        author = (n or {}).get("author") or {}
        kind = rules.author_kind(author.get("login"), author.get("__typename"))
        if kind == "bot":
            bots += 1
        elif kind == "person":
            people[author["login"]] = people.get(author["login"], 0) + 1
    top = max(people.values(), default=0)
    if bots >= 0.5 * len(nodes):
        return f"CHECK: {bots} of the last {len(nodes)} PRs are from bots"
    if top >= 0.7 * len(nodes):
        return f"CHECK: {top} of the last {len(nodes)} PRs are from one person"
    return ""


def _activity(client: Client, full_name: str, now: datetime) -> dict:
    year = (now - timedelta(days=365)).date().isoformat()
    quarter = (now - timedelta(days=90)).date().isoformat()
    base = f"repo:{full_name} is:pr {_NO_BOTS}"
    data = client.query("{ %s %s %s %s }" % (
        _search_count("opened", f"{base} created:>={year}"),
        _search_count("merged", f"{base} is:merged created:>={year}"),
        _search_count("unmerged", f"{base} is:closed is:unmerged created:>={year}"),
        _search_count("recent", f"{base} is:merged merged:>={quarter}"),
    ))
    return {k: v["issueCount"] for k, v in data.items()}


def pick_one(client: Client, org: dict, umbrellas: set[str], now: datetime) -> dict:
    """Decide the row for one organisation. Never raises for ordinary data problems."""
    row = {f: "" for f in FIELDS}
    row.update(slug=org["slug"], name=org["name"], source_code=org.get("source_code") or "")
    if org["slug"] in umbrellas:
        row.update(status="umbrella", reason="listed in config/umbrellas.txt")
        return row
    src = parse_source(org.get("source_code"))
    if src.kind == "not_github":
        row.update(status="not_covered", reason="source link is not on GitHub")
        return row
    if src.kind == "unreadable":
        row.update(status="needs_review", reason="source link is missing or is not an account or repository")
        return row
    try:
        if src.kind == "repo":
            data = client.query('{ repository(owner: "%s", name: "%s") { %s } }' % (src.owner, src.repo, _REPO_FIELDS))
            nodes, owner, why = [data["repository"]], src.owner, "the organisation links to this repository"
        else:
            nodes, owner, why = _candidates(client, src.owner), src.owner, ""
    except NotFound as err:
        row.update(status="needs_review", reason=f"GitHub could not find it: {str(err)[:80]}")
        return row
    except GitHubError as err:
        row.update(status="unavailable", reason=f"GitHub did not answer: {str(err)[:80]}")
        return row

    usable, skipped = [], []
    for node in nodes:
        flag = rules.repo_flag(_as_rule_input(node))
        (skipped if flag else usable).append((node, flag))
    if not usable:
        flags = sorted({f for _, f in skipped})
        row.update(status="needs_review", reason="no usable repository: all are " + ", ".join(flags))
        if src.kind == "repo":
            row.update(repo=nodes[0]["nameWithOwner"], status=flags[0])
        return row

    # The year's PRs are counted for every usable repository, a batch per call; the busiest is studied.
    shortlist = [n for n, _ in usable]
    year = (now - timedelta(days=365)).date().isoformat()
    try:
        totals: list[int] = []
        for start in range(0, len(shortlist), COUNT_BATCH):
            batch = shortlist[start:start + COUNT_BATCH]
            counts = client.query("{ %s }" % " ".join(
                _search_count(f"c{i}", f"repo:{n['nameWithOwner']} is:pr {_NO_BOTS} created:>={year}")
                for i, n in enumerate(batch)))
            totals += [counts[f"c{i}"]["issueCount"] for i in range(len(batch))]
        top = max(range(len(shortlist)), key=lambda i: totals[i])
        # The name GitHub reports now: a renamed or moved repository answers searches only under it.
        full = shortlist[top]["nameWithOwner"]
        best = (shortlist[top], _activity(client, full, now), full)
    except GitHubError as err:
        row.update(status="unavailable", reason=f"GitHub did not answer: {str(err)[:80]}")
        return row
    node, act, full = best
    row.update(repo=full, prs_12m=act["opened"], merged_12m=act["merged"], closed_unmerged_12m=act["unmerged"],
               merged_90d=act["recent"], pr_policy=node.get("pullRequestCreationPolicy") or "",
               pr_total=node["pullRequests"]["totalCount"])
    if not why:
        why = f"most PRs in 12 months among {len(usable)} usable repositories ({len(skipped)} skipped)"
    if act["opened"] < MIN_PRS:
        row.update(status="too_few_prs", reason=f"{why}; under {MIN_PRS} PRs in 12 months")
        return row
    flag = rules.activity_flag(act["merged"], act["unmerged"], act["recent"])
    warning = "" if flag else who_opens(client, full)
    row.update(status=flag or "scored", reason=why + (" | " + warning if warning else ""))
    return row


def read_umbrellas(path: Path) -> set[str]:
    return {line.strip() for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.startswith("#")}


def apply_overrides(rows: list[dict], path: Path) -> list[dict]:
    """Apply config/overrides.csv. Actions: use (replace the repository), skip (do not score), removed (at the organisation's request, R10)."""
    if not path.exists():
        return rows
    by_slug = {r["slug"]: r for r in rows}
    with path.open(encoding="utf-8", newline="") as f:
        for line in csv.DictReader(f):
            row = by_slug.get(line["slug"])
            if row is None:
                raise ValueError(f"overrides.csv: unknown organisation slug {line['slug']!r}")
            if line["action"] == "use":
                row.update(repo=line["repo"], status="override", reason="override: " + line["reason"])
            elif line["action"] == "skip":
                row.update(status="skipped", reason="override: " + line["reason"])
            elif line["action"] == "removed":
                row.update(status="removed", repo="", reason="override: " + line["reason"])
            else:
                raise ValueError(f"overrides.csv: unknown action {line['action']!r}")
    return rows


def pick_all(client: Client, orgs: list[dict], umbrellas: set[str], out: Path, now: datetime | None = None) -> list[dict]:
    """Pick for every organisation, saving after each one so a stopped run can resume."""
    now = now or datetime.now(timezone.utc)
    done: dict[str, dict] = {}
    if out.exists():
        with out.open(encoding="utf-8", newline="") as f:
            done = {r["slug"]: r for r in csv.DictReader(f) if r["status"] != "unavailable"}
    rows = []
    for org in sorted(orgs, key=lambda o: o["name"].lower()):
        row = done.get(org["slug"]) or pick_one(client, org, umbrellas, now)
        rows.append(row)
        with out.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        print(f"{row['status']:14} {row['name'][:38]:38} {row['repo']}", flush=True)
    return rows
