"""Turn data/picks_<year>.csv into a page a person can review: python tools/review_page.py [year]

Rows that need a decision come first. Every repository name links to GitHub.
All text is escaped, because organisation names and reasons come from outside.
"""
import csv
import html
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
year = sys.argv[1] if len(sys.argv) > 1 else "2026"
rows = list(csv.DictReader((ROOT / "data" / f"picks_{year}.csv").open(encoding="utf-8")))

GROUPS = [
    ("Needs your decision", ("needs_review", "not_code", "mirror", "fork", "archived", "unavailable"),
     "The picker could not choose. Find the right repository, or decide the organisation is not covered."),
    ("Picked, but will not be scored", ("too_few_prs", "quiet", "merges_outside"),
     "Check the pick is the organisation's main code. If a busier repository exists, note it."),
    ("Umbrella organisations", ("umbrella",),
     "Listed but not scored in version 1. Check each really is an umbrella for many separate projects."),
    ("Picked and will be scored", ("scored", "override"),
     "Check each is the organisation's main code repository, not a website, plugin list or side project."),
    ("Not on GitHub", ("not_covered", "skipped"),
     "Nothing to do unless you know the code is on GitHub after all."),
]
LABEL = {"needs_review": "needs review", "not_code": "not code", "too_few_prs": "under 20 PRs a year",
         "quiet": "no merges in 90 days", "merges_outside": "merges outside GitHub", "not_covered": "not on GitHub"}

e = html.escape
out = ["<!doctype html><html lang='en'><head><meta charset='utf-8'><title>MergeSeason: repository picks to review</title><style>",
       "body{font:15px/1.5 'Segoe UI',system-ui,sans-serif;background:#0b0e14;color:#e8ecf2;margin:0}",
       ".wrap{max-width:1200px;margin:0 auto;padding:20px 16px 60px}h1{font-size:26px;margin:0 0 6px}",
       "h2{font-size:18px;margin:30px 0 4px}p{color:#aab4c3;margin:2px 0 10px}a{color:#fbbf24}",
       "table{width:100%;border-collapse:collapse;background:#141922;border:1px solid #2a3342}",
       "th{text-align:left;font-size:12px;background:#2a2410;padding:7px 9px}td{padding:7px 9px;border-top:1px solid #2a3342;vertical-align:top}",
       "td.n{text-align:right;white-space:nowrap}.tag{font-size:12px;border:1px solid #7b8698;border-radius:8px;padding:1px 7px;white-space:nowrap}",
       ".how{background:#141922;border:1px solid #2a3342;border-left:4px solid #fbbf24;border-radius:8px;padding:10px 14px;color:#e8ecf2}",
       "small{color:#aab4c3}</style></head><body><div class='wrap'>",
       f"<h1>Repository picks to review: GSoC {e(year)}</h1>",
       f"<p>{len(rows)} organisations. One repository is studied per organisation in version 1.</p>",
       "<div class='how'><b>How to review.</b> For each row, ask: is this the organisation's main code repository? "
       "Click the repository to check. Where it is wrong, write the organisation and the repository that should be used, "
       "with one line saying why. Those corrections go into <code>config/overrides.csv</code>.</div>"]
for title, statuses, hint in GROUPS:
    group = [r for r in rows if r["status"] in statuses]
    if not group:
        continue
    out.append(f"<h2>{e(title)} ({len(group)})</h2><p>{e(hint)}</p><table><tr><th>#</th><th>Organisation</th><th>Picked repository</th>"
               "<th>Status</th><th>PRs in 12 months</th><th>All-time PRs</th><th>Why</th><th>Organisation's own link</th></tr>")
    for i, r in enumerate(group, 1):
        repo = f"<a href='https://github.com/{e(r['repo'])}' rel='noopener'>{e(r['repo'])}</a>" if r["repo"] else "—"
        src = r["source_code"]
        link = f"<a href='{e(src)}' rel='noopener'><small>{e(src[:60])}</small></a>" if src.startswith("https://") else f"<small>{e(src[:60])}</small>"
        out.append(f"<tr><td class='n'>{i}</td><td>{e(r['name'])}<br><small>{e(r['slug'])}</small></td><td>{repo}</td>"
                   f"<td><span class='tag'>{e(LABEL.get(r['status'], r['status']))}</span></td><td class='n'>{e(r['prs_12m'])}</td>"
                   f"<td class='n'>{e(r['pr_total'])}</td><td><small>{e(r['reason'])}</small></td><td>{link}</td></tr>")
    out.append("</table>")
out.append("</div></body></html>")
target = ROOT / "data" / f"picks_review_{year}.html"
target.write_text("\n".join(out), encoding="utf-8")
print(target)
