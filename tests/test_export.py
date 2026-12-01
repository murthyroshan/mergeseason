"""The published files: what goes in, and what must never go in."""
import csv
import json

from mergeseason import export, findings

from test_outcomes_and_collect import PERIODS, PretendGitHub, run_collection


def collected(tmp_path):
    db, repo, _ = run_collection(tmp_path, PretendGitHub())
    db.execute("INSERT INTO orgs (slug, years) VALUES ('org', '2026')")
    db.execute("UPDATE repos SET org_slug = 'org'")
    picks = [
        {"slug": "org", "name": "Org", "status": "scored", "repo": "org/repo"},
        {"slug": "umb", "name": "An umbrella", "status": "umbrella", "repo": ""},
        {"slug": "git", "name": "Not on GitHub", "status": "not_covered", "repo": ""},
        {"slug": "new", "name": "Not collected yet", "status": "scored", "repo": "other/thing"},
        {"slug": "gone", "name": "=Removed org", "status": "removed", "repo": ""},
    ]
    gsoc = [{"slug": "org", "tech_tags": "['python', 'c']"}]
    return db, picks, gsoc


def test_entries_are_alphabetical_and_each_has_a_status(tmp_path):
    db, picks, gsoc = collected(tmp_path)
    entries, evidence = export.build(db, picks, gsoc, PERIODS)
    assert [e["name"] for e in entries] == sorted(e["name"] for e in entries)
    by = {e["slug"]: e for e in entries}
    assert by["umb"]["status"] == "umbrella" and "periods" not in by["umb"]
    assert by["git"]["note"] == "Code is not on GitHub, so it is not covered"
    assert by["gone"]["note"] == "Removed at the organisation's request" and by["gone"]["repo"] is None
    # R9: a repository that was not collected is "Not available", never zeros.
    assert by["new"]["status"] == "not_available" and "periods" not in by["new"]


def test_a_scored_organisation_has_counts_for_all_three_periods(tmp_path):
    db, picks, gsoc = collected(tmp_path)
    entries, evidence = export.build(db, picks, gsoc, PERIODS)
    org = next(e for e in entries if e["slug"] == "org")
    assert org["tech"] == ["python", "c"] and org["accepted_years"] == [2026]
    assert org["periods"]["all"]["first_prs"] == 2
    assert org["periods"]["in"]["open_reply"] == 1 and org["periods"]["out"]["closed_author"] == 1
    assert org["periods"]["all"]["merge_rate_range"] is None            # two first PRs: no rate, so no range (R7)
    assert org["periods"]["in"]["reply7_project"] == [1, 1]
    # The evidence holds PR numbers, grouped the same way.
    assert evidence["org"] == {"repo": "org/repo", "all": {"closed_author": [2], "open_reply": [3]}, "in": {"open_reply": [3]}, "out": {"closed_author": [2]}}


def test_published_files_hold_no_usernames_and_cannot_run_as_formulas(tmp_path):
    db, picks, gsoc = collected(tmp_path)
    entries, evidence = export.build(db, picks, gsoc, PERIODS)
    out = tmp_path / "site"
    export.write(out, entries, evidence, findings.build(db, PERIODS), generated="2026-12-01T00:00:00Z")
    everything = "".join(p.read_text(encoding="utf-8") for p in out.rglob("*") if p.is_file())
    for login in ("alice", "bob", "carol", "dependabot"):
        assert login not in everything                                   # R10
    pseudonyms = [r[0] for r in db.execute("SELECT DISTINCT author FROM prs WHERE author IS NOT NULL")]
    assert not any(p in everything for p in pseudonyms)                  # not even the coded IDs
    data = json.loads((out / "orgs.json").read_text(encoding="utf-8"))
    assert data["schema"] == 1 and data["generated"] == "2026-12-01T00:00:00Z"
    rows = list(csv.DictReader((out / "orgs.csv").open(encoding="utf-8")))
    assert next(r for r in rows if r["slug"] == "gone")["name"] == "'=Removed org"       # escaped
    assert len([r for r in rows if r["slug"] == "org"]) == 3            # one row per period
    assert (out / "evidence" / "org.json").exists() and not (out / "evidence" / "umb.json").exists()


def test_the_method_page_counts_say_what_was_left_out(tmp_path):
    db, picks, gsoc = collected(tmp_path)
    entries, _ = export.build(db, picks, gsoc, PERIODS)
    counts = export.collection_counts(db, entries)
    assert counts["repositories_chosen"] == 2 and counts["repositories_finished"] == 1
    assert counts["pull_requests_in_history"] == 5
    assert counts["first_prs_judged"] == 2
    assert counts["deleted_accounts"] == 1 and counts["bot_pull_requests"] == 1
    assert counts["no_longer_exist"] == 0 and counts["closer_not_known"] == 0
