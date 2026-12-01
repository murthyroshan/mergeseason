"""Counts for one repository, in the form the design spec asks for (R4, R5, R7)."""
from __future__ import annotations

import sqlite3

from . import outcomes, rules

MIN_FOR_RATE = 10     # R7: no percentage below this many first PRs
_LABELS = {
    "merged": "Merged", "closed_author": "Closed by its author", "closed_other": "Closed by someone else",
    "open_reply": "Open, with a reply", "open_no_reply": "Open, no reply from a person",
    "closed_unknown": "Closed, closer not known",
}


def first_pr_groups(db: sqlite3.Connection, repo: sqlite3.Row, periods: dict, accepted_years: set[int] | None) -> dict[str, list[sqlite3.Row]]:
    """First PRs by people, judged at day 30, split into whole window / in the period / outside it.

    Without the organisation's accepted years the split cannot be made, so only the whole window is returned.
    """
    rows = db.execute("""SELECT * FROM prs WHERE repo_id = ? AND is_first = 1 AND author_kind = 'person'
                         AND outcome30 IS NOT NULL AND opened >= ? ORDER BY opened""",
                      (repo["id"], repo["p2_window_start"] or "")).fetchall()
    groups = {"Whole window": rows}
    if accepted_years is not None:
        inside = [r for r in rows if rules.in_application_period(rules.parse_time(r["opened"]), periods, accepted_years)]
        ids = {r["number"] for r in inside}
        groups["In the application period"] = inside
        groups["Outside it"] = [r for r in rows if r["number"] not in ids]
    return groups


def share(count: int, total: int) -> str:
    """Counts first ("7 of 12"), with a percentage only when the total allows one (R7)."""
    text = f"{count} of {total}"
    return f"{text} ({count / total:.0%})" if total >= MIN_FOR_RATE else text


def render(full_name: str, repo: sqlite3.Row, groups: dict[str, list[sqlite3.Row]]) -> str:
    lines = [full_name]
    if repo["partial_history"]:
        lines.append("  partial history: someone who last contributed long ago may be counted as new")
    if not repo["complete"]:
        lines.append("  INCOMPLETE: the number of PRs collected does not match GitHub's total")
    for title, rows in groups.items():
        total = len(rows)
        lines.append(f"  {title}: {total} first PRs" + ("" if total >= MIN_FOR_RATE or not total else "  (too few to give a rate)"))
        if not total:
            continue
        for key in (*outcomes.OUTCOMES, "closed_unknown"):
            count = sum(1 for r in rows if r["outcome30"] == key)
            if count or key != "closed_unknown":
                lines.append(f"    {_LABELS[key]:32} {share(count, total)}")
        for column, label in (("reply7_member", "Reply from the project in 7 days"), ("reply7_any", "Reply from anyone in 7 days")):
            judged = [r for r in rows if r[column] is not None]
            if judged:
                lines.append(f"    {label:32} {share(sum(r[column] for r in judged), len(judged))}")
    return "\n".join(lines)
