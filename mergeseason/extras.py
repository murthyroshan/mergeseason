"""Facts shown beside the outcome figures (design spec, section 7).

Three kinds, kept apart because they come from different places:

  org_facts      what Google's list says about an organisation: links, tagline, categories
  history        which years Google's archive lists it in, and how many projects it completed
  repo_facts     plain counts from our own data: size of merged first PRs, time to a reply,
                 who came back, how many people merge, and how busy the application period gets

Nothing here is a judgement. A figure is given only when there are at least
MIN_FOR_RATE pull requests behind it (R7), and a link is passed on only if it
is an ordinary web address. Email addresses are never passed on: Google's
contact fields hold mentors' personal addresses.
"""
from __future__ import annotations

import json
import sqlite3
import statistics
import urllib.request
from datetime import timedelta
from pathlib import Path

from . import findings, rules

ARCHIVE = "https://summerofcode.withgoogle.com/api/archive/programs/{year}/{what}/"
USER_AGENT = "mergeseason (open-source study of first pull requests)"
ARCHIVE_YEARS = (2022, 2023, 2024, 2025, 2026)   # before 2022 the archive used other ids, so names cannot be matched reliably
PROJECT_YEARS = (2025, 2026)
CAME_BACK_DAYS = 180
WEEKS_BEFORE = 12                                # the weeks before a period that its pace is compared with
MAX_LINK = 300


def link(value: object) -> str | None:
    """The value if it is a plain http(s) address, else None. Email addresses and anything odd are dropped."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text.lower().startswith(("https://", "http://")) or len(text) > MAX_LINK:
        return None
    if any(c.isspace() or c in "<>\"'`" for c in text) or "@" in text.split("/")[2]:
        return None
    return text


def _methods(org: dict, name: str) -> list[str]:
    found = [link(m.get("value")) for m in org.get("direct_comm_methods") or [] if isinstance(m, dict) and m.get("name") == name]
    return [u for u in found if u][:3]


def org_facts(org: dict) -> dict:
    """What Google's list says about one organisation, as shown on the page."""
    tagline = org.get("tagline")
    return {
        "tagline": tagline.strip()[:200] if isinstance(tagline, str) and tagline.strip() else None,
        "categories": [str(c) for c in org.get("categories") or [] if isinstance(c, str)][:6],
        "links": {
            "ideas": link(org.get("ideas_link")),
            "website": link(org.get("website_url")),
            "guide": link(org.get("contributor_guidance_url")),
            "chat": _methods(org, "chat"),
            "mailing_list": _methods(org, "mailingList"),
            "ai_policy": link(org.get("ai_policy_url")),      # empty for every organisation in 2026; never filled in by us
        },
    }


# --- Google's archive ------------------------------------------------------------------------------------------------

def fetch_archive(cache_dir: Path, refresh: bool = False) -> None:
    """Save Google's archive pages that `history` reads. A page already saved is kept unless `refresh`."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    wanted = [(y, "organizations", f"orgs_{y}.json") for y in ARCHIVE_YEARS] + [(y, "projects", f"projects_{y}.json") for y in PROJECT_YEARS]
    for year, what, name in wanted:
        path = cache_dir / name
        if path.exists() and not refresh:
            continue
        req = urllib.request.Request(ARCHIVE.format(year=year, what=what), headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.load(resp)
        if not isinstance(data, list) or len(data) < 50:        # R9: a changed shape stops the run, it is not passed on
            raise ValueError(f"GSoC archive: unexpected answer for {what} {year}")
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def load_archive(cache_dir: Path) -> dict:
    """{"accepted": {year: set of slugs}, "projects": {year: {slug: count}}} from the saved pages. Missing years are absent."""
    out: dict = {"accepted": {}, "projects": {}}
    for year in ARCHIVE_YEARS:
        path = cache_dir / f"orgs_{year}.json"
        if path.exists():
            out["accepted"][year] = {o["slug"] for o in json.loads(path.read_text(encoding="utf-8")) if o.get("slug")}
    for year in PROJECT_YEARS:
        path = cache_dir / f"projects_{year}.json"
        if path.exists():
            counts: dict[str, int] = {}
            for p in json.loads(path.read_text(encoding="utf-8")):
                if p.get("organization_slug"):
                    counts[p["organization_slug"]] = counts.get(p["organization_slug"], 0) + 1
            out["projects"][year] = counts
    return out


def history(archive: dict, slug: str) -> dict:
    """Years this organisation is in Google's archive, and the projects it completed. None where the archive was not read."""
    accepted = archive.get("accepted") or {}
    projects = archive.get("projects") or {}
    return {
        "years_checked": sorted(accepted),
        "years_accepted": sorted(y for y, slugs in accepted.items() if slug in slugs),
        # A year the organisation took part in with nothing listed is 0; a year it did not take part in is left out.
        "projects_completed": {str(y): counts.get(slug, 0) for y, counts in sorted(projects.items()) if slug in accepted.get(y, {slug})} or None,
    }


# --- our own data ----------------------------------------------------------------------------------------------------

def _median(values: list[float]) -> float | None:
    return statistics.median(values) if len(values) >= findings.MIN_FOR_RATE else None


def _text(when) -> str:
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def repo_facts(db: sqlite3.Connection, repo: sqlite3.Row, periods: dict, years: set[int]) -> dict:
    """Plain counts for one repository. Every rate carries the number it is out of; None means too few to say (R7)."""
    start = repo["p2_window_start"] or ""
    first = "repo_id = ? AND is_first = 1 AND author_kind = 'person' AND COALESCE(state_now, '') != 'GONE' AND opened >= ?"
    judged = db.execute(f"SELECT * FROM prs WHERE {first} AND outcome30 IS NOT NULL", (repo["id"], start)).fetchall()
    merged = [r for r in judged if r["outcome30"] == "merged"]

    sizes = [r["additions"] + r["deletions"] for r in merged if r["additions"] is not None and r["deletions"] is not None]
    waits = []
    for r in judged:
        if r["first_reply_at"]:
            began = rules.parse_time(r["ready_at"] or r["opened"])
            waits.append(max(0.0, (rules.parse_time(r["first_reply_at"]) - began).total_seconds() / 3600))

    newest = db.execute("SELECT MAX(opened) FROM prs WHERE repo_id = ?", (repo["id"],)).fetchone()[0]
    came_back = None
    if newest:
        cutoff = _text(rules.parse_time(newest) - timedelta(days=CAME_BACK_DAYS))
        old_enough = [r for r in merged if r["opened"] <= cutoff]
        if len(old_enough) >= findings.MIN_FOR_RATE:
            again = sum(1 for r in old_enough if db.execute(
                """SELECT 1 FROM prs WHERE repo_id = ? AND author = ? AND number != ? AND opened > ?
                   AND julianday(opened) - julianday(?) <= ? AND COALESCE(state_now, '') != 'GONE' LIMIT 1""",
                (repo["id"], r["author"], r["number"], r["opened"], r["opened"], CAME_BACK_DAYS)).fetchone())
            came_back = [again, len(old_enough)]

    # How busy the application period gets: first PRs a week in the period, against the weeks just before it.
    surge = {}
    for year in sorted(years):
        span = periods.get(str(year))
        if not span:
            continue
        begin, end = rules.parse_time(span["start"]), rules.parse_time(span["end"])
        before = begin - timedelta(weeks=WEEKS_BEFORE)
        if not start or _text(before) < start:
            continue                                       # the window does not reach back far enough to compare
        count = lambda a, b: db.execute(f"SELECT COUNT(*) FROM prs WHERE {first} AND opened >= ? AND opened < ?",  # noqa: E731
                                        (repo["id"], start, _text(a), _text(b))).fetchone()[0]
        weeks = (end - begin).total_seconds() / 604800
        surge[str(year)] = {"in_period": count(begin, end), "weeks": round(weeks, 1),
                            "before": count(before, begin), "weeks_before": WEEKS_BEFORE}

    return {
        "merged_size": {"median_lines": _median(sizes), "of": len(sizes)},
        "first_reply": {"median_hours": round(m, 1) if (m := _median(waits)) is not None else None, "replied": len(waits), "of": len(judged)},
        "came_back": came_back,
        "came_back_days": CAME_BACK_DAYS,
        "people_who_merge": db.execute("SELECT COUNT(*) FROM maintainers WHERE repo_id = ?", (repo["id"],)).fetchone()[0],
        "surge": surge or None,
    }


# --- the repository's own pages --------------------------------------------------------------------------------------

def fetch_contributing(client, repos: list[str], cache: Path, refresh: bool = False) -> dict[str, str | None]:
    """Each repository's CONTRIBUTING page as GitHub reports it, saved in `cache`. None where it has none."""
    known = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() and not refresh else {}
    todo = [r for r in repos if r.lower() not in known]
    for i in range(0, len(todo), 40):
        batch = todo[i:i + 40]
        body = " ".join('r%d: repository(owner: "%s", name: "%s") { contributingGuidelines { url } }' % (n, *full.split("/", 1))
                        for n, full in enumerate(batch))
        data = client.query("{ rateLimit { cost remaining resetAt } %s }" % body)
        for n, full in enumerate(batch):
            guide = (data.get("r%d" % n) or {}).get("contributingGuidelines") or {}
            known[full.lower()] = link(guide.get("url"))
        cache.write_text(json.dumps(known, indent=1, sort_keys=True), encoding="utf-8")
    return known
