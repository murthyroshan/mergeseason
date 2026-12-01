"""Each test states one rule from the design spec in plain English, then checks it."""
import re
from datetime import datetime, timedelta, timezone

from mergeseason import collect, outcomes, report, store


def at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


OPENED = at("2026-03-01T00:00:00")
LATER = at("2026-09-01T00:00:00")          # "today", long after day 30


def day(n: float) -> datetime:
    return OPENED + timedelta(days=n)


def closed(n, login="maintainer", kind="User"):
    return ("closed", day(n), login, kind)


# --- R4: the five outcomes at day 30 -----------------------------------------

def test_merged_by_day_30_is_merged():
    assert outcomes.outcome_at_day_30(OPENED, LATER, "newcomer", day(12), [closed(12)], None) == ("merged", None)


def test_merged_on_day_45_counts_as_open_at_day_30():
    # R1: every outcome is judged as it stood 30 days after opening.
    result = outcomes.outcome_at_day_30(OPENED, LATER, "newcomer", day(45), [closed(45)], day(3))
    assert result == ("open_reply", None)


def test_closed_by_the_person_who_opened_it():
    assert outcomes.outcome_at_day_30(OPENED, LATER, "Newcomer", None, [closed(4, "newcomer")], None) == ("closed_author", "author")


def test_closed_by_another_person_or_a_bot_is_closed_by_someone_else():
    assert outcomes.outcome_at_day_30(OPENED, LATER, "newcomer", None, [closed(4)], None) == ("closed_other", "other")
    assert outcomes.outcome_at_day_30(OPENED, LATER, "newcomer", None, [closed(4, "stale[bot]", "Bot")], None) == ("closed_other", "bot")


def test_closed_then_reopened_before_day_30_is_open():
    events = [closed(5), ("reopened", day(10), None, None), closed(50)]
    assert outcomes.outcome_at_day_30(OPENED, LATER, "newcomer", None, events, None) == ("open_no_reply", None)


def test_open_with_a_reply_needs_the_reply_by_day_30():
    assert outcomes.outcome_at_day_30(OPENED, LATER, "newcomer", None, [], day(29))[0] == "open_reply"
    assert outcomes.outcome_at_day_30(OPENED, LATER, "newcomer", None, [], day(31))[0] == "open_no_reply"


def test_a_pr_younger_than_30_days_is_not_judged():
    assert outcomes.outcome_at_day_30(OPENED, day(29), "newcomer", day(2), [], None) == (None, None)


def test_a_closer_github_does_not_name_is_never_guessed():
    # R9: a missing value is missing, not "someone else".
    assert outcomes.outcome_at_day_30(OPENED, LATER, "newcomer", None, [closed(4, None, None)], None) == ("closed_unknown", "unknown")


# --- R4: replies ---------------------------------------------------------------

def test_bots_the_author_and_deleted_accounts_are_not_replies():
    replies = [
        (day(0.1), "codecov[bot]", "Bot", "NONE"),
        (day(0.2), "newcomer", "User", "FIRST_TIME_CONTRIBUTOR"),
        (day(0.3), None, None, "NONE"),
        (day(2), "passer-by", "User", "NONE"),
        (day(5), "maintainer", "User", "MEMBER"),
    ]
    assert outcomes.first_replies("newcomer", replies) == (day(2), day(5))


def test_reply_within_7_days_counts_from_when_a_draft_was_marked_ready():
    began_draft, ready = outcomes.ready_time(OPENED, False, [("ready", day(10))])
    assert (began_draft, ready) == (True, day(10))
    assert outcomes.replied_within_window(ready, LATER, day(16)) is True
    assert outcomes.replied_within_window(ready, LATER, day(18)) is False


def test_a_draft_never_marked_ready_is_left_out_of_the_reply_figure():
    began_draft, ready = outcomes.ready_time(OPENED, True, [])
    assert (began_draft, ready) == (True, None)
    assert outcomes.replied_within_window(ready, LATER, day(1)) is None


def test_a_pr_turned_into_a_draft_later_began_ready():
    assert outcomes.ready_time(OPENED, True, [("draft", day(3))]) == (False, OPENED)


def test_no_reply_is_false_only_after_the_7_days_have_passed():
    assert outcomes.replied_within_window(OPENED, day(3), None) is None
    assert outcomes.replied_within_window(OPENED, day(8), None) is False


# --- R7: small numbers -----------------------------------------------------------

def test_a_percentage_appears_only_from_10_first_prs():
    assert report.share(7, 12) == "7 of 12 (58%)"
    assert report.share(3, 9) == "3 of 9"


# --- The collector, against a pretend GitHub --------------------------------------

def user(login, kind="User"):
    return {"login": login, "__typename": kind}


def detail_node(number, opened, author, merged=None, events=(), replies=(), draft=False):
    return {
        "number": number, "createdAt": opened, "isDraft": draft, "state": "MERGED" if merged else "OPEN",
        "mergedAt": merged, "closedAt": merged, "additions": 5, "deletions": 1, "author": user(author) if author else None,
        "events": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": list(events)},
        "replies": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": list(replies)},
    }


def comment(when, login, role="NONE", kind="User"):
    return {"__typename": "IssueComment", "createdAt": when, "authorAssociation": role, "author": user(login, kind)}


class PretendGitHub:
    """Serves five PRs, two per page, newest first, the way GitHub does."""

    PRS = [   # number, opened, author
        (5, "2026-05-01T00:00:00Z", "dependabot[bot]"),
        (4, "2026-04-01T00:00:00Z", "alice"),          # alice's second PR
        (3, "2026-03-01T00:00:00Z", "bob"),            # bob's first, in the 2026 application period
        (2, "2025-06-01T00:00:00Z", "alice"),          # alice's first
        (1, "2019-01-01T00:00:00Z", None),             # a deleted account, outside the window
    ]
    DETAIL = {
        5: dict(merged="2026-05-01T01:00:00Z"),
        4: dict(merged="2026-04-03T00:00:00Z"),
        3: dict(replies=[comment("2026-03-01T00:05:00Z", "codecov[bot]", kind="Bot"), comment("2026-03-04T00:00:00Z", "carol", "MEMBER")]),
        2: dict(events=[{"__typename": "ClosedEvent", "createdAt": "2025-06-03T00:00:00Z", "actor": user("alice")}]),
        1: dict(),
    }

    MERGER = None

    def __init__(self, fail_after=None):
        self.calls, self.fail_after, self.batches = 0, fail_after, []

    def query(self, text, retries=None):
        self.calls += 1
        if self.fail_after is not None and self.calls > self.fail_after:
            raise KeyboardInterrupt
        found = re.search(r'after: "(\d+)"', text)
        start = int(found.group(1)) if found else 0
        size = 2
        chunk = self.PRS[start:start + size]
        info = {"hasNextPage": start + size < len(self.PRS), "endCursor": str(start + size)}
        limit = {"cost": 1, "remaining": 4999, "resetAt": "2030-01-01T00:00:00Z"}
        asked = [int(n) for n in re.findall(r"p(\d+): pullRequest", text)]
        if asked:                                   # pass 2: first PRs by number
            self.batches.append(asked)
            by_number = {n: (t, a) for n, t, a in self.PRS}
            answer = {"p%d" % n: detail_node(n, by_number[n][0], by_number[n][1], **self.DETAIL[n]) for n in asked}
            return {"rateLimit": limit, "repository": answer}
        if "states: MERGED" in text:                # the pass that finds who merges
            nodes = [{"number": n, "createdAt": t, "mergedAt": self.DETAIL[n]["merged"], "mergedBy": user(self.MERGER) if self.MERGER else None}
                     for n, t, a in self.PRS if self.DETAIL[n].get("merged")]
            return {"rateLimit": limit, "repository": {"pullRequests": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": nodes}}}
        if "totalCount" in text:
            nodes = []
            for n, t, a in chunk:
                merged = self.DETAIL[n].get("merged")
                closed = merged or ("2025-06-03T00:00:00Z" if n == 2 else None)
                nodes.append({"number": n, "createdAt": t, "state": "MERGED" if merged else "CLOSED" if closed else "OPEN", "mergedAt": merged,
                              "mergedBy": user(self.MERGER) if merged and self.MERGER else None, "closedAt": closed, "author": user(a, "Bot" if a and "[bot]" in a else "User") if a else None})
            prs = {"totalCount": len(self.PRS), "pageInfo": info, "nodes": nodes}
        else:
            prs = {"pageInfo": info, "nodes": [detail_node(n, t, a, **self.DETAIL[n]) for n, t, a in chunk]}
        return {"rateLimit": {"cost": 1, "remaining": 4999, "resetAt": "2030-01-01T00:00:00Z"},
                "repository": {"nameWithOwner": "org/repo", "pullRequestCreationPolicy": "ALL", "pullRequests": prs}}


PERIODS = {"2026": {"start": "2026-02-19T18:00:00Z", "end": "2026-03-31T18:00:00Z"}}


def github_batches(db):
    return db.execute("SELECT COUNT(*) FROM raw_pages WHERE pass = 2").fetchone()[0]


def run_collection(tmp_path, github):
    db = store.connect(tmp_path / "test.db")
    run = collect.Collector(github, db, b"k" * 32, now=at("2026-11-30T00:00:00"), log=lambda *_: None)
    repo = run.history("org/repo")
    run.detail("org/repo")
    return db, db.execute("SELECT * FROM repos").fetchone(), repo


def test_collector_counts_match_github_and_first_prs_are_found(tmp_path):
    db, repo, after_history = run_collection(tmp_path, PretendGitHub())
    # R9: the number collected equals GitHub's total.
    assert after_history["complete"] == 1 and after_history["pr_total"] == 5
    rows = {r["number"]: r for r in db.execute("SELECT * FROM prs")}
    # R3: the earliest PR by each person is their first. A bot and a deleted account have none.
    assert sorted(n for n, r in rows.items() if r["is_first"]) == [2, 3]
    assert rows[5]["author_kind"] == "bot" and rows[1]["author_kind"] == "unknown"
    # R10: no username is stored.
    assert all(r["author"] not in ("alice", "bob") for r in rows.values())
    assert rows[4]["author"] == rows[2]["author"]            # the same person still matches
    # R4: outcomes at day 30.
    assert rows[2]["outcome30"] == "closed_author"
    assert rows[3]["outcome30"] == "open_reply"               # the bot comment came first and was not mistaken for a reply
    assert rows[3]["reply7_member"] == 1
    # Only first PRs are read in detail. Everyone else's PR still has its merge time, from the light pass.
    assert rows[4]["detail_at"] is None and rows[4]["merged30"] == 1
    assert rows[2]["merged30"] == 0 and rows[3]["merged30"] == 0
    assert rows[5]["detail_at"] is None                        # a bot's PR is never a first PR
    assert rows[1]["detail_at"] is None                        # outside the 24-month window: not read in detail
    assert github_batches(db) == 1


def test_report_splits_the_application_period_only_for_accepted_years(tmp_path):
    db, repo, _ = run_collection(tmp_path, PretendGitHub())
    groups = report.first_pr_groups(db, repo, PERIODS, {2026})
    assert [r["number"] for r in groups["In the application period"]] == [3]
    assert [r["number"] for r in groups["Outside it"]] == [2]
    # An organisation not accepted in 2026 has no PRs "in the period" (R5).
    assert report.first_pr_groups(db, repo, PERIODS, set())["In the application period"] == []


def test_a_stopped_run_carries_on_and_ends_with_the_same_data(tmp_path):
    db = store.connect(tmp_path / "test.db")
    try:
        collect.Collector(PretendGitHub(fail_after=2), db, b"k" * 32, now=at("2026-11-30T00:00:00"), log=lambda *_: None).history("org/repo")
    except KeyboardInterrupt:
        pass
    assert db.execute("SELECT COUNT(*) FROM prs").fetchone()[0] == 4       # two pages were saved before the stop
    db.close()
    db, repo, after_history = run_collection(tmp_path, PretendGitHub())
    assert after_history["complete"] == 1
    assert db.execute("SELECT COUNT(*) FROM prs").fetchone()[0] == 5


def test_checkpoints_back_up_the_database_and_a_time_limit_stops_between_pages(tmp_path):
    db = store.connect(tmp_path / "test.db")
    run = collect.Collector(PretendGitHub(), db, b"k" * 32, now=at("2026-11-30T00:00:00"), log=lambda *_: None,
                            checkpoint_every=0, backup_dir=tmp_path / "checkpoints")
    run.history("org/repo")
    run.detail("org/repo")
    backups = sorted((tmp_path / "checkpoints").glob("mergeseason_*.db"))
    assert 1 <= len(backups) <= 2                                # only the newest two are kept
    copy = store.connect(backups[-1])
    assert copy.execute("SELECT COUNT(*) FROM prs").fetchone()[0] >= 4   # the backup holds real data
    copy.close()

    # A run whose time is already up stops before asking GitHub anything, and loses nothing.
    late = collect.Collector(PretendGitHub(), db, b"k" * 32, now=at("2026-11-30T00:00:00"), log=lambda *_: None, max_hours=1e-9)
    import pytest, time
    time.sleep(0.01)
    with pytest.raises(collect.SegmentDone):
        late.history("org/other")
    assert db.execute("SELECT COUNT(*) FROM prs").fetchone()[0] == 5


def test_the_comparison_group_is_people_whose_first_pr_was_at_least_180_days_earlier(tmp_path):
    from mergeseason import findings
    db, repo, _ = run_collection(tmp_path, PretendGitHub())
    db.execute("INSERT INTO orgs (slug, years) VALUES ('org', '2026')")
    db.execute("UPDATE repos SET org_slug = 'org'")
    # alice's first PR was in June 2025 and her second in April 2026: more than 180 days apart, so the second counts.
    rows = findings.repo_tables(db, PERIODS, first=False)
    assert rows[0]["table"] == (0, 0, 1, 0)
    # Had her first PR been in February 2026, the April one would be an applicant's follow-up, and is left out.
    db.execute("UPDATE prs SET opened = '2026-02-10T00:00:00Z' WHERE number = 2")
    assert findings.repo_tables(db, PERIODS, first=False)[0]["table"] == (0, 0, 0, 0)


def test_rejudging_applies_a_new_bot_without_calling_github(tmp_path, monkeypatch):
    from mergeseason import rules
    db, repo, _ = run_collection(tmp_path, PretendGitHub())
    assert db.execute("SELECT outcome30, reply7_member FROM prs WHERE number = 3").fetchone()[:] == ("open_reply", 1)
    # carol turns out to be an automated account.
    monkeypatch.setattr(rules, "KNOWN_BOTS", rules.KNOWN_BOTS | {"carol"})
    result = collect.Rejudger(db, b"k" * 32, log=lambda *_: None).run()
    assert result["changed"] == 1
    assert db.execute("SELECT outcome30, reply7_member FROM prs WHERE number = 3").fetchone()[:] == ("open_no_reply", 0)
    # Nothing else moved, and first PRs are still the same two.
    assert db.execute("SELECT outcome30 FROM prs WHERE number = 2").fetchone()[0] == "closed_author"
    assert sorted(r[0] for r in db.execute("SELECT number FROM prs WHERE is_first = 1")) == [2, 3]


def test_pass_2_asks_for_fewer_prs_when_github_cannot_answer_a_batch(tmp_path):
    from mergeseason.gh import GitHubError

    class Struggling(PretendGitHub):
        def query(self, text, retries=None):
            asked = re.findall(r"p(\d+): pullRequest", text)
            if len(asked) > 1:
                self.batches.append([int(n) for n in asked])
                raise GitHubError("502")              # too heavy for more than one PR at a time
            return super().query(text)

    github = Struggling()
    db, repo, after_history = run_collection(tmp_path, github)
    assert github.batches == [[3, 2], [3], [2]]       # the pair failed, so they were read one at a time
    assert db.execute("SELECT COUNT(*) FROM prs WHERE detail_at IS NOT NULL").fetchone()[0] == 2      # nothing was lost
    assert db.execute("SELECT p2_done FROM repos").fetchone()[0] == 1


def test_a_first_pr_that_no_longer_exists_is_recorded_as_gone_not_guessed(tmp_path):
    from mergeseason.gh import NotFound

    class OneDeleted(PretendGitHub):
        def query(self, text, retries=None):
            if "p2: pullRequest" in text:
                raise NotFound("pull request 2 does not exist")
            return super().query(text)

    db, repo, _ = run_collection(tmp_path, OneDeleted())
    rows = {r["number"]: r for r in db.execute("SELECT * FROM prs")}
    assert rows[2]["state_now"] == "GONE" and rows[2]["outcome30"] is None      # R9: missing, never a guess
    assert rows[3]["outcome30"] == "open_reply"                                  # its batch-mate was still read
    assert db.execute("SELECT p2_done FROM repos").fetchone()[0] == 1


def test_merged_by_day_30_from_the_light_pass_agrees_with_the_detail_pass(tmp_path):
    db, repo, _ = run_collection(tmp_path, PretendGitHub())
    disagree = db.execute("""SELECT COUNT(*) FROM prs WHERE outcome30 IS NOT NULL
                             AND (outcome30 = 'merged') != (merged30 = 1)""").fetchone()[0]
    assert disagree == 0


def test_someone_who_merges_prs_is_a_project_member_even_when_github_hides_the_role(tmp_path):
    # carol replies to bob's first PR, and GitHub labels her a plain contributor.
    class RoleHidden(PretendGitHub):
        DETAIL = {**PretendGitHub.DETAIL, 3: dict(replies=[comment("2026-03-04T00:00:00Z", "carol", "CONTRIBUTOR")])}

    db, repo, _ = run_collection(tmp_path, RoleHidden())
    assert db.execute("SELECT reply7_any, reply7_member FROM prs WHERE number = 3").fetchone()[:] == (1, 0)

    # The same, but carol is the person who merges PRs in this repository: she counts as the project.
    class RoleHiddenButMerges(RoleHidden):
        MERGER = "carol"

    other = tmp_path / "second"
    other.mkdir()
    db, repo, _ = run_collection(other, RoleHiddenButMerges())
    assert db.execute("SELECT COUNT(*) FROM maintainers").fetchone()[0] == 1
    assert db.execute("SELECT reply7_any, reply7_member FROM prs WHERE number = 3").fetchone()[:] == (1, 1)
    assert db.execute("SELECT author FROM maintainers").fetchone()[0] != "carol"          # stored as a pseudonym (R10)
