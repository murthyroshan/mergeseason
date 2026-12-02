"""Write the files the website reads (design spec, section 3).

  orgs.json, orgs.csv     one entry per organisation
  findings.json           the period comparison
  evidence/<slug>.json    the pull-request numbers behind each count

Nothing written here contains a username (R10). Every file carries a schema
version and the time it was made.
"""
from __future__ import annotations

import ast
import csv
import json
import sqlite3
from pathlib import Path

from . import extras, findings, outcomes, rules, store

SCHEMA = 1            # fields are only ever added (`about`, `gsoc`, `facts`, `by_year` came with design spec section 7)
PERIOD_KEYS = ("all", "in", "out")
# What the page says for an organisation with no figures (R6, R8, R10 and section 2).
NOTES = {
    "umbrella": "Umbrella organisation: see its member projects",
    "not_on_github": "Code is not on GitHub, so it is not covered",
    "mirror": "Mirror: the project lives elsewhere",
    "quiet": "No merges in the last 90 days",
    "too_few": "Too few pull requests in the last 12 months to study",
    "not_scored": "No single code repository could be chosen for this organisation",
    "merges_outside": "This project merges outside GitHub, so its figures are not shown",
    "closed": "Not accepting outside pull requests (maintainer's choice)",
    "removed": "Removed at the organisation's request",
    "not_available": "Not available",
}
_PICK_STATUS = {"umbrella": "umbrella", "not_covered": "not_on_github", "mirror": "mirror", "quiet": "quiet", "too_few_prs": "too_few",
                "not_code": "not_scored", "needs_review": "not_scored", "skipped": "not_scored", "unavailable": "not_available", "removed": "removed"}
_RISKY = ("=", "+", "-", "@", "\t", "\r")


def safe_cell(value) -> str:
    """A CSV cell that a spreadsheet will not run as a formula."""
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(_RISKY) else text


def tags(org: dict) -> list[str]:
    raw = org.get("tech_tags") or []
    if isinstance(raw, str):
        try:
            raw = ast.literal_eval(raw)
        except (ValueError, SyntaxError):
            raw = []
    return [str(t) for t in raw][:12]


def group(rows: list[sqlite3.Row]) -> dict:
    """The figures for one set of first PRs: counts always, a range only when a rate may be shown (R7)."""
    total = len(rows)
    out = {"first_prs": total}
    for key in (*outcomes.OUTCOMES, "closed_unknown"):
        out[key] = sum(1 for r in rows if r["outcome30"] == key)
    for column, name in (("reply7_member", "reply7_project"), ("reply7_any", "reply7_anyone")):
        judged = [r for r in rows if r[column] is not None]
        out[name] = [sum(r[column] for r in judged), len(judged)]
    out["drafts_never_ready"] = sum(1 for r in rows if r["began_draft"] and r["ready_at"] is None)
    limits = findings.wilson(out["merged"], total) if total >= findings.MIN_FOR_RATE else None
    out["merge_rate_range"] = [round(limits[0], 4), round(limits[1], 4)] if limits else None
    return out


def numbers(rows: list[sqlite3.Row]) -> dict:
    by = {key: [] for key in (*outcomes.OUTCOMES, "closed_unknown")}
    for r in rows:
        by[r["outcome30"]].append(r["number"])
    return {k: sorted(v) for k, v in by.items() if v}


def build(db: sqlite3.Connection, picks: list[dict], gsoc_orgs: list[dict], periods: dict,
          extra: dict | None = None) -> tuple[list[dict], dict[str, dict]]:
    """Return (the organisation entries, the evidence for each scored organisation).

    `extra` carries what was read from outside our own data: {"archive": extras.load_archive(...),
    "contributing": {repository in lower case: link}}. Without it those facts are simply absent.
    """
    info = {o["slug"]: o for o in gsoc_orgs}
    extra = extra or {}
    entries, evidence = [], {}
    for pick in sorted(picks, key=lambda p: p["name"].lower()):          # alphabetical, and never by any rate (R7)
        org = info.get(pick["slug"], {})
        entry = {"slug": pick["slug"], "name": pick["name"], "tech": tags(org), "repo": pick.get("repo") or None,
                 "status": _PICK_STATUS.get(pick["status"], "not_available"), "pr_policy": None, "partial_history": False}
        if entry["status"] != "removed":                  # an organisation removed at its own request keeps only its name (R10)
            entry["about"] = extras.org_facts(org)
            entry["gsoc"] = extras.history(extra.get("archive") or {}, pick["slug"])
        if pick["status"] not in ("scored", "override"):
            entry["repo"] = entry["repo"] if entry["status"] in ("quiet", "too_few", "mirror") else None
            entry["note"] = NOTES[entry["status"]]
            entries.append(entry)
            continue
        repo = db.execute("SELECT * FROM repos WHERE full_name = ? COLLATE NOCASE", (pick["repo"],)).fetchone()
        if repo is None or not repo["p2_done"] or not repo["complete"]:
            entry.update(status="not_available", note=NOTES["not_available"])        # R9: missing is missing
            entries.append(entry)
            continue
        entry.update(repo=repo["full_name"], pr_policy=repo["pr_policy"], partial_history=bool(repo["partial_history"]))
        years_row = db.execute("SELECT years FROM orgs WHERE slug = ?", (pick["slug"],)).fetchone()
        years = {int(y) for y in (years_row["years"] or "").split(",") if y} if years_row else set()
        entry["accepted_years"] = sorted(years)
        newest = db.execute("SELECT MAX(opened) FROM prs WHERE repo_id = ?", (repo["id"],)).fetchone()[0]
        since = (rules.parse_time(newest) - findings.timedelta(days=365)).strftime("%Y-%m-%dT%H:%M:%SZ") if newest else ""
        if repo["pr_policy"] == "COLLABORATORS_ONLY":
            entry.update(status="closed", note=NOTES["closed"])
        elif findings.merges_outside_github(db, repo["id"], since):
            entry.update(status="merges_outside", note=NOTES["merges_outside"])
        if entry["status"] != "not_available" and "note" in entry:
            entries.append(entry)
            continue
        rows = db.execute("""SELECT * FROM prs WHERE repo_id = ? AND is_first = 1 AND author_kind = 'person'
                             AND outcome30 IS NOT NULL AND opened >= ? ORDER BY number""", (repo["id"], repo["p2_window_start"] or "")).fetchall()
        inside = [r for r in rows if rules.in_application_period(rules.parse_time(r["opened"]), periods, years)]
        inside_numbers = {r["number"] for r in inside}
        sets = {"all": rows, "in": inside, "out": [r for r in rows if r["number"] not in inside_numbers]}
        entry["status"] = "scored"
        entry["periods"] = {key: group(sets[key]) for key in PERIOD_KEYS}
        # Each accepted year's application period on its own, so one year can be read next to the other.
        entry["by_year"] = {str(y): group([r for r in inside if rules.period_year(rules.parse_time(r["opened"]), periods) == y])
                            for y in sorted(years) if str(y) in periods}
        entry["facts"] = {**extras.repo_facts(db, repo, periods, years),
                          "contributing": (extra.get("contributing") or {}).get(repo["full_name"].lower())}
        entries.append(entry)
        evidence[pick["slug"]] = {"repo": repo["full_name"], **{key: numbers(sets[key]) for key in PERIOD_KEYS}}
    return entries, evidence


def totals(entries: list[dict]) -> tuple[int, int]:
    """(organisations with figures, first PRs across them): the two numbers a run is compared on."""
    scored = [e for e in entries if e.get("periods")]
    return len(scored), sum(e["periods"]["all"]["first_prs"] for e in scored)


def too_different(old: list[dict], new: list[dict], limit: float = 0.20) -> str | None:
    """R9: say why, if this run differs from the published one by more than 20%. None when it is safe to publish.

    A sudden fall usually means GitHub did not answer or a rule broke, and
    yesterday's figures are better than wrong ones.
    """
    for label, before, after in zip(("organisations with figures", "first pull requests"), totals(old), totals(new)):
        if before and abs(after - before) / before > limit:
            return f"{label} changed from {before:,} to {after:,} (more than {limit:.0%})"
    return None


def collection_counts(db: sqlite3.Connection, entries: list[dict]) -> dict:
    """The totals the Method page states: what was read, and what was left out and why."""
    def one(sql: str) -> int:
        return db.execute(sql).fetchone()[0] or 0

    done = "repo_id IN (SELECT id FROM repos WHERE p2_done = 1 AND complete = 1)"
    first = f"{done} AND is_first = 1 AND author_kind = 'person' AND detail_at IS NOT NULL"
    return {
        "repositories_chosen": sum(1 for e in entries if e["status"] in ("scored", "not_available", "merges_outside", "closed")),
        "repositories_finished": one("SELECT COUNT(*) FROM repos WHERE p2_done = 1 AND complete = 1"),
        "pull_requests_in_history": one(f"SELECT COUNT(*) FROM prs WHERE {done}"),
        "first_prs_judged": one(f"SELECT COUNT(*) FROM prs WHERE {first} AND outcome30 IS NOT NULL"),
        "deleted_accounts": one(f"SELECT COUNT(*) FROM prs WHERE {done} AND author_kind = 'unknown' AND COALESCE(state_now, '') != 'GONE'"),
        "bot_pull_requests": one(f"SELECT COUNT(*) FROM prs WHERE {done} AND author_kind = 'bot'"),
        "drafts_never_ready": one(f"SELECT COUNT(*) FROM prs WHERE {first} AND began_draft = 1 AND ready_at IS NULL"),
        "closer_not_known": one(f"SELECT COUNT(*) FROM prs WHERE {first} AND outcome30 = 'closed_unknown'"),
        "no_longer_exist": one(f"SELECT COUNT(*) FROM prs WHERE {done} AND state_now = 'GONE'"),
        "partial_history": one("SELECT COUNT(*) FROM repos WHERE p2_done = 1 AND partial_history = 1"),
        "project_members": one("SELECT COUNT(*) FROM maintainers WHERE repo_id IN (SELECT id FROM repos WHERE p2_done = 1 AND complete = 1)"),
    }


def write(out: Path, entries: list[dict], evidence: dict[str, dict], comparison: dict, generated: str | None = None) -> None:
    generated = generated or store.now_text()
    head = {"schema": SCHEMA, "generated": generated}
    (out / "evidence").mkdir(parents=True, exist_ok=True)
    (out / "orgs.json").write_text(json.dumps({**head, "organisations": entries}, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "findings.json").write_text(json.dumps({**head, **{k: v for k, v in comparison.items() if k != "schema"}}, indent=1), encoding="utf-8")
    for old in (out / "evidence").glob("*.json"):
        old.unlink()
    for slug, item in evidence.items():
        (out / "evidence" / f"{slug}.json").write_text(json.dumps({**head, **item}), encoding="utf-8")
    columns = ["slug", "name", "status", "note", "repository", "pr_policy", "partial_history", "period", "first_prs",
               *outcomes.OUTCOMES, "closed_unknown", "reply7_project_yes", "reply7_project_of", "reply7_anyone_yes", "reply7_anyone_of", "generated"]
    with (out / "orgs.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(columns)
        for e in entries:
            base = [e["slug"], e["name"], e["status"], e.get("note", ""), e.get("repo") or "", e.get("pr_policy") or "", int(e.get("partial_history", False))]
            if "periods" not in e:
                w.writerow([safe_cell(c) for c in (*base, "", *[""] * (len(columns) - 9), generated)])
                continue
            for key in PERIOD_KEYS:
                g = e["periods"][key]
                w.writerow([safe_cell(c) for c in (*base, key, g["first_prs"], *[g[o] for o in outcomes.OUTCOMES], g["closed_unknown"],
                                                   *g["reply7_project"], *g["reply7_anyone"], generated)])
