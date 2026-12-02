"""Make the two hand-check pages the design spec asks for (section 4).

  python tools/handcheck.py

Writes, into data/ (private, never committed):
  handcheck_outcomes.html    15 random first PRs for each outcome, with what the database says about each
  handcheck_commenters.html  the 50 accounts that comment most, and whether the rules call each one a person or a bot

The second page shows usernames, which is why it stays in data/.
"""
from __future__ import annotations

import collections
import html
import json
import random
import sqlite3
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from mergeseason import outcomes, rules  # noqa: E402
from mergeseason.collect import page_prs  # noqa: E402

DATA = ROOT / "data"
PER_OUTCOME = 15
LABELS = {
    "merged": "Merged by day 30", "closed_author": "Closed by its author by day 30", "closed_other": "Closed by someone else by day 30",
    "open_reply": "Open at day 30, with a reply from another person", "open_no_reply": "Open at day 30, no reply from a person",
}
STYLE = """<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<style>body{font:15px/1.5 system-ui,sans-serif;margin:24px auto;max-width:1000px;padding:0 16px;color:#1b2b4b}
h1{font-size:22px}h2{font-size:17px;margin-top:28px}table{border-collapse:collapse;width:100%}
td,th{border-bottom:1px solid #dde3ee;padding:6px 8px;text-align:left;vertical-align:top}th{background:#f3f6fb}
.bot{color:#b3261e;font-weight:600}.note{color:#56657f}code{background:#f3f6fb;padding:1px 4px;border-radius:4px}</style>"""


def day(text: str | None) -> str:
    return text[:10] if text else "-"


def outcomes_page(db: sqlite3.Connection, seed: int = 2026) -> str:
    rng = random.Random(seed)       # a fixed seed, so the same sample can be drawn again
    parts = [STYLE, "<title>Hand check: outcomes</title><h1>Hand check: 15 first PRs for each outcome</h1>",
             "<p class=note>Open each link and check that GitHub agrees with the row. "
             "Every outcome is judged as it stood 30 days after the PR was opened, so a PR merged on day 45 is correctly listed as open.</p>"]
    for key in outcomes.OUTCOMES:
        rows = db.execute("""SELECT r.full_name, p.* FROM prs p JOIN repos r ON r.id = p.repo_id
                             WHERE p.is_first = 1 AND p.author_kind = 'person' AND p.outcome30 = ? AND r.p2_done = 1
                               AND p.opened >= r.p2_window_start ORDER BY r.full_name, p.number""", (key,)).fetchall()
        sample = rng.sample(rows, min(PER_OUTCOME, len(rows)))
        parts.append(f"<h2>{LABELS[key]} <span class=note>({len(sample)} of {len(rows):,})</span></h2>")
        parts.append("<table><tr><th>Pull request</th><th>Opened</th><th>Day 30</th><th>Merged</th><th>Closed</th><th>Closed by</th><th>First reply from a person</th><th>Correct?</th></tr>")
        for r in sample:
            url = f"https://github.com/{r['full_name']}/pull/{r['number']}"
            day30 = (rules.parse_time(r["opened"]) + outcomes.JUDGED_AFTER).strftime("%Y-%m-%d")
            parts.append(f"<tr><td><a href='{url}' target=_blank rel=noopener>{html.escape(r['full_name'])} #{r['number']}</a></td>"
                         f"<td>{day(r['opened'])}</td><td>{day30}</td><td>{day(r['merged_at'])}</td><td>{day(r['closed_at'])}</td>"
                         f"<td>{r['closed_by'] or '-'}</td><td>{day(r['first_reply_at'])}</td><td>&#9744;</td></tr>")
        parts.append("</table>")
    return "\n".join(parts)


def commenters_page(db: sqlite3.Connection, top: int = 50) -> str:
    counts: collections.Counter = collections.Counter()
    types: dict[str, str] = {}
    for (blob,) in db.execute("SELECT body FROM raw_pages WHERE pass = 2"):
        for pr in page_prs(json.loads(zlib.decompress(blob))):
            for node in (pr.get("replies") or {}).get("nodes", []):
                who = (node or {}).get("author") or {}
                if who.get("login"):
                    counts[who["login"]] += 1
                    types[who["login"]] = who.get("__typename") or ""
    parts = [STYLE, "<title>Hand check: commenters</title><h1>Hand check: the 50 most frequent commenters</h1>",
             "<p class=note>For each account, check that the rules have it right. A bot listed as a person would be counted as a human reply. "
             "Any that are wrong are added to the known list in <code>mergeseason/rules.py</code>, and the outcomes are re-judged. "
             "Counts come from the first comments and reviews of each pull request read in detail.</p>",
             "<p class=note><b>Reading the two columns.</b> GitHub says <i>Bot</i> only for apps. Many bots are ordinary accounts, which GitHub calls <i>User</i>, "
             "so <i>User</i> next to <i>bot</i> is expected and is what the rules are for. Rows where the rules say <i>bot</i> need no check. "
             "Check only the rows where the rules say <i>person</i>.</p>",
             "<table><tr><th>#</th><th>Account</th><th>Comments</th><th>GitHub says</th><th>The rules say</th><th>Correct?</th></tr>"]
    for i, (login, n) in enumerate(counts.most_common(top), 1):
        kind = rules.author_kind(login, types[login])
        # A GitHub App ("Bot") has no profile page; its page is under /apps/.
        url = f"https://github.com/{'apps/' if types[login] == 'Bot' else ''}{html.escape(login)}"
        parts.append(f"<tr><td>{i}</td><td><a href='{url}' target=_blank rel=noopener>{html.escape(login)}</a></td>"
                     f"<td>{n:,}</td><td>{html.escape(types[login])}</td><td class='{'bot' if kind == 'bot' else ''}'>{kind}</td><td>&#9744;</td></tr>")
    parts.append("</table>")
    return "\n".join(parts)


def main() -> None:
    db = sqlite3.connect(f"file:{DATA / 'mergeseason.db'}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    for name, page in (("handcheck_outcomes.html", outcomes_page(db)), ("handcheck_commenters.html", commenters_page(db))):
        (DATA / name).write_text(page, encoding="utf-8")
        print(DATA / name)


if __name__ == "__main__":
    main()
