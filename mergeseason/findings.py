"""The period comparison (design spec R5 and R7).

The question: were first PRs opened in the application period merged less often
by day 30 than first PRs opened in the rest of the window?

The comparison is made inside each repository first and then combined, so one
busy repository cannot decide the answer. Nothing here needs a statistics
library: the formulas are short and each has a test with a worked example.
"""
from __future__ import annotations

import math
import sqlite3
from datetime import timedelta  # noqa: F401  (also used by export)

from . import rules

MIN_FOR_RATE = 10                  # R7
ESTABLISHED_DAYS = 180             # R5: the comparison group had their first PR at least this long before
MIN_CLOSED_FOR_OUTSIDE_CHECK = rules.MIN_CLOSED_FOR_OUTSIDE_CHECK
Table = tuple[int, int, int, int]  # in period: merged, not merged; outside: merged, not merged


def wilson(successes: int, total: int, z: float = 1.96) -> tuple[float, float] | None:
    """The 95% Wilson range for a proportion, or None when there is nothing to measure."""
    if total == 0:
        return None
    p = successes / total
    centre = p + z * z / (2 * total)
    spread = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total))
    bottom = 1 + z * z / total
    return max(0.0, (centre - spread) / bottom), min(1.0, (centre + spread) / bottom)


def mantel_haenszel(tables: list[Table]) -> dict | None:
    """Combine one 2x2 table per repository.

    Returns the common odds ratio (below 1 means "merged less often in the
    period"), the Cochran-Mantel-Haenszel chi-square with continuity correction,
    and its p-value. Tables with fewer than two PRs, or with an empty row or
    column, carry no information and are left out.
    """
    num = den = observed = expected = variance = 0.0
    pr = ps_qr = qs = 0.0          # sums for the variance of the log odds ratio (Robins, Breslow and Greenland, 1986)
    used = 0
    for a, b, c, d in tables:
        n = a + b + c + d
        if n < 2 or (a + b) == 0 or (c + d) == 0 or (a + c) == 0 or (b + d) == 0:
            continue
        used += 1
        num += a * d / n
        den += b * c / n
        observed += a
        expected += (a + b) * (a + c) / n
        variance += (a + b) * (c + d) * (a + c) * (b + d) / (n * n * (n - 1))
        p, q, r, s = (a + d) / n, (b + c) / n, a * d / n, b * c / n
        pr += p * r
        ps_qr += p * s + q * r
        qs += q * s
    if used == 0 or variance == 0:
        return None
    chi2 = max(0.0, abs(observed - expected) - 0.5) ** 2 / variance
    result = {
        "tables_used": used,
        "odds_ratio": (num / den) if den else None,
        "chi2": chi2,
        "p_value": math.erfc(math.sqrt(chi2 / 2)),      # chi-square with one degree of freedom
        "log_variance": None,
        "range": None,
    }
    if num > 0 and den > 0:
        log_variance = pr / (2 * num * num) + ps_qr / (2 * num * den) + qs / (2 * den * den)
        centre, spread = math.log(num / den), 1.96 * math.sqrt(log_variance)
        result["log_variance"] = log_variance
        result["range"] = [math.exp(centre - spread), math.exp(centre + spread)]      # 95% range for the odds ratio
    return result


def drop_compared(first_rows: list[dict], established_rows: list[dict]) -> dict | None:
    """Did first PRs drop more in the period than established contributors' PRs did?

    Both groups are compared in the same repositories. The answer is the ratio
    of the two odds ratios: below 1 means the drop was larger for first PRs.
    The two groups are different pull requests, so their estimates are treated
    as independent; that is an approximation, since they share repositories.
    """
    established = {r["repo"]: r["table"] for r in established_rows}

    def usable(t: Table) -> bool:
        return sum(t) >= 2 and (t[0] + t[1]) > 0 and (t[2] + t[3]) > 0 and (t[0] + t[2]) > 0 and (t[1] + t[3]) > 0

    shared = [(r["table"], established[r["repo"]]) for r in first_rows if r["repo"] in established and usable(r["table"]) and usable(established[r["repo"]])]
    if not shared:
        return None
    first = mantel_haenszel([f for f, _ in shared])
    other = mantel_haenszel([e for _, e in shared])
    if not first or not other or not first["log_variance"] or not other["log_variance"]:
        return None
    centre = math.log(first["odds_ratio"]) - math.log(other["odds_ratio"])
    error = math.sqrt(first["log_variance"] + other["log_variance"])
    return {
        "repositories": len(shared),
        "odds_ratio_first": first["odds_ratio"],
        "odds_ratio_established": other["odds_ratio"],
        "ratio": math.exp(centre),
        "range": [math.exp(centre - 1.96 * error), math.exp(centre + 1.96 * error)],
        "p_value": math.erfc(abs(centre / error) / math.sqrt(2)),          # two-sided, normal approximation
    }


def merges_outside_github(db: sqlite3.Connection, repo_id: int, since: str) -> bool:
    """R8: at least 20 PRs from people closed in the last year, and fewer than 5% recorded as merged."""
    merged, closed = db.execute(
        """SELECT SUM(merged_at IS NOT NULL), COUNT(*) FROM prs
           WHERE repo_id = ? AND author_kind = 'person' AND opened >= ? AND closed_at IS NOT NULL""", (repo_id, since)).fetchone()
    return (closed or 0) >= MIN_CLOSED_FOR_OUTSIDE_CHECK and (merged or 0) / closed < rules.OUTSIDE_MERGE_SHARE


def repo_tables(db: sqlite3.Connection, periods: dict, first: bool = True) -> list[dict]:
    """One row per usable repository: its name and its 2x2 table for first PRs (or for established contributors)."""
    out = []
    repos = db.execute("""SELECT r.*, o.years FROM repos r JOIN orgs o ON o.slug = r.org_slug
                          WHERE r.p2_done = 1 AND r.complete = 1 ORDER BY r.full_name COLLATE NOCASE""").fetchall()
    for repo in repos:
        years = {int(y) for y in (repo["years"] or "").split(",") if y}
        newest = db.execute("SELECT MAX(opened) FROM prs WHERE repo_id = ?", (repo["id"],)).fetchone()[0]
        since = (rules.parse_time(newest) - timedelta(days=365)).strftime("%Y-%m-%dT%H:%M:%SZ") if newest else ""
        if merges_outside_github(db, repo["id"], since):
            continue
        table = [0, 0, 0, 0]
        if first:
            rows = db.execute("""SELECT opened, outcome30 FROM prs WHERE repo_id = ? AND is_first = 1 AND author_kind = 'person'
                                 AND outcome30 IS NOT NULL AND opened >= ?""", (repo["id"], repo["p2_window_start"] or ""))
        else:
            # Established contributors: the author's first PR here was opened at least ESTABLISHED_DAYS earlier.
            # A plain "not their first PR" would count an applicant's second and third PR of the same season.
            rows = db.execute("""
                SELECT p.opened, CASE p.merged30 WHEN 1 THEN 'merged' ELSE 'not merged' END FROM prs p
                JOIN (SELECT author, MIN(opened) AS began FROM prs WHERE repo_id = ? AND author_kind = 'person' GROUP BY author) f
                  ON f.author = p.author
                WHERE p.repo_id = ? AND p.is_first = 0 AND p.author_kind = 'person' AND p.merged30 IS NOT NULL AND p.opened >= ?
                  AND julianday(p.opened) - julianday(f.began) >= ?""",
                              (repo["id"], repo["id"], repo["p2_window_start"] or "", ESTABLISHED_DAYS))
        for opened, outcome in rows:
            inside = rules.in_application_period(rules.parse_time(opened), periods, years)
            table[(0 if inside else 2) + (0 if outcome == "merged" else 1)] += 1
        out.append({"repo": repo["full_name"], "table": tuple(table)})
    return out


def compare(rows: list[dict]) -> dict:
    """The headline comparison, with the checks the spec asks for."""
    tables = [r["table"] for r in rows]
    both = [r for r in rows if sum(r["table"][:2]) >= MIN_FOR_RATE and sum(r["table"][2:]) >= MIN_FOR_RATE]
    rate_in = [r["table"][0] / sum(r["table"][:2]) for r in both]
    rate_out = [r["table"][2] / sum(r["table"][2:]) for r in both]
    lower = sum(1 for i, o in zip(rate_in, rate_out) if i < o)
    result = {
        "repositories": len(rows),
        "with_10_or_more_in_both": len(both),
        "lower_in_period": lower,
        "higher_or_equal_in_period": len(both) - lower,
        "mean_rate_in_period": sum(rate_in) / len(both) if both else None,
        "mean_rate_outside": sum(rate_out) / len(both) if both else None,
        "combined": mantel_haenszel(tables),
    }
    # Leave each repository out in turn: does any single one decide the result?
    ratios = []
    for i in range(len(tables)):
        left = mantel_haenszel(tables[:i] + tables[i + 1:])
        if left and left["odds_ratio"] is not None:
            ratios.append((left["odds_ratio"], left["p_value"], rows[i]["repo"]))
    if ratios:
        result["leave_one_out"] = {
            "odds_ratio_min": min(ratios)[0], "odds_ratio_max": max(ratios)[0],
            "p_value_max": max(r[1] for r in ratios), "most_influential": max(ratios, key=lambda r: r[1])[2],
        }
    if rows:
        largest = max(range(len(rows)), key=lambda i: sum(tables[i]))
        result["without_largest"] = {"removed": rows[largest]["repo"], **(mantel_haenszel(tables[:largest] + tables[largest + 1:]) or {})}
    return result


def monthly(db: sqlite3.Connection) -> list[dict]:
    """First PRs and how many were merged by day 30, for each calendar month (R5)."""
    rows = db.execute("""SELECT substr(p.opened, 1, 7) AS month, COUNT(*), SUM(p.outcome30 = 'merged')
                         FROM prs p JOIN repos r ON r.id = p.repo_id
                         WHERE r.p2_done = 1 AND r.complete = 1 AND p.is_first = 1 AND p.author_kind = 'person'
                           AND p.outcome30 IS NOT NULL AND p.opened >= r.p2_window_start
                         GROUP BY month ORDER BY month""").fetchall()
    return [{"month": m, "first_prs": n, "merged": k} for m, n, k in rows]


SIZES = ((10, "1 to 10 lines"), (50, "11 to 50 lines"), (200, "51 to 200 lines"), (1000, "201 to 1,000 lines"), (None, "More than 1,000 lines"))
WAITS = ((24, "Within a day"), (168, "Within a week"), (None, "After more than a week"))
NO_REPLY = "No reply from another person"


def size_group(lines: int | None) -> str | None:
    if lines is None:
        return None
    return next(label for top, label in SIZES if top is None or lines <= top)


def wait_group(row: sqlite3.Row) -> str | None:
    """How long the first reply from another person took, counted from when the PR was ready for review."""
    if row["reply7_any"] is None:
        return None                                   # a draft never marked ready has no clock to read (R4)
    if not row["first_reply_at"]:
        return NO_REPLY
    hours = (rules.parse_time(row["first_reply_at"]) - rules.parse_time(row["ready_at"] or row["opened"])).total_seconds() / 3600
    return next(label for top, label in WAITS if top is None or hours <= top)


def in_common(db: sqlite3.Connection) -> dict:
    """First PRs grouped by size and by how fast a reply came, with the share merged in each group.

    The rate shown is the average of repositories that have MIN_FOR_RATE or more
    first PRs in that group, each counted equally, so the busiest repositories do
    not decide it. This describes what happened; it does not show cause.
    """
    rows = db.execute("""SELECT p.repo_id, p.outcome30, p.additions + p.deletions AS lines, p.first_reply_at, p.ready_at, p.opened, p.reply7_any
                         FROM prs p JOIN repos r ON r.id = p.repo_id
                         WHERE r.p2_done = 1 AND r.complete = 1 AND p.is_first = 1 AND p.author_kind = 'person'
                           AND p.outcome30 IS NOT NULL AND p.opened >= r.p2_window_start AND COALESCE(p.state_now, '') != 'GONE'""").fetchall()

    def grouped(pick, labels: list[str]) -> list[dict]:
        per: dict = {}
        for r in rows:
            label = pick(r)
            if label is None:
                continue
            cell = per.setdefault(label, {}).setdefault(r["repo_id"], [0, 0])
            cell[0] += r["outcome30"] == "merged"
            cell[1] += 1
        out = []
        for label in labels:
            cells = list(per.get(label, {}).values())
            rates = [k / n for k, n in cells if n >= MIN_FOR_RATE]
            out.append({"label": label, "first_prs": sum(n for _, n in cells), "merged": sum(k for k, _ in cells),
                        "repositories": len(rates), "mean_rate": round(sum(rates) / len(rates), 4) if rates else None})
        return out

    return {"size": grouped(lambda r: size_group(r["lines"]), [label for _, label in SIZES]),
            "reply": grouped(wait_group, [label for _, label in WAITS] + [NO_REPLY])}


def build(db: sqlite3.Connection, periods: dict) -> dict:
    first = repo_tables(db, periods, first=True)
    returning = repo_tables(db, periods, first=False)
    return {
        "schema": 1,
        "first_prs": compare(first),
        "established_contributors": compare(returning),
        "drop_compared": drop_compared(first, returning),
        "by_month": monthly(db),
        "in_common": in_common(db),
        "per_repository": first,
    }
