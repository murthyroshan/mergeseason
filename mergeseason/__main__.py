"""Command line: python -m mergeseason <command>

  orgs  [--year 2026] [--refresh]   fetch Google's list and summarise the source links
  pick  [--year 2026] [--limit N]   choose a repository for each organisation -> data/picks.csv
  collect --repo OWNER/NAME ...     read pull requests into data/mergeseason.db (a trial on named repositories)
  collect --all [--limit N]         the same for every scored pick (only after the picks are reviewed)
  report  [--repo OWNER/NAME ...]   print the counts for collected repositories
  rejudge                           work out every outcome again from the stored pages (after a rule or bot-list change)
  export                            write the files the website reads -> site/data/
  findings                          the period comparison across finished repositories -> data/findings.json
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
from pathlib import Path

from . import collect, export, extras, findings, gh, gsoc, picker, report, store
from .gh import Client, GitHubError

ROOT = Path(__file__).resolve().parent.parent
DATA, CONFIG = ROOT / "data", ROOT / "config"


def main() -> None:
    parser = argparse.ArgumentParser(prog="mergeseason", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("orgs", "pick"):
        p = sub.add_parser(name)
        p.add_argument("--year", type=int, default=2026)
        p.add_argument("--refresh", action="store_true", help="fetch Google's list again instead of using the saved copy")
        if name == "pick":
            p.add_argument("--limit", type=int, default=0, help="only the first N organisations (for a trial run)")
    for name in ("collect", "report", "findings", "rejudge", "export"):
        p = sub.add_parser(name)
        p.add_argument("--year", type=int, default=2026)
        p.add_argument("--repo", action="append", default=[], help="OWNER/NAME; may be given more than once")
        if name == "export":
            p.add_argument("--allow-big-change", action="store_true", help="publish even if the totals moved by more than 20% since the last export")
        if name == "collect":
            p.add_argument("--all", action="store_true", help="every scored pick in data/picks_<year>.csv")
            p.add_argument("--limit", type=int, default=0)
            p.add_argument("--history-only", action="store_true", help="pass 1 only")
            p.add_argument("--shard", default="", help="K/N: take every Nth repository starting at K, so N collectors can run at once (for example 1/2 and 2/2)")
            p.add_argument("--full-detail", action="store_true", help="also read every PR in detail, not only first PRs (about nine times the work)")
            p.add_argument("--hours", type=float, default=0, help="stop cleanly after this many hours (0 = run to the end)")
            p.add_argument("--checkpoint-minutes", type=float, default=60, help="how often to log progress and back up the database")
    p = sub.add_parser("facts", help="read what the export shows from outside our own data: Google's archive and each repository's CONTRIBUTING page")
    p.add_argument("--year", type=int, default=2026)
    p.add_argument("--refresh", action="store_true", help="read everything again instead of keeping the saved copies")
    args = parser.parse_args()
    if args.command == "facts":
        extras.fetch_archive(DATA / "archive", refresh=args.refresh)
        archive = extras.load_archive(DATA / "archive")
        print(f"Google's archive: organisations for {sorted(archive['accepted'])}, projects for {sorted(archive['projects'])}")
        links = extras.fetch_contributing(gh.Client(), sorted(scored_picks(args.year)), DATA / "contributing.json", refresh=args.refresh)
        print(f"CONTRIBUTING pages: {sum(1 for v in links.values() if v)} of {len(links)} repositories have one")
        return
    if args.command in ("collect", "report", "findings", "rejudge", "export"):
        collect_or_report(args)
        return

    orgs = gsoc.fetch_orgs(args.year, DATA, refresh=args.refresh)
    if args.command == "orgs":
        kinds = collections.Counter(gsoc.parse_source(o.get("source_code")).kind for o in orgs)
        print(f"GSoC {args.year}: {len(orgs)} organisations")
        for kind, n in kinds.most_common():
            print(f"  {n:4}  {kind}")
        return

    client = Client(pause=0.4)
    todo = sorted(orgs, key=lambda o: o["name"].lower())[: args.limit or None]
    out = DATA / f"picks_{args.year}.csv"
    rows = picker.pick_all(client, todo, picker.read_umbrellas(CONFIG / "umbrellas.txt"), out)
    rows = picker.apply_overrides(rows, CONFIG / "overrides.csv")
    print()
    for status, n in collections.Counter(r["status"] for r in rows).most_common():
        print(f"  {n:4}  {status}")
    print(f"\n{len(rows)} organisations -> {out}   ({client.calls} GitHub calls)")


def shard(names: list[str], spec: str) -> list[str]:
    """"2/3" takes every third name starting with the second, so several collectors can share a list without overlap."""
    if not spec:
        return names
    k, n = (int(x) for x in spec.split("/"))
    if not 1 <= k <= n:
        raise SystemExit(f"--shard {spec}: use K/N with K from 1 to N")
    return names[k - 1::n]


def picks_file(year: int) -> Path:
    """The picks to use: the reviewed, committed copy in config/ if there is one, else the picker's own output in data/."""
    reviewed = CONFIG / f"picks_{year}.csv"
    return reviewed if reviewed.exists() else DATA / f"picks_{year}.csv"


def scored_picks(year: int) -> dict[str, str]:
    """Repository -> organisation slug, for the scored picks after overrides."""
    with open(picks_file(year), encoding="utf-8", newline="") as fh:
        rows = picker.apply_overrides(list(csv.DictReader(fh)), CONFIG / "overrides.csv")
    return {r["repo"]: r["slug"] for r in rows if r["status"] in ("scored", "override") and r["repo"]}


def collect_or_report(args) -> None:
    periods = json.loads((CONFIG / "periods.json").read_text(encoding="utf-8"))
    db = store.connect(DATA / "mergeseason.db")
    picks = scored_picks(args.year) if picks_file(args.year).exists() else {}
    by_lower = {name.lower(): name for name in picks}

    if args.command == "export":
        with open(picks_file(args.year), encoding="utf-8", newline="") as fh:
            rows = picker.apply_overrides(list(csv.DictReader(fh)), CONFIG / "overrides.csv")
        extra = {"archive": extras.load_archive(DATA / "archive"),
                 "contributing": json.loads(c.read_text(encoding="utf-8")) if (c := DATA / "contributing.json").exists() else {}}
        entries, evidence = export.build(db, rows, gsoc.fetch_orgs(args.year, DATA), periods, extra)
        out = ROOT / "site" / "data"
        if (out / "orgs.json").exists() and not args.allow_big_change:
            published = json.loads((out / "orgs.json").read_text(encoding="utf-8")).get("organisations", [])
            why = export.too_different(published, entries)
            if why:
                raise SystemExit(f"Not published: {why}. The files in {out} are unchanged. "
                                 "If the change is expected, run again with --allow-big-change.")
        export.write(out, entries, evidence, {**findings.build(db, periods), "collection": export.collection_counts(db, entries),
                                             "periods": {k: v for k, v in periods.items() if not k.startswith("_")}})
        for status, n in collections.Counter(e["status"] for e in entries).most_common():
            print(f"  {n:4}  {status}")
        print(f"{len(entries)} organisations, {len(evidence)} with evidence files -> {out}")
        return

    if args.command == "rejudge":
        result = collect.Rejudger(db, store.load_key(DATA / "pseudonym.key")).run()
        print(", ".join(f"{k.replace('_', ' ')}: {v:,}" for k, v in result.items()))
        return

    if args.command == "findings":
        result = findings.build(db, periods)
        (DATA / "findings.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
        for title, key in (("First PRs", "first_prs"), ("Established contributors (first PR at least 180 days earlier)", "established_contributors")):
            c = result[key]
            print(f"{title}: {c['repositories']} repositories, {c['with_10_or_more_in_both']} with 10 or more PRs in both groups")
            if c["with_10_or_more_in_both"]:
                print(f"  merged by day 30, average of repositories: {c['mean_rate_in_period']:.0%} in the period, {c['mean_rate_outside']:.0%} outside")
                print(f"  lower in the period in {c['lower_in_period']} of {c['with_10_or_more_in_both']} repositories")
            m = c["combined"]
            if m and m["odds_ratio"] is not None:
                print(f"  combined odds ratio {m['odds_ratio']:.2f} (below 1 = merged less often in the period), p = {m['p_value']:.3g}, {m['tables_used']} repositories used")
            if c.get("leave_one_out"):
                o = c["leave_one_out"]
                print(f"  leaving each repository out in turn: odds ratio {o['odds_ratio_min']:.2f} to {o['odds_ratio_max']:.2f}, largest p = {o['p_value_max']:.3g}")
        d = result.get("drop_compared")
        if d:
            print(f"Did first PRs drop more? In the {d['repositories']} repositories where both can be compared: odds ratio {d['odds_ratio_first']:.2f} for first PRs, "
                  f"{d['odds_ratio_established']:.2f} for established contributors; ratio {d['ratio']:.2f} (95% range {d['range'][0]:.2f} to {d['range'][1]:.2f}), p = {d['p_value']:.3g}")
        print(f"\nWritten to {DATA / 'findings.json'}")
        return

    if args.command == "report":
        names = args.repo or [r["full_name"] for r in db.execute("SELECT full_name FROM repos ORDER BY full_name COLLATE NOCASE")]
        for name in names:
            repo = db.execute("SELECT * FROM repos WHERE full_name = ? COLLATE NOCASE", (name,)).fetchone()
            if not repo:
                print(f"{name}\n  not collected yet\n")
                continue
            org = db.execute("SELECT years FROM orgs WHERE slug = ?", (repo["org_slug"],)).fetchone()
            years = {int(y) for y in org["years"].split(",") if y} if org else None
            print(report.render(repo["full_name"], repo, report.first_pr_groups(db, repo, periods, years)), "\n")
        return

    if args.repo:
        todo = [by_lower.get(name.lower(), name) for name in args.repo]
    elif args.all:
        todo = sorted(picks, key=str.lower)[: args.limit or None]
        todo = shard(todo, args.shard)
    else:
        raise SystemExit("Name repositories with --repo, or use --all once the picks have been reviewed.")

    # Which years each organisation was accepted (R5), from Google's lists.
    accepted: dict[str, dict] = {}
    for year in sorted(k for k in periods if not k.startswith("_")):
        for org in gsoc.fetch_orgs(int(year), DATA):
            entry = accepted.setdefault(org["slug"], {"name": org["name"], "source": org.get("source_code"), "years": []})
            entry["years"].append(year)
    for slug, entry in accepted.items():
        db.execute("INSERT INTO orgs (slug, name, years, source_code) VALUES (?, ?, ?, ?) "
                   "ON CONFLICT(slug) DO UPDATE SET name = excluded.name, years = excluded.years, source_code = excluded.source_code",
                   (slug, entry["name"], ",".join(entry["years"]), entry["source"]))
    db.commit()

    run = collect.Collector(Client(pause=0.3), db, store.load_key(DATA / "pseudonym.key"), log=lambda text: print(text, flush=True),
                            checkpoint_every=args.checkpoint_minutes * 60, backup_dir=DATA / "checkpoints", max_hours=args.hours)
    status = "ok"
    try:
        for i, name in enumerate(todo, 1):
            print(f"[{i}/{len(todo)}] {name}", flush=True)
            try:
                repo = run.history(name, picks.get(name))
                print(f"    history: {repo['pr_total']:,} PRs" + ("" if repo["complete"] else "  (INCOMPLETE)"), flush=True)
                if not args.history_only:
                    run.detail(repo["full_name"])
                    if args.full_detail:
                        run.detail_all(repo["full_name"])
                    print("    done", flush=True)
            except GitHubError as err:
                status = "failed"
                print(f"    stopped: {err}", flush=True)
            except (collect.SegmentDone, KeyboardInterrupt):
                raise
            except Exception as err:   # recorded and carried past; the repository is retried on the next run
                status = "failed"
                db.rollback()
                print(f"    stopped (unexpected {type(err).__name__}): {err}", flush=True)
    except collect.SegmentDone:
        status = "paused"
        print(f"\nThe {args.hours:g} hours for this run are up. Run the same command again to carry on from here.")
    except KeyboardInterrupt:
        status = "interrupted"
        print("\nStopped. Run the same command again to carry on from here.")
    run.checkpoint()
    run.finish(status)
    print(f"\n{run.indexed:,} PRs added to the history, {run.detailed:,} read in detail, "
          f"{run.client.calls} GitHub calls, {run.points} API points. Status: {status}")


if __name__ == "__main__":
    main()
