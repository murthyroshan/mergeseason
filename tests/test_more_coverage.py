"""Tests for the parts that had none: the GitHub client, the database, the less common paths of the
collector, the report, and the hand-check pages. Each states what must hold, then checks it."""
import importlib.util
import sqlite3
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from mergeseason import __main__ as cli
from mergeseason import collect, export, findings, gh, report, store

from test_outcomes_and_collect import PERIODS, PretendGitHub, at, comment, run_collection

NOW = at("2026-11-30T00:00:00")


# --- the GitHub client -----------------------------------------------------------

def scripted(monkeypatch, answers):
    """A client whose network call returns (or raises) the given answers in turn, and never really waits."""
    client = gh.Client()
    client.token = "not-a-real-token"
    waits = []
    monkeypatch.setattr(gh.time, "sleep", waits.append)
    queue = iter(answers)

    def post(query):
        answer = next(queue)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(client, "_post", post)
    return client, waits


def test_a_good_answer_is_returned_after_one_call(monkeypatch):
    client, waits = scripted(monkeypatch, [{"data": {"ok": 1}}])
    assert client.query("{ ok }") == {"ok": 1}
    assert client.calls == 1 and waits == []


def test_a_partial_answer_is_never_accepted(monkeypatch):
    # R9: data with errors beside it could hide a missing value, so it is retried and then refused.
    partial = {"data": {"repository": None}, "errors": [{"type": "SOMETHING", "message": "timeout"}]}
    client, waits = scripted(monkeypatch, [partial] * 6)
    with pytest.raises(gh.GitHubError):
        client.query("{ x }")
    assert client.calls == 6


def test_something_that_does_not_exist_is_not_retried(monkeypatch):
    client, waits = scripted(monkeypatch, [{"data": {"repository": None}, "errors": [{"type": "NOT_FOUND"}]}])
    with pytest.raises(gh.NotFound):
        client.query("{ x }")
    assert client.calls == 1


def test_a_network_fault_or_a_garbled_answer_is_retried(monkeypatch):
    client, waits = scripted(monkeypatch, [urllib.error.URLError("no route"), ValueError("cut off"), {"data": {"ok": 1}}])
    assert client.query("{ ok }") == {"ok": 1}
    assert client.calls == 3 and all(w < 60 for w in waits)


def test_being_told_to_slow_down_means_waiting_minutes_not_seconds(monkeypatch):
    slow = urllib.error.HTTPError("https://api.github.com/graphql", 403, "Forbidden", {}, None)
    client, waits = scripted(monkeypatch, [slow, {"data": {"ok": 1}}])
    assert client.query("{ ok }") == {"ok": 1}
    assert max(waits) >= 120


def test_a_caller_can_ask_for_fewer_attempts(monkeypatch):
    client, waits = scripted(monkeypatch, [urllib.error.URLError("down")] * 6)
    with pytest.raises(gh.GitHubError):
        client.query("{ x }", retries=2)
    assert client.calls == 2


# --- the database ------------------------------------------------------------------

def test_a_pseudonym_is_stable_ignores_case_and_depends_on_the_key():
    key = b"k" * 32
    assert store.pseudonym(key, "Alice") == store.pseudonym(key, "alice")
    assert store.pseudonym(key, "alice") != store.pseudonym(b"z" * 32, "alice")
    assert "alice" not in store.pseudonym(key, "alice") and len(store.pseudonym(key, "alice")) == 20
    assert store.pseudonym(key, None) is None                      # a deleted account has no name to code


def test_the_key_is_made_once_and_then_reused(tmp_path):
    first = store.load_key(tmp_path / "deep" / "pseudonym.key")
    assert len(first) == 32 and store.load_key(tmp_path / "deep" / "pseudonym.key") == first


def test_a_database_made_by_an_older_version_gains_the_new_columns(tmp_path):
    old = sqlite3.connect(tmp_path / "old.db")
    old.execute("CREATE TABLE repos (id INTEGER PRIMARY KEY, full_name TEXT UNIQUE, org_slug TEXT, p1_done INTEGER, p2_done INTEGER)")
    old.execute("CREATE TABLE prs (repo_id INTEGER, number INTEGER, author TEXT, author_kind TEXT, opened TEXT, PRIMARY KEY (repo_id, number))")
    old.execute("INSERT INTO prs VALUES (1, 7, 'x', 'person', '2026-01-01T00:00:00Z')")
    old.commit()
    old.close()
    db = store.connect(tmp_path / "old.db")
    assert {"merged30", "seen_at"} <= {r[1] for r in db.execute("PRAGMA table_info(prs)")}
    assert {"full_cursor", "full_done", "m_done"} <= {r[1] for r in db.execute("PRAGMA table_info(repos)")}
    assert db.execute("SELECT number FROM prs").fetchone()[0] == 7       # nothing already stored was lost


def test_merged_by_day_30_is_yes_no_or_too_young_to_say(tmp_path):
    db = store.connect(tmp_path / "m.db")
    rows = [   # number, opened, merged, last read
        (1, "2026-01-01T00:00:00Z", "2026-01-20T00:00:00Z", "2026-06-01T00:00:00Z"),   # merged on day 19
        (2, "2026-01-01T00:00:00Z", "2026-02-15T00:00:00Z", "2026-06-01T00:00:00Z"),   # merged on day 45: not by day 30
        (3, "2026-01-01T00:00:00Z", None, "2026-06-01T00:00:00Z"),                       # never merged
        (4, "2026-05-20T00:00:00Z", None, "2026-06-01T00:00:00Z"),                       # only 12 days old when read
        (5, "2026-05-20T00:00:00Z", "2026-05-25T00:00:00Z", "2026-06-01T00:00:00Z"),   # young and already merged: still too young, or recent weeks would look all-merged
    ]
    for number, opened, merged, seen in rows:
        db.execute("INSERT INTO prs (repo_id, number, opened, merged_at, seen_at) VALUES (1, ?, ?, ?, ?)", (number, opened, merged, seen))
    store.set_merged30(db, 1)
    assert dict(db.execute("SELECT number, merged30 FROM prs")) == {1: 1, 2: 0, 3: 0, 4: None, 5: None}


# --- less common paths of the collector -----------------------------------------------

def collector(db, github, **options):
    return collect.Collector(github, db, b"k" * 32, now=NOW, log=lambda *_: None, **options)


def test_a_very_large_repository_is_read_only_so_far_back_and_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(collect, "MAX_HISTORY_PAGES", 1)          # the pretend repository has 3 pages
    db, repo, after_history = run_collection(tmp_path, PretendGitHub())
    assert after_history["partial_history"] == 1 and after_history["complete"] == 1
    assert db.execute("SELECT COUNT(*) FROM prs").fetchone()[0] == 2
    # The stated limit (R3): alice's earlier PR was not read, so her later one is counted as her first.
    assert db.execute("SELECT is_first FROM prs WHERE number = 4").fetchone()[0] == 1
    assert "partial history" in report.render("org/repo", after_history, report.first_pr_groups(db, after_history, PERIODS, {2026}))


def test_pull_requests_opened_since_the_last_run_are_added(tmp_path):
    db, repo, _ = run_collection(tmp_path, PretendGitHub())

    class OneMore(PretendGitHub):
        PRS = [(6, "2026-06-01T00:00:00Z", "dana")] + PretendGitHub.PRS
        DETAIL = {**PretendGitHub.DETAIL, 6: dict()}

    again = collector(db, OneMore()).history("org/repo")
    assert again["pr_total"] == 6 and again["complete"] == 1
    assert db.execute("SELECT COUNT(*) FROM prs").fetchone()[0] == 6
    assert db.execute("SELECT is_first, author_kind FROM prs WHERE number = 6").fetchone()[:] == (1, "person")
    # The next detail pass reads only the first PR that is new, not the ones already judged.
    github = OneMore()
    collector(db, github).detail("org/repo")
    assert github.batches == [[6]]
    assert db.execute("SELECT outcome30 FROM prs WHERE number = 6").fetchone()[0] == "open_no_reply"


def test_the_collector_waits_when_the_hourly_allowance_is_nearly_used(tmp_path, monkeypatch):
    waits = []
    monkeypatch.setattr(collect.time, "sleep", waits.append)
    soon = (datetime.now(timezone.utc) + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")

    class NearlyOut(PretendGitHub):
        def query(self, text, retries=None):
            answer = super().query(text)
            answer["rateLimit"] = {"cost": 1, "remaining": 20, "resetAt": soon}
            return answer

    run_collection(tmp_path, NearlyOut())
    assert waits and all(200 < w < 400 for w in waits)             # until the reset, plus a small margin


def test_the_optional_full_pass_reads_every_pull_request_in_the_window(tmp_path):
    db, repo, _ = run_collection(tmp_path, PretendGitHub())
    assert db.execute("SELECT COUNT(*) FROM prs WHERE detail_at IS NOT NULL").fetchone()[0] == 2     # first PRs only
    collector(db, PretendGitHub()).detail_all("org/repo")
    rows = {r["number"]: r for r in db.execute("SELECT * FROM prs")}
    assert [n for n in sorted(rows) if rows[n]["detail_at"]] == [2, 3, 4, 5]
    assert rows[4]["outcome30"] == "merged" and rows[1]["detail_at"] is None                          # outside the window
    assert db.execute("SELECT full_done FROM repos").fetchone()[0] == 1


def test_a_history_read_before_mergers_were_recorded_is_topped_up(tmp_path):
    db, repo, _ = run_collection(tmp_path, PretendGitHub())
    assert db.execute("SELECT COUNT(*) FROM maintainers").fetchone()[0] == 0
    db.execute("UPDATE repos SET m_done = 0")                       # as left by an older version

    class CarolMerges(PretendGitHub):
        MERGER = "carol"

    collector(db, CarolMerges()).history("org/repo")
    assert db.execute("SELECT COUNT(*), MAX(m_done) FROM maintainers, repos").fetchone()[:] == (1, 1)


class LongThread(PretendGitHub):
    """Bob's first PR has more replies than fit on the first page: a bot first, then a project member on the next page."""

    def query(self, text, retries=None):
        if "replies: timelineItems(first: 100" in text:
            self.follow_ups += 1
            return {"rateLimit": {"cost": 1, "remaining": 4999, "resetAt": "2030-01-01T00:00:00Z"},
                    "repository": {"pullRequest": {"replies": {"pageInfo": {"hasNextPage": False, "endCursor": None},
                                                               "nodes": [comment("2026-03-04T00:00:00Z", "carol", "MEMBER")]}}}}
        answer = super().query(text)
        pr = answer["repository"].get("p3")
        if pr:
            pr["replies"] = {"pageInfo": {"hasNextPage": True, "endCursor": "c1"}, "nodes": [comment("2026-03-01T00:05:00Z", "codecov[bot]", kind="Bot")]}
        return answer

    follow_ups = 0


def test_a_long_thread_is_followed_until_a_person_replies(tmp_path):
    github = LongThread()
    db, repo, _ = run_collection(tmp_path, github)
    assert github.follow_ups == 1
    assert db.execute("SELECT outcome30, reply7_member FROM prs WHERE number = 3").fetchone()[:] == ("open_reply", 1)
    assert db.execute("SELECT COUNT(*) FROM raw_pages WHERE pass = 3").fetchone()[0] == 1            # kept, so it can be re-judged


def test_rejudging_reaches_the_same_answer_from_the_stored_pages_alone(tmp_path):
    db, repo, _ = run_collection(tmp_path, LongThread())
    before = db.execute("SELECT number, outcome30, reply7_any, reply7_member, closed_by, first_reply_at FROM prs ORDER BY number").fetchall()
    result = collect.Rejudger(db, b"k" * 32, log=lambda *_: None).run()
    after = db.execute("SELECT number, outcome30, reply7_any, reply7_member, closed_by, first_reply_at FROM prs ORDER BY number").fetchall()
    assert [tuple(r) for r in before] == [tuple(r) for r in after]
    assert result["changed"] == 0 and result["follow_up_pages_missing"] == 0


def test_a_missing_follow_up_page_is_counted_not_hidden(tmp_path):
    db, repo, _ = run_collection(tmp_path, LongThread())
    db.execute("DELETE FROM raw_pages WHERE pass = 3")
    assert collect.Rejudger(db, b"k" * 32, log=lambda *_: None).run()["follow_up_pages_missing"] == 1


# --- the report, the comparison and the export, on awkward repositories ------------------

def test_the_report_gives_counts_and_no_percentages_for_a_handful(tmp_path):
    db, repo, _ = run_collection(tmp_path, PretendGitHub())
    text = report.render("org/repo", repo, report.first_pr_groups(db, repo, PERIODS, {2026}))
    assert "Whole window: 2 first PRs  (too few to give a rate)" in text
    assert "1 of 2" in text and "%" not in text
    assert "In the application period: 1 first PRs" in text


def test_figures_by_month(tmp_path):
    db, repo, _ = run_collection(tmp_path, PretendGitHub())
    assert findings.monthly(db) == [{"month": "2025-06", "first_prs": 1, "merged": 0}, {"month": "2026-03", "first_prs": 1, "merged": 0}]


def awkward(tmp_path):
    db, repo, _ = run_collection(tmp_path, PretendGitHub())
    db.execute("INSERT INTO orgs (slug, years) VALUES ('org', '2026')")
    db.execute("UPDATE repos SET org_slug = 'org'")
    picks = [{"slug": "org", "name": "Org", "status": "scored", "repo": "org/repo"}]
    return db, picks


def test_a_project_that_merges_outside_github_is_left_out_of_the_comparison_and_shows_no_figures(tmp_path):
    db, picks = awkward(tmp_path)
    for i in range(25):       # 25 more PRs from people, all closed without a recorded merge
        db.execute("INSERT INTO prs (repo_id, number, author, author_kind, opened, closed_at) VALUES (1, ?, ?, 'person', '2026-04-10T00:00:00Z', '2026-04-12T00:00:00Z')",
                   (100 + i, f"p{i}"))
    assert findings.repo_tables(db, PERIODS, first=True) == []
    entry = export.build(db, picks, [], PERIODS)[0][0]
    assert entry["status"] == "merges_outside" and "periods" not in entry
    assert entry["note"] == "This project merges outside GitHub, so its figures are not shown"


def test_a_repository_closed_to_outside_pull_requests_is_shown_as_the_maintainers_choice(tmp_path):
    db, picks = awkward(tmp_path)
    db.execute("UPDATE repos SET pr_policy = 'COLLABORATORS_ONLY'")
    entries, evidence = export.build(db, picks, [], PERIODS)
    assert entries[0]["status"] == "closed" and "periods" not in entries[0] and evidence == {}


def test_a_repository_whose_count_does_not_match_github_is_not_published(tmp_path):
    db, picks = awkward(tmp_path)
    db.execute("UPDATE repos SET complete = 0")                     # R9
    entries, evidence = export.build(db, picks, [], PERIODS)
    assert entries[0]["status"] == "not_available" and evidence == {}
    assert findings.repo_tables(db, PERIODS) == []


# --- the command line --------------------------------------------------------------------

def test_shards_cover_every_repository_exactly_once():
    names = [f"r{i}" for i in range(11)]
    parts = [cli.shard(names, f"{k}/3") for k in (1, 2, 3)]
    assert sorted(sum(parts, [])) == sorted(names)
    assert not set(parts[0]) & set(parts[1]) and cli.shard(names, "") == names


def test_the_collection_list_follows_the_overrides(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    (tmp_path / "config").mkdir()
    (tmp_path / "data" / "picks_2026.csv").write_text(
        "slug,name,status,repo,reason\na,A,scored,acme/side,x\nb,B,scored,beta/main,x\nc,C,umbrella,,x\nd,D,needs_review,,x\n", encoding="utf-8")
    (tmp_path / "config" / "overrides.csv").write_text(
        "slug,action,repo,reason\na,use,acme/main,the main repository\nb,skip,,not one project\nd,use,delta/app,found by hand\n", encoding="utf-8")
    monkeypatch.setattr(cli, "DATA", tmp_path / "data")
    monkeypatch.setattr(cli, "CONFIG", tmp_path / "config")
    assert cli.scored_picks(2026) == {"acme/main": "a", "delta/app": "d"}


# --- the hand-check pages ----------------------------------------------------------------

def test_the_hand_check_pages_link_to_github_and_only_the_private_one_names_accounts(tmp_path):
    spec = importlib.util.spec_from_file_location("handcheck", Path(__file__).parent.parent / "tools" / "handcheck.py")
    handcheck = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(handcheck)
    db, repo, _ = run_collection(tmp_path, PretendGitHub())
    page = handcheck.outcomes_page(db)
    assert "https://github.com/org/repo/pull/3" in page and "https://github.com/org/repo/pull/2" in page
    assert "bob" not in page and "alice" not in page
    people = handcheck.commenters_page(db)
    assert "carol" in people and "codecov[bot]" in people           # this page is for checking accounts, and stays in data/


# --- the daily refresh ----------------------------------------------------------------------

class Day1(PretendGitHub):
    """As seen on 30 Nov 2026: erin opened her first PR 12 days ago and it is still open."""
    PRS = [(6, "2026-11-18T00:00:00Z", "erin")] + PretendGitHub.PRS
    DETAIL = {**PretendGitHub.DETAIL, 6: dict()}


class Day25(Day1):
    """Twenty-five days later: it was merged on 20 November, two days after it was opened."""
    DETAIL = {**Day1.DETAIL, 6: dict(merged="2026-11-20T00:00:00Z")}


def test_a_first_pr_too_young_to_judge_is_left_until_it_reaches_day_30_then_read_once(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "now_text", lambda: "2026-11-30T00:00:00Z")
    db = store.connect(tmp_path / "test.db")
    first = Day1()
    run = collector(db, first)
    run.history("org/repo")
    run.detail("org/repo")
    assert [6] not in first.batches and all(6 not in b for b in first.batches)        # 12 days old: not read in detail yet
    assert db.execute("SELECT merged30, outcome30 FROM prs WHERE number = 6").fetchone()[:] == (None, None)

    monkeypatch.setattr(store, "now_text", lambda: "2026-12-25T00:00:00Z")
    later = Day25()
    run = collect.Collector(later, db, b"k" * 32, now=at("2026-12-25T00:00:00"), log=lambda *_: None)
    run.history("org/repo")
    run.detail("org/repo")
    assert later.batches == [[6]]                                                      # only the one that came of age
    assert db.execute("SELECT merged30, outcome30 FROM prs WHERE number = 6").fetchone()[:] == (1, "merged")

    again = Day25()
    run = collect.Collector(again, db, b"k" * 32, now=at("2026-12-26T00:00:00"), log=lambda *_: None)
    run.history("org/repo")
    run.detail("org/repo")
    assert again.batches == []                                                         # nothing left to read the next day


def test_a_change_of_state_since_the_last_run_is_picked_up_even_when_no_new_pr_was_opened(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "now_text", lambda: "2026-11-30T00:00:00Z")
    db = store.connect(tmp_path / "test.db")
    collector(db, Day1()).history("org/repo")
    assert db.execute("SELECT state_now FROM prs WHERE number = 6").fetchone()[0] == "OPEN"
    monkeypatch.setattr(store, "now_text", lambda: "2026-12-25T00:00:00Z")
    collect.Collector(Day25(), db, b"k" * 32, now=at("2026-12-25T00:00:00"), log=lambda *_: None).history("org/repo")
    assert db.execute("SELECT state_now, merged30 FROM prs WHERE number = 6").fetchone()[:] == ("MERGED", 1)


def entry(first_prs):
    return {"periods": {"all": {"first_prs": first_prs}}}


def test_an_export_that_differs_from_the_published_one_by_more_than_a_fifth_is_held_back():
    published = [entry(100), entry(100), entry(100), entry(100), entry(100)]
    assert export.too_different(published, [entry(100)] * 5) is None
    assert export.too_different(published, [entry(110)] * 5) is None                       # 10% more: fine
    assert "first pull requests changed from 500 to 300" in export.too_different(published, [entry(60)] * 5)
    assert "organisations with figures changed from 5 to 3" in export.too_different(published, [entry(100)] * 3)
    assert export.too_different([], [entry(100)] * 5) is None                              # nothing published yet


def test_the_reviewed_picks_in_config_are_used_before_the_pickers_own_output(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    (tmp_path / "config").mkdir()
    monkeypatch.setattr(cli, "DATA", tmp_path / "data")
    monkeypatch.setattr(cli, "CONFIG", tmp_path / "config")
    (tmp_path / "data" / "picks_2026.csv").write_text("slug,name,status,repo,reason\na,A,scored,acme/raw,x\n", encoding="utf-8")
    assert cli.scored_picks(2026) == {"acme/raw": "a"}
    (tmp_path / "config" / "picks_2026.csv").write_text("slug,name,status,repo,reason\na,A,scored,acme/reviewed,x\n", encoding="utf-8")
    assert cli.scored_picks(2026) == {"acme/reviewed": "a"}


def test_rejudging_rebuilds_the_project_members_and_drops_one_found_to_be_a_bot(tmp_path, monkeypatch):
    from mergeseason import rules

    class CarolMergesAndReplies(PretendGitHub):
        MERGER = "carol"
        DETAIL = {**PretendGitHub.DETAIL, 3: dict(replies=[comment("2026-03-04T00:00:00Z", "carol", "CONTRIBUTOR")])}

    db, repo, _ = run_collection(tmp_path, CarolMergesAndReplies())
    assert db.execute("SELECT COUNT(*) FROM maintainers").fetchone()[0] == 1
    assert db.execute("SELECT outcome30, reply7_member FROM prs WHERE number = 3").fetchone()[:] == ("open_reply", 1)
    # Re-judging with unchanged rules rebuilds the same list and changes nothing.
    assert collect.Rejudger(db, b"k" * 32, log=lambda *_: None).run()["changed"] == 0
    assert db.execute("SELECT COUNT(*) FROM maintainers").fetchone()[0] == 1
    # carol turns out to be a merge bot running as an ordinary account.
    monkeypatch.setattr(rules, "KNOWN_BOTS", rules.KNOWN_BOTS | {"carol"})
    collect.Rejudger(db, b"k" * 32, log=lambda *_: None).run()
    assert db.execute("SELECT COUNT(*) FROM maintainers").fetchone()[0] == 0
    assert db.execute("SELECT outcome30, reply7_any, reply7_member FROM prs WHERE number = 3").fetchone()[:] == ("open_no_reply", 0, 0)


def test_a_pr_closed_with_no_closed_event_is_closed_by_an_unknown_account_not_open(tmp_path):
    # GitHub recorded that bob's PR was closed two hours after it was opened, but its timeline has no "closed" event.
    class NoCloseEvent(PretendGitHub):
        def query(self, text, retries=None):
            answer = super().query(text)
            pr = answer["repository"].get("p3")
            if pr:
                pr.update(state="CLOSED", closedAt="2026-03-01T02:00:00Z")
                pr["events"]["nodes"] = []
            return answer

    db, repo, _ = run_collection(tmp_path, NoCloseEvent())
    assert db.execute("SELECT outcome30, closed_by FROM prs WHERE number = 3").fetchone()[:] == ("closed_unknown", "unknown")
    # A close that does have its event is unaffected: alice closed her own PR.
    assert db.execute("SELECT outcome30, closed_by FROM prs WHERE number = 2").fetchone()[:] == ("closed_author", "author")


def test_a_history_cut_short_by_an_old_limit_is_finished_when_the_limit_is_raised(tmp_path, monkeypatch):
    monkeypatch.setattr(collect, "MAX_HISTORY_PAGES", 1)
    db, repo, after = run_collection(tmp_path, PretendGitHub())
    assert after["partial_history"] == 1 and db.execute("SELECT COUNT(*) FROM prs").fetchone()[0] == 2
    assert db.execute("SELECT is_first FROM prs WHERE number = 4").fetchone()[0] == 1          # wrongly "first" for now
    monkeypatch.setattr(collect, "MAX_HISTORY_PAGES", 6000)
    run = collector(db, PretendGitHub())
    again = run.history("org/repo")
    run.detail("org/repo")
    assert again["partial_history"] == 0 and again["complete"] == 1
    assert db.execute("SELECT COUNT(*) FROM prs").fetchone()[0] == 5
    # With the whole history read, alice's earlier PR is found, so her later one is no longer "first".
    assert sorted(r[0] for r in db.execute("SELECT number FROM prs WHERE is_first = 1")) == [2, 3]
    assert db.execute("SELECT outcome30 FROM prs WHERE number = 2").fetchone()[0] == "closed_author"


def test_a_pull_request_github_has_since_deleted_is_dropped_from_every_figure(tmp_path):
    db, repo, _ = run_collection(tmp_path, PretendGitHub())
    assert db.execute("SELECT is_first, outcome30 FROM prs WHERE number = 3").fetchone()[:] == (1, "open_reply")

    class BobsPrDeleted(PretendGitHub):                       # GitHub removed pull request 3, as it does with spam
        PRS = [p for p in PretendGitHub.PRS if p[0] != 3]

    run = collector(db, BobsPrDeleted())
    after = run.history("org/repo")
    run.detail("org/repo")
    assert after["pr_total"] == 4 and after["complete"] == 1      # our count matches GitHub's again (R9)
    row = db.execute("SELECT state_now, is_first, outcome30, author_kind FROM prs WHERE number = 3").fetchone()
    assert tuple(row) == ("GONE", 0, None, "unknown")
    groups = report.first_pr_groups(db, after, PERIODS, {2026})
    assert [r["number"] for r in groups["Whole window"]] == [2]
    # Re-judging from the stored pages does not bring it back.
    collect.Rejudger(db, b"k" * 32, log=lambda *_: None).run()
    assert db.execute("SELECT state_now, outcome30 FROM prs WHERE number = 3").fetchone()[:] == ("GONE", None)
    assert export.collection_counts(db, [])["no_longer_exist"] == 1


def test_a_pull_request_deleted_far_back_is_found_by_reading_on_until_the_count_is_explained(tmp_path):
    db, repo, _ = run_collection(tmp_path, PretendGitHub())

    class OldOneDeleted(PretendGitHub):                       # PR 2 is on the second page of history
        PRS = [p for p in PretendGitHub.PRS if p[0] != 2]

    github = OldOneDeleted()
    after = collector(db, github).history("org/repo")
    assert after["complete"] == 1
    assert db.execute("SELECT state_now FROM prs WHERE number = 2").fetchone()[0] == "GONE"
    assert db.execute("SELECT COUNT(*) FROM prs WHERE COALESCE(state_now, '') != 'GONE'").fetchone()[0] == 4


def test_a_pull_request_opened_while_a_top_up_is_running_is_still_counted(tmp_path):
    db, repo, _ = run_collection(tmp_path, PretendGitHub())

    class Busy(PretendGitHub):                                # a repository that gains a PR every few minutes
        def query(self, text, retries=None):
            answer = super().query(text, retries)
            if self.calls == 1:                               # PR 6 is opened just after the newest page was read
                self.PRS = [(6, "2026-11-29T00:00:00Z", "dave")] + list(PretendGitHub.PRS)
                self.DETAIL = {**PretendGitHub.DETAIL, 6: dict()}
            return answer

    after = collector(db, Busy()).history("org/repo")
    assert after["pr_total"] == 6 and after["complete"] == 1      # the count still matches GitHub's (R9)
    assert db.execute("SELECT COUNT(*) FROM prs WHERE number = 6").fetchone()[0] == 1

