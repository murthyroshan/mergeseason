"""The facts beside the figures: what is passed on from Google's list, and the plain counts from our own data."""
import json

from mergeseason import export, extras, findings, store

from test_export import collected
from test_outcomes_and_collect import PERIODS


# --- links: only ordinary web addresses are passed on ---------------------------------------------------------------

def test_only_plain_web_addresses_are_passed_on():
    assert extras.link("https://example.org/ideas") == "https://example.org/ideas"
    assert extras.link("  http://example.org  ") == "http://example.org"
    for bad in ("mentor@example.org", "mailto:mentor@example.org", "javascript:alert(1)", "ftp://example.org", "example.org",
                "https://exa mple.org", "https://example.org/<script>", "https://user@evil.example/", None, 7, "https://" + "a" * 400):
        assert extras.link(bad) is None, bad


def test_a_mentors_email_address_never_reaches_the_page():
    org = {"tagline": "  Maps for everyone  ", "categories": ["Web", "Data"], "ideas_link": "https://example.org/ideas",
           "website_url": "https://example.org", "contributor_guidance_url": "", "ai_policy_url": "",
           "contact_links": [{"name": "email", "value": "mentor@example.org"}],
           "direct_comm_methods": [{"name": "email", "value": "mentor@example.org"}, {"name": "chat", "value": "https://chat.example.org"},
                                   {"name": "mailingList", "value": "dev@lists.example.org"}, {"name": "mailingList", "value": "https://lists.example.org/dev"}]}
    facts = extras.org_facts(org)
    assert facts["tagline"] == "Maps for everyone" and facts["categories"] == ["Web", "Data"]
    assert facts["links"] == {"ideas": "https://example.org/ideas", "website": "https://example.org", "guide": None,
                              "chat": ["https://chat.example.org"], "mailing_list": ["https://lists.example.org/dev"], "ai_policy": None}
    assert "mentor@example.org" not in json.dumps(facts) and "dev@lists.example.org" not in json.dumps(facts)


def test_an_organisation_with_nothing_filled_in_gives_blanks_not_errors():
    facts = extras.org_facts({})
    assert facts["tagline"] is None and facts["categories"] == [] and facts["links"]["chat"] == [] and facts["links"]["ideas"] is None


# --- Google's archive -----------------------------------------------------------------------------------------------

def test_years_accepted_and_projects_come_from_the_saved_archive_pages(tmp_path):
    (tmp_path / "orgs_2025.json").write_text(json.dumps([{"slug": "org"}, {"slug": "other"}]), encoding="utf-8")
    (tmp_path / "orgs_2026.json").write_text(json.dumps([{"slug": "org"}, {"slug": "new"}]), encoding="utf-8")
    (tmp_path / "projects_2025.json").write_text(json.dumps([{"organization_slug": "org"}] * 3 + [{"organization_slug": "other"}]), encoding="utf-8")
    (tmp_path / "projects_2026.json").write_text(json.dumps([{"organization_slug": "org"}]), encoding="utf-8")
    archive = extras.load_archive(tmp_path)
    assert extras.history(archive, "org") == {"years_checked": [2025, 2026], "years_accepted": [2025, 2026], "projects_completed": {"2025": 3, "2026": 1}}
    # Accepted in 2026 with nothing completed is 0 for 2026; 2025, when it was not accepted, is left out and not shown as 0.
    assert extras.history(archive, "new") == {"years_checked": [2025, 2026], "years_accepted": [2026], "projects_completed": {"2026": 0}}


def test_without_the_archive_the_history_is_empty_not_invented(tmp_path):
    assert extras.history(extras.load_archive(tmp_path), "org") == {"years_checked": [], "years_accepted": [], "projects_completed": None}


# --- our own data ---------------------------------------------------------------------------------------------------

def repo_with(tmp_path, rows, maintainers=0):
    """A repository whose window starts on 1 Dec 2024. rows: (number, author, opened, outcome, lines, reply, first)."""
    db = store.connect(tmp_path / "f.db")
    repo = store.repo_row(db, "org/repo", "org")
    db.execute("UPDATE repos SET p2_window_start = '2024-12-01T00:00:00Z' WHERE id = ?", (repo["id"],))
    for number, author, opened, outcome, lines, reply, first in rows:
        db.execute("""INSERT INTO prs (repo_id, number, author, author_kind, opened, is_first, outcome30, additions, deletions, first_reply_at)
                      VALUES (?, ?, ?, 'person', ?, ?, ?, ?, 0, ?)""", (repo["id"], number, author, opened, first, outcome, lines, reply))
    for n in range(maintainers):
        db.execute("INSERT INTO maintainers VALUES (?, ?)", (repo["id"], "m%d" % n))
    return db, db.execute("SELECT * FROM repos").fetchone()


def test_figures_are_withheld_when_fewer_than_ten_pull_requests_are_behind_them(tmp_path):
    rows = [(n, "a%d" % n, "2025-06-01T00:00:00Z", "merged", 10 * n, "2025-06-01T05:00:00Z", 1) for n in range(1, 10)]     # nine
    db, repo = repo_with(tmp_path, rows)
    facts = extras.repo_facts(db, repo, PERIODS, {2026})
    assert facts["merged_size"] == {"median_lines": None, "of": 9}                 # R7: the count is shown, the figure is not
    assert facts["first_reply"]["median_hours"] is None and facts["came_back"] is None


def test_size_reply_time_and_who_came_back_are_plain_counts(tmp_path):
    # Eleven people whose first PR was merged; sizes 10..110 lines; each got a reply after 5 hours.
    rows = [(n, "a%d" % n, "2025-06-01T00:00:00Z", "merged", 10 * n, "2025-06-01T05:00:00Z", 1) for n in range(1, 12)]
    rows += [(20, "a1", "2025-07-01T00:00:00Z", None, 5, None, 0),                 # a1 came back within 180 days
             (21, "a2", "2026-03-01T00:00:00Z", None, 5, None, 0),                 # a2 came back, but 9 months later: not counted
             (22, "late", "2026-10-01T00:00:00Z", "merged", 500, None, 1),         # too recent to know whether they will come back
             (23, "z", "2026-11-20T00:00:00Z", None, 1, None, 0)]                  # the newest PR in the repository
    db, repo = repo_with(tmp_path, rows, maintainers=4)
    facts = extras.repo_facts(db, repo, PERIODS, {2026})
    assert facts["merged_size"] == {"median_lines": 65, "of": 12}                  # the median of 10..110 and 500
    assert facts["first_reply"] == {"median_hours": 5.0, "replied": 11, "of": 12}
    assert facts["came_back"] == [1, 11] and facts["came_back_days"] == 180       # "late" is left out of the eleven
    assert facts["people_who_merge"] == 4


def test_how_busy_the_period_gets_is_first_prs_in_the_period_next_to_the_twelve_weeks_before(tmp_path):
    rows = [(1, "a", "2026-02-20T00:00:00Z", "merged", 1, None, 1), (2, "b", "2026-03-30T00:00:00Z", "merged", 1, None, 1),   # in the period
            (3, "c", "2026-01-10T00:00:00Z", "merged", 1, None, 1),                # in the twelve weeks before
            (4, "d", "2025-06-01T00:00:00Z", "merged", 1, None, 1),                # long before: in neither
            (5, "a", "2026-03-01T00:00:00Z", "merged", 1, None, 0)]                # not a first PR
    db, repo = repo_with(tmp_path, rows)
    facts = extras.repo_facts(db, repo, PERIODS, {2026})
    assert facts["surge"] == {"2026": {"in_period": 2, "weeks": 5.7, "before": 1, "weeks_before": 12}}
    # A year the organisation was not accepted in has no period for it.
    assert extras.repo_facts(db, repo, PERIODS, set())["surge"] is None


def test_no_comparison_when_the_window_does_not_reach_twelve_weeks_before_the_period(tmp_path):
    db, repo = repo_with(tmp_path, [(1, "a", "2026-02-20T00:00:00Z", "merged", 1, None, 1)])
    db.execute("UPDATE repos SET p2_window_start = '2026-01-15T00:00:00Z'")
    repo = db.execute("SELECT * FROM repos").fetchone()
    assert extras.repo_facts(db, repo, PERIODS, {2026})["surge"] is None


# --- in the published file ------------------------------------------------------------------------------------------

def test_the_export_carries_the_new_facts_and_a_removed_organisation_carries_none(tmp_path):
    db, picks, gsoc = collected(tmp_path)
    gsoc[0].update(tagline="A tagline", direct_comm_methods=[{"name": "email", "value": "mentor@example.org"}])
    extra = {"archive": {"accepted": {2026: {"org"}}, "projects": {2026: {"org": 2}}}, "contributing": {"org/repo": "https://github.com/org/repo/blob/main/CONTRIBUTING.md"}}
    entries, _ = export.build(db, picks, gsoc, PERIODS, extra)
    by = {e["slug"]: e for e in entries}
    org = by["org"]
    assert org["about"]["tagline"] == "A tagline" and org["gsoc"]["years_accepted"] == [2026] and org["gsoc"]["projects_completed"] == {"2026": 2}
    assert org["facts"]["contributing"].endswith("CONTRIBUTING.md") and set(org["by_year"]) == {"2026"}
    assert org["by_year"]["2026"]["first_prs"] == org["periods"]["in"]["first_prs"]
    assert "about" in by["umb"] and "facts" not in by["umb"]                       # no figures, but the official links still help
    assert "about" not in by["gone"] and "gsoc" not in by["gone"]                  # R10: removed means removed
    assert "mentor@example.org" not in json.dumps(entries)
    # Without the outside facts the export still works, and says nothing rather than something wrong.
    plain, _ = export.build(db, picks, gsoc, PERIODS)
    assert next(e for e in plain if e["slug"] == "org")["facts"]["contributing"] is None


def test_the_minimum_is_the_same_one_the_merge_rates_use():
    assert findings.MIN_FOR_RATE == 10
