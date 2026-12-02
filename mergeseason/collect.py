"""Read pull requests from GitHub into the database (design spec, section 3).

Pass 1 reads every PR in a repository's history, lightly, to find each person's
first PR. Pass 2 reads the PRs opened in the last 24 months in detail and judges
each one as it stood 30 days after opening. Both save their place after every
page, so a stopped run carries on where it left off.
"""
from __future__ import annotations

import json
import sqlite3
import time
import zlib
from datetime import datetime, timedelta, timezone

from . import outcomes, rules, store
from .gh import Client, GitHubError, NotFound

# R3. Was 600 pages (60,000 PRs) until the data review of 1 Dec 2026: for a repository as busy as nixpkgs that
# covered only seven months, less than the 24-month window being studied. 6,000 pages (600,000 PRs) covers the
# full history of every organisation in the 2026 list. A repository beyond it is still marked partial.
MAX_HISTORY_PAGES = 6000
WINDOW = timedelta(days=730)       # R1: the last 24 months
# Pass 2 page shape, chosen by timing real repositories (1 Dec 2026): large pages with few timeline items per PR are
# about twice as fast as small pages with many. A PR that needs more than these is followed up on its own.
DETAIL_PAGE, SMALLEST_PAGE = 100, 5
FIRST_EVENTS, FIRST_REPLIES = 10, 20
BATCH = 50                          # first PRs asked for at once in pass 2
MAX_TOP_UP_PAGES = 6000             # a top-up reads further back only while a count is still unexplained
CATCH_UP_TRIES = 5                   # re-reads of the newest page at the end of a top-up, for repositories that never sit still
OLD_TOP_UP_LIMIT = 400              # a daily top-up never reads further back than this
STEADY_PAGES = 25                   # successful pages before a reduced page size is tried larger again
LOW_BUDGET = 150                   # wait for GitHub's hourly reset below this many points
_EVENT_TYPES = "[CLOSED_EVENT, REOPENED_EVENT, READY_FOR_REVIEW_EVENT, CONVERT_TO_DRAFT_EVENT]"
_REPLY_TYPES = "[ISSUE_COMMENT, PULL_REQUEST_REVIEW]"
_EVENT_FIELDS = """pageInfo { hasNextPage endCursor }
      nodes { __typename
        ... on ClosedEvent { createdAt actor { login __typename } }
        ... on ReopenedEvent { createdAt }
        ... on ReadyForReviewEvent { createdAt }
        ... on ConvertToDraftEvent { createdAt } }"""
_REPLY_FIELDS = """pageInfo { hasNextPage endCursor }
      nodes { __typename
        ... on IssueComment { createdAt authorAssociation author { login __typename } }
        ... on PullRequestReview { createdAt submittedAt authorAssociation author { login __typename } } }"""


class SegmentDone(Exception):
    """The time allowed for this run is up. Everything read so far is saved."""


class Collector:
    def __init__(self, client: Client, db: sqlite3.Connection, key: bytes, now: datetime | None = None, log=print,
                 checkpoint_every: float = 3600.0, backup_dir=None, max_hours: float = 0.0):
        self.client, self.db, self.key, self.log = client, db, key, log
        self.now = now or datetime.now(timezone.utc)
        self.points = 0
        self.indexed = self.detailed = 0
        self.checkpoint_every, self.backup_dir = checkpoint_every, backup_dir
        self.started = self.last_checkpoint = time.monotonic()
        self.stop_at = self.started + max_hours * 3600 if max_hours else None
        self.checkpoints = 0
        self.gone = 0
        self.members: set[str] = set()
        self.window_start = (self.now - WINDOW).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.long_ago = (self.now - WINDOW - timedelta(days=365)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.current, self.current_id = "", None
        self.run_id = db.execute("INSERT INTO runs (started, status) VALUES (?, 'running')", (store.now_text(),)).lastrowid
        db.commit()

    # --- plumbing ----------------------------------------------------------

    def checkpoint(self) -> None:
        """Save everything, record the totals, and keep a backup copy of the database.

        Pages are saved as they are read, so this adds two things: a second copy
        of the database in case the working file is damaged, and a line in the
        log that shows how far the run has got. The two newest backups are kept.
        """
        self.checkpoints += 1
        self.last_checkpoint = time.monotonic()
        self.db.execute("UPDATE runs SET finished = ?, calls = ?, api_points = ?, prs_indexed = ?, prs_detailed = ?, status = 'running' WHERE id = ?",
                        (store.now_text(), self.client.calls, self.points, self.indexed, self.detailed, self.run_id))
        self.db.commit()
        done = self.db.execute("SELECT COUNT(*) FROM repos WHERE p2_done = 1").fetchone()[0]
        note = ""
        if self.backup_dir is not None:
            self.backup_dir.mkdir(parents=True, exist_ok=True)
            target = self.backup_dir / f"mergeseason_{datetime.now().strftime('%Y%m%d_%H%M')}.db"
            copy = sqlite3.connect(target)
            self.db.backup(copy)
            copy.close()
            for old in sorted(self.backup_dir.glob("mergeseason_*.db"))[:-2]:
                old.unlink()
            note = f", backup {target.name}"
        hours = (time.monotonic() - self.started) / 3600
        self.log(f"  CHECKPOINT {self.checkpoints} at {datetime.now().strftime('%H:%M')} ({hours:.1f} h): {done} repositories finished, "
                 f"now on {self.current or '-'}; {self.indexed:,} PRs in history, {self.detailed:,} in detail, {self.points:,} API points{note}")

    def _ask(self, body: str, retries: int | None = None) -> dict:
        # Between pages is the one place where it is always safe to pause or stop: the previous page is already saved.
        if time.monotonic() - self.last_checkpoint >= self.checkpoint_every:
            self.checkpoint()
        if self.stop_at is not None and time.monotonic() >= self.stop_at:
            raise SegmentDone
        text = "{ rateLimit { cost remaining resetAt } " + body + " }"
        data = self.client.query(text, retries=retries) if retries else self.client.query(text)
        limit = data.get("rateLimit") or {}
        self.points += limit.get("cost", 0)
        if limit.get("remaining", LOW_BUDGET) < LOW_BUDGET:
            wait = (rules.parse_time(limit["resetAt"]) - datetime.now(timezone.utc)).total_seconds() + 20
            if wait > 0:
                self.log(f"    GitHub's hourly allowance is nearly used; waiting {int(wait / 60) + 1} min")
                time.sleep(wait)
        return data

    @staticmethod
    def _repo(owner: str, name: str, inner: str) -> str:
        return "repository(owner: %s, name: %s) { %s }" % (json.dumps(owner), json.dumps(name), inner)

    @staticmethod
    def _after(cursor: str | None) -> str:
        return ", after: " + json.dumps(cursor) if cursor else ""

    def finish(self, status: str) -> None:
        self.db.execute("UPDATE runs SET finished = ?, calls = ?, api_points = ?, prs_indexed = ?, prs_detailed = ?, status = ? WHERE id = ?",
                        (store.now_text(), self.client.calls, self.points, self.indexed, self.detailed, status, self.run_id))
        self.db.commit()

    # --- pass 1: the light history -----------------------------------------

    def _history_page(self, repo: sqlite3.Row, owner: str, name: str, cursor: str | None) -> tuple[int, dict]:
        data = self._ask(self._repo(owner, name, """nameWithOwner pullRequestCreationPolicy
          pullRequests(first: 100%s, orderBy: {field: CREATED_AT, direction: DESC}) {
            totalCount pageInfo { hasNextPage endCursor }
            nodes { number createdAt state mergedAt closedAt author { login __typename } mergedBy { login __typename } } }""" % self._after(cursor)))
        store.save_page(self.db, self.run_id, repo["id"], 1, cursor, data)
        node = data["repository"]
        prs = node["pullRequests"]
        added = 0
        for pr in prs["nodes"]:
            author = pr.get("author") or {}
            done = self.db.execute(
                "INSERT OR IGNORE INTO prs (repo_id, number, author, author_kind, opened) VALUES (?, ?, ?, ?, ?)",
                (repo["id"], pr["number"], store.pseudonym(self.key, author.get("login")),
                 rules.author_kind(author.get("login"), author.get("__typename")), pr["createdAt"]))
            added += done.rowcount
            # Merge and close times for every PR, so "merged by day 30" is known without the detail pass.
            # A PR already read in detail keeps its detail; these fields say the same thing.
            self.db.execute("UPDATE prs SET state_now = ?, merged_at = ?, closed_at = ?, seen_at = ?, author_kind = ? WHERE repo_id = ? AND number = ?",
                            (pr["state"], pr.get("mergedAt"), pr.get("closedAt"), store.now_text(),
                             rules.author_kind(author.get("login"), author.get("__typename")), repo["id"], pr["number"]))
            self._note_merger(repo["id"], pr)
        self.db.execute("UPDATE repos SET pr_policy = ?, pr_total = ?, updated = ? WHERE id = ?",
                        (node.get("pullRequestCreationPolicy"), prs["totalCount"], store.now_text(), repo["id"]))
        self.indexed += added
        oldest = prs["nodes"][-1]["createdAt"] if prs["nodes"] else ""
        return added, {**prs["pageInfo"], "oldest": oldest, "numbers": [pr["number"] for pr in prs["nodes"]], "total": prs["totalCount"]}

    def _mark_gone(self, repo_id: int, numbers: list[int], upper: int | None) -> int:
        """Mark as GONE the PRs we hold in this page's number range that GitHub no longer lists.

        GitHub deletes some pull requests after the fact, mostly spam. Pages come newest first, so a page covers
        every number from its lowest up to just below the previous page's lowest (`upper`; None for the newest
        page, which has no ceiling). A GONE pull request is left out of every count and figure.
        """
        if not numbers:
            return 0
        low = min(numbers)
        held = [r[0] for r in self.db.execute(
            "SELECT number FROM prs WHERE repo_id = ? AND number >= ? AND (? IS NULL OR number <= ?) AND COALESCE(state_now, '') != 'GONE'",
            (repo_id, low, upper, upper))]
        missing = sorted(set(held) - set(numbers))
        for number in missing:
            self.db.execute("""UPDATE prs SET state_now = 'GONE', author_kind = 'unknown', is_first = 0, outcome30 = NULL, merged30 = NULL
                               WHERE repo_id = ? AND number = ?""", (repo_id, number))
        return len(missing)

    def _note_merger(self, repo_id: int, pr: dict) -> None:
        """Whoever merged a PR in the last 24 months has write access, so they are a project member.

        GitHub's own role label cannot be relied on: it shows "contributor" for
        maintainers whose organisation membership is private (checked 1 Dec 2026:
        five of the six people merging in ArduPilot were labelled that way).
        """
        who = pr.get("mergedBy") or {}
        if pr.get("mergedAt") and pr["mergedAt"] >= self.window_start and rules.author_kind(who.get("login"), who.get("__typename")) == "person":
            self.db.execute("INSERT OR IGNORE INTO maintainers (repo_id, author) VALUES (?, ?)", (repo_id, store.pseudonym(self.key, who["login"])))

    def _mergers_pass(self, repo: sqlite3.Row, owner: str, name: str) -> None:
        """For a history that was read before mergers were recorded: read just the merged PRs of the window."""
        cursor = None
        while True:
            data = self._ask(self._repo(owner, name, """pullRequests(first: 100%s, states: MERGED, orderBy: {field: CREATED_AT, direction: DESC}) {
                pageInfo { hasNextPage endCursor } nodes { number createdAt mergedAt mergedBy { login __typename } } }""" % self._after(cursor)))
            store.save_page(self.db, self.run_id, repo["id"], 4, cursor, data)
            prs = data["repository"]["pullRequests"]
            for pr in prs["nodes"]:
                self._note_merger(repo["id"], pr)
            self.db.commit()
            # PRs are listed by when they were opened; allow a year for old PRs that were merged inside the window.
            oldest = prs["nodes"][-1]["createdAt"] if prs["nodes"] else ""
            if not prs["pageInfo"]["hasNextPage"] or oldest < self.long_ago:
                break
            cursor = prs["pageInfo"]["endCursor"]

    def history(self, full_name: str, org_slug: str | None = None) -> sqlite3.Row:
        """Pass 1. Returns the repository's row, with `complete` set (R9)."""
        owner, name = full_name.split("/", 1)
        self.current = full_name
        repo = store.repo_row(self.db, full_name, org_slug)
        cursor, pages = repo["p1_cursor"], repo["p1_pages"]
        # A history read before merge times were collected is read again (only for repositories whose detail is not finished).
        stale = repo["p1_done"] and not repo["p2_done"] and self.db.execute(
            "SELECT COUNT(*) FROM prs WHERE repo_id = ? AND seen_at IS NULL", (repo["id"],)).fetchone()[0]
        if stale:
            cursor, pages = None, 0
        fresh = (stale or not repo["p1_done"]) and cursor is None      # the whole history is read in this call, mergers included
        # A history that stopped at an earlier, lower limit carries on from where it stopped.
        unfinished = bool(repo["partial_history"]) and pages < MAX_HISTORY_PAGES and cursor is not None
        if stale or unfinished or not repo["p1_done"]:
            while True:
                _, info = self._history_page(repo, owner, name, cursor)
                pages += 1
                cursor = info["endCursor"]
                more = info["hasNextPage"]
                partial = more and pages >= MAX_HISTORY_PAGES
                self.db.execute("UPDATE repos SET p1_cursor = ?, p1_pages = ?, p1_done = ?, partial_history = ? WHERE id = ?",
                                (cursor, pages, int(not more or partial), int(partial), repo["id"]))
                self.db.commit()
                if pages % 25 == 0:
                    self.log(f"    history: {pages * 100:,} PRs read")
                if not more or partial:
                    break
        # Top up from the newest end. Two things can have changed since the last run: new PRs were opened, and PRs
        # that were under 30 days old last time may since have been merged or closed. So pages are read back to the
        # oldest PR in the window whose day-30 answer was not yet final.
        store.set_merged30(self.db, repo["id"])
        unsettled = self.db.execute("SELECT MIN(opened) FROM prs WHERE repo_id = ? AND opened >= ? AND merged30 IS NULL",
                                    (repo["id"], self.window_start)).fetchone()[0]
        cursor, upper = None, None
        for _ in range(MAX_TOP_UP_PAGES):
            added, info = self._history_page(repo, owner, name, cursor)
            self.gone += self._mark_gone(repo["id"], info["numbers"], upper)
            self.db.commit()
            upper = min(info["numbers"]) - 1 if info["numbers"] else upper
            settled = unsettled is None or info["oldest"] < unsettled
            # Keep reading while we still hold more PRs than GitHub lists: one of them was deleted further back.
            held = self.db.execute("SELECT COUNT(*) FROM prs WHERE repo_id = ? AND COALESCE(state_now, '') != 'GONE'", (repo["id"],)).fetchone()[0]
            if not info["hasNextPage"] or (added == 0 and settled and held <= info["total"]):
                break
            cursor = info["endCursor"]
        # A busy repository gains pull requests while the pages above are being read, so GitHub's total moves on
        # past what we hold. Read the newest page again until one answer gives both the total and nothing new.
        for _ in range(CATCH_UP_TRIES):
            added, info = self._history_page(repo, owner, name, None)
            self.gone += self._mark_gone(repo["id"], info["numbers"], None)
            self.db.commit()
            if added == 0:
                break
        store.mark_first_prs(self.db, repo["id"])
        store.set_merged30(self.db, repo["id"])
        if not fresh and not repo["m_done"]:
            self._mergers_pass(repo, owner, name)
        self.db.execute("UPDATE repos SET m_done = 1 WHERE id = ?", (repo["id"],))
        repo = self.db.execute("SELECT * FROM repos WHERE id = ?", (repo["id"],)).fetchone()
        have = self.db.execute("SELECT COUNT(*) FROM prs WHERE repo_id = ? AND COALESCE(state_now, '') != 'GONE'", (repo["id"],)).fetchone()[0]
        complete = int(bool(repo["partial_history"]) or have == repo["pr_total"])
        self.db.execute("UPDATE repos SET complete = ? WHERE id = ?", (complete, repo["id"]))
        self.db.commit()
        return self.db.execute("SELECT * FROM repos WHERE id = ?", (repo["id"],)).fetchone()

    # --- pass 2: the detail --------------------------------------------------

    def _rest(self, owner: str, name: str, number: int, alias: str, types: str, fields: str, cursor: str, enough=None) -> list[dict]:
        """Read the remaining pages of one PR's events or replies."""
        nodes: list[dict] = []
        for _ in range(20):
            data = self._ask(self._repo(owner, name, "pullRequest(number: %d) { %s: timelineItems(first: 100, after: %s, itemTypes: %s) { %s } }"
                                        % (number, alias, json.dumps(cursor), types, fields)))
            store.save_page(self.db, self.run_id, self.current_id, 3, f"{number}:{alias}:{cursor}", data)   # kept so outcomes can be re-judged later
            part = data["repository"]["pullRequest"][alias]
            nodes += part["nodes"]
            if not part["pageInfo"]["hasNextPage"] or (enough and enough(nodes)):
                break
            cursor = part["pageInfo"]["endCursor"]
        return nodes

    def _judge(self, owner: str, name: str, pr: dict) -> dict:
        author = (pr.get("author") or {}).get("login")
        opened = rules.parse_time(pr["createdAt"])
        events = [e for e in pr["events"]["nodes"] if e]
        if pr["events"]["pageInfo"]["hasNextPage"]:
            events += self._rest(owner, name, pr["number"], "events", _EVENT_TYPES, _EVENT_FIELDS, pr["events"]["pageInfo"]["endCursor"])
        draft_events, state_events = [], []
        for e in events:
            at = rules.parse_time(e["createdAt"])
            kind = e["__typename"]
            if kind == "ReadyForReviewEvent":
                draft_events.append(("ready", at))
            elif kind == "ConvertToDraftEvent":
                draft_events.append(("draft", at))
            elif kind == "ClosedEvent":
                actor = e.get("actor") or {}
                state_events.append(("closed", at, actor.get("login"), actor.get("__typename")))
            elif kind == "ReopenedEvent":
                state_events.append(("reopened", at, None, None))
        # GitHub sometimes closes a PR without recording a "closed" event (found in the data review of 1 Dec 2026:
        # 62 PRs, most closed within minutes of opening). The PR's own closedAt is then the only record, so it is
        # added as a close by an unknown account: the PR was closed, and who closed it is never guessed (R9).
        closed_at = rules.parse_time(pr["closedAt"]) if pr.get("closedAt") and not pr.get("mergedAt") else None
        state_events.sort(key=lambda e: e[1])
        # Added only when the recorded events leave the PR open at that moment, so a real "closed" event,
        # and the account it names, is never overridden.
        if closed_at is not None and outcomes.state_at(closed_at, None, state_events)[0] == "open":
            state_events.append(("closed", closed_at, None, None))
            state_events.sort(key=lambda e: e[1])
        began_draft, ready_at = outcomes.ready_time(opened, pr["isDraft"], draft_events)

        # Replies are read until a project member has replied, or past the point where a reply could still count.
        last_useful = max(opened + outcomes.JUDGED_AFTER, (ready_at or opened) + outcomes.REPLY_WINDOW)

        def as_replies(nodes: list[dict]) -> list[tuple]:
            out = []
            for n in nodes:
                if not n:
                    continue
                who = n.get("author") or {}
                role = "MEMBER" if store.pseudonym(self.key, who.get("login")) in self.members else n.get("authorAssociation")
                out.append((rules.parse_time(n.get("submittedAt") or n["createdAt"]), who.get("login"), who.get("__typename"), role))
            return sorted(out, key=lambda r: r[0])

        def enough(nodes: list[dict]) -> bool:
            replies = as_replies(nodes)
            return bool(replies) and (outcomes.first_replies(author, replies)[1] is not None or replies[-1][0] > last_useful)

        nodes = list(pr["replies"]["nodes"])
        if pr["replies"]["pageInfo"]["hasNextPage"] and not enough(nodes):
            nodes += self._rest(owner, name, pr["number"], "replies", _REPLY_TYPES, _REPLY_FIELDS, pr["replies"]["pageInfo"]["endCursor"],
                                enough=lambda more: enough(nodes + more))
        first_any, first_member = outcomes.first_replies(author, as_replies(nodes))
        merged_at = rules.parse_time(pr["mergedAt"]) if pr.get("mergedAt") else None
        outcome, who_closed = outcomes.outcome_at_day_30(opened, self.now, author, merged_at, state_events, first_any)

        def flag(value: bool | None) -> int | None:
            return None if value is None else int(value)

        def text(when: datetime | None) -> str | None:
            return when.strftime("%Y-%m-%dT%H:%M:%SZ") if when else None

        return {
            "number": pr["number"], "author": store.pseudonym(self.key, author),
            "author_kind": rules.author_kind(author, (pr.get("author") or {}).get("__typename")), "opened": pr["createdAt"],
            "began_draft": int(began_draft), "ready_at": text(ready_at), "merged_at": pr.get("mergedAt"), "closed_at": pr.get("closedAt"),
            "state_now": pr["state"], "closed_by": who_closed, "outcome30": outcome,
            "first_reply_at": text(first_any), "first_member_reply_at": text(first_member),
            "reply7_any": flag(outcomes.replied_within_window(ready_at, self.now, first_any)),
            "reply7_member": flag(outcomes.replied_within_window(ready_at, self.now, first_member)),
            "additions": pr.get("additions"), "deletions": pr.get("deletions"),
        }

    def _save(self, repo_id: int, row: dict) -> None:
        self.db.execute("""UPDATE prs SET began_draft = :began_draft, ready_at = :ready_at, merged_at = :merged_at, closed_at = :closed_at,
            state_now = :state_now, closed_by = :closed_by, outcome30 = :outcome30, first_reply_at = :first_reply_at,
            first_member_reply_at = :first_member_reply_at, reply7_any = :reply7_any, reply7_member = :reply7_member,
            additions = :additions, deletions = :deletions, detail_at = :detail_at
            WHERE repo_id = :repo_id AND number = :number""", {**row, "repo_id": repo_id, "detail_at": store.now_text()})
        self.detailed += 1

    def detail(self, full_name: str) -> None:
        """Pass 2: full detail for first PRs opened in the last 24 months.

        First PRs are about one PR in nine, and they are the ones the study is
        about. Everyone else's PRs already have their merge time from pass 1,
        which is all the comparison with established contributors needs.
        """
        owner, name = full_name.split("/", 1)
        repo = store.repo_row(self.db, full_name)
        self.current, self.current_id = full_name, repo["id"]
        # The window moves forward a day at a time; PRs that have aged out of it are simply no longer selected.
        start = self.window_start
        self.db.execute("UPDATE repos SET p2_window_start = ? WHERE id = ?", (start, repo["id"]))
        self.members = {r[0] for r in self.db.execute("SELECT author FROM maintainers WHERE repo_id = ?", (repo["id"],))}
        # First PRs that are at least 30 days old and have no day-30 answer yet: never read, or read while still too young.
        # Run every day, this picks up exactly the first PRs that reached day 30 since the last run.
        old_enough = (self.now - outcomes.JUDGED_AFTER).strftime("%Y-%m-%dT%H:%M:%SZ")
        todo = [r[0] for r in self.db.execute(
            """SELECT number FROM prs WHERE repo_id = ? AND is_first = 1 AND author_kind = 'person' AND opened >= ? AND opened <= ?
               AND outcome30 IS NULL AND COALESCE(state_now, '') != 'GONE' ORDER BY number DESC""", (repo["id"], start, old_enough))]
        fields = """number createdAt isDraft state mergedAt closedAt additions deletions author { login __typename }
                events: timelineItems(first: %d, itemTypes: %s) { %s }
                replies: timelineItems(first: %d, itemTypes: %s) { %s }""" % (FIRST_EVENTS, _EVENT_TYPES, _EVENT_FIELDS, FIRST_REPLIES, _REPLY_TYPES, _REPLY_FIELDS)

        def fetch(numbers: list[int], retries: int | None) -> dict:
            body = " ".join("p%d: pullRequest(number: %d) { %s }" % (n, n, fields) for n in numbers)
            data = self._ask(self._repo(owner, name, body), retries=retries)
            store.save_page(self.db, self.run_id, repo["id"], 2, "numbers:%d-%d" % (numbers[0], numbers[-1]), data)
            return data["repository"]

        size, steady, at, seen = BATCH, 0, 0, 0
        while at < len(todo):
            batch = todo[at:at + size]
            try:
                got = fetch(batch, retries=2 if len(batch) > 1 else None)
            except NotFound:
                # One of these PRs no longer exists. Read them one at a time to find which, and record it as gone.
                got = {}
                for n in batch:
                    try:
                        got.update(fetch([n], None))
                    except NotFound:
                        self.db.execute("UPDATE prs SET state_now = 'GONE', detail_at = ? WHERE repo_id = ? AND number = ?", (store.now_text(), repo["id"], n))
                        self.gone += 1
            except GitHubError:
                if len(batch) == 1:
                    raise
                size, steady = max(1, len(batch) // 2), 0
                self.log(f"    GitHub could not answer that batch; asking for {size} PRs at a time")
                continue
            for n in batch:
                pr = got.get("p%d" % n)
                if pr is not None:
                    self._save(repo["id"], self._judge(owner, name, pr))
                    seen += 1
            at += len(batch)
            self.db.commit()                      # a stopped run carries on from the PRs that still have no detail
            steady += 1
            if size < BATCH and steady >= STEADY_PAGES:
                size, steady = min(BATCH, size * 2), 0
            if seen and seen % 500 < len(batch):
                self.log(f"    detail: {seen:,} of {len(todo):,} first PRs read")
        store.set_merged30(self.db, repo["id"])
        self.db.execute("UPDATE repos SET p2_done = 1 WHERE id = ?", (repo["id"],))
        self.db.commit()

    def detail_all(self, full_name: str) -> None:
        """Optional later pass: full detail for every PR opened in the last 24 months, not only first PRs.

        About nine times the work of `detail`. Nothing in the headline findings
        needs it; it adds who-closed and reply figures for established contributors.
        """
        owner, name = full_name.split("/", 1)
        repo = store.repo_row(self.db, full_name)
        self.current, self.current_id = full_name, repo["id"]
        if repo["full_done"]:
            return
        start = repo["p2_window_start"] or (self.now - WINDOW).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.db.execute("UPDATE repos SET p2_window_start = ? WHERE id = ?", (start, repo["id"]))
        cursor, seen, size, steady = repo["full_cursor"], 0, DETAIL_PAGE, 0
        while True:
            try:
                data = self._ask(self._repo(owner, name, """pullRequests(first: %d%s, orderBy: {field: CREATED_AT, direction: DESC}) {
              pageInfo { hasNextPage endCursor }
              nodes { number createdAt isDraft state mergedAt closedAt additions deletions author { login __typename }
                events: timelineItems(first: %d, itemTypes: %s) { %s }
                replies: timelineItems(first: %d, itemTypes: %s) { %s } } }"""
                                            % (size, self._after(cursor), FIRST_EVENTS, _EVENT_TYPES, _EVENT_FIELDS, FIRST_REPLIES, _REPLY_TYPES, _REPLY_FIELDS)),
                                 retries=2 if size > SMALLEST_PAGE else None)
            except NotFound:
                raise
            except GitHubError:
                if size <= SMALLEST_PAGE:
                    raise
                size, steady = max(SMALLEST_PAGE, size // 2), 0
                self.log(f"    GitHub could not answer that page; asking for {size} PRs at a time")
                continue
            steady += 1
            if size < DETAIL_PAGE and steady >= STEADY_PAGES:      # try larger again only after a good run, so a heavy repository does not flip back and forth
                size, steady = min(DETAIL_PAGE, size * 2), 0
            store.save_page(self.db, self.run_id, repo["id"], 2, cursor, data)
            prs = data["repository"]["pullRequests"]
            reached_start = False
            for pr in prs["nodes"]:
                if pr is None:
                    raise GitHubError(f"{full_name}: GitHub returned an empty pull request on a page")   # never skipped silently (R9)
                if pr["createdAt"] < start:
                    reached_start = True
                    break
                row = self._judge(owner, name, pr)
                self.db.execute("INSERT OR IGNORE INTO prs (repo_id, number, author, author_kind, opened) VALUES (?, ?, ?, ?, ?)",
                                (repo["id"], row["number"], row["author"], row["author_kind"], row["opened"]))
                self.db.execute("""UPDATE prs SET began_draft = :began_draft, ready_at = :ready_at, merged_at = :merged_at, closed_at = :closed_at,
                    state_now = :state_now, closed_by = :closed_by, outcome30 = :outcome30, first_reply_at = :first_reply_at,
                    first_member_reply_at = :first_member_reply_at, reply7_any = :reply7_any, reply7_member = :reply7_member,
                    additions = :additions, deletions = :deletions, detail_at = :detail_at
                    WHERE repo_id = :repo_id AND number = :number""", {**row, "repo_id": repo["id"], "detail_at": store.now_text()})
                self.detailed += 1
                seen += 1
            cursor = prs["pageInfo"]["endCursor"]
            done = reached_start or not prs["pageInfo"]["hasNextPage"]
            self.db.execute("UPDATE repos SET full_cursor = ?, full_done = ? WHERE id = ?", (cursor, int(done), repo["id"]))
            self.db.commit()
            if seen and seen % 400 == 0:
                self.log(f"    detail: {seen:,} PRs read")
            if done:
                break
        store.mark_first_prs(self.db, repo["id"])
        self.db.commit()


def page_prs(data: dict) -> list[dict]:
    """The pull requests in a stored pass-2 page, whichever way it was asked for (a page of the list, or a batch by number)."""
    repo = data.get("repository") or {}
    if "pullRequests" in repo:
        return [pr for pr in repo["pullRequests"]["nodes"] if pr]
    return [pr for key, pr in repo.items() if key[:1] == "p" and key[1:].isdigit() and pr]


class Rejudger(Collector):
    """Work out every outcome again from the stored GitHub pages, without calling GitHub.

    Needed when a rule changes after collection, most often when an account is
    added to the bot list. Each PR is judged against the time its page was
    fetched, never today's date: the stored page knows nothing later than that.
    """

    def __init__(self, db: sqlite3.Connection, key: bytes, log=print):   # deliberately does not start a run
        self.db, self.key, self.log = db, key, log
        self.missing = 0
        self.current_id = None
        self.members = set()

    def _stored(self, cursor_key: str) -> dict | None:
        row = self.db.execute("SELECT body FROM raw_pages WHERE repo_id = ? AND pass = 3 AND cursor = ? ORDER BY id DESC LIMIT 1",
                              (self.current_id, cursor_key)).fetchone()
        return json.loads(zlib.decompress(row[0])) if row else None

    def _rest(self, owner, name, number, alias, types, fields, cursor, enough=None) -> list[dict]:
        nodes: list[dict] = []
        for _ in range(20):
            data = self._stored(f"{number}:{alias}:{cursor}")
            if data is None:
                self.missing += 1          # the follow-up page was not kept; the PR is judged on its first page
                break
            part = data["repository"]["pullRequest"][alias]
            nodes += part["nodes"]
            if not part["pageInfo"]["hasNextPage"] or (enough and enough(nodes)):
                break
            cursor = part["pageInfo"]["endCursor"]
        return nodes

    def run(self) -> dict:
        changed = judged = kinds = 0
        for repo in self.db.execute("SELECT * FROM repos ORDER BY id").fetchall():
            owner, name = repo["full_name"].split("/", 1)
            self.current_id = repo["id"]
            start = repo["p2_window_start"] or ""
            # Who counts as a project member is worked out again too: an account now known to be a bot must not stay on the list.
            self.db.execute("DELETE FROM maintainers WHERE repo_id = ?", (repo["id"],))
            self.window_start = start
            for (blob,) in self.db.execute("SELECT body FROM raw_pages WHERE repo_id = ? AND pass IN (1, 4) ORDER BY id", (repo["id"],)).fetchall():
                for pr in json.loads(zlib.decompress(blob))["repository"]["pullRequests"]["nodes"]:
                    self._note_merger(repo["id"], pr)
            self.members = {r[0] for r in self.db.execute("SELECT author FROM maintainers WHERE repo_id = ?", (repo["id"],))}
            # Who is a bot may have changed for PR authors too.
            for (blob,) in self.db.execute("SELECT body FROM raw_pages WHERE repo_id = ? AND pass = 1 ORDER BY id", (repo["id"],)).fetchall():
                for pr in json.loads(zlib.decompress(blob))["repository"]["pullRequests"]["nodes"]:
                    author = pr.get("author") or {}
                    done = self.db.execute("UPDATE prs SET author_kind = ? WHERE repo_id = ? AND number = ? AND author_kind != ? AND COALESCE(state_now, '') != 'GONE'",
                                           (kind := rules.author_kind(author.get("login"), author.get("__typename")), repo["id"], pr["number"], kind))
                    kinds += done.rowcount
            for fetched, blob in self.db.execute("SELECT fetched, body FROM raw_pages WHERE repo_id = ? AND pass = 2 ORDER BY id", (repo["id"],)).fetchall():
                self.now = rules.parse_time(fetched)
                for pr in page_prs(json.loads(zlib.decompress(blob))):
                    if pr["createdAt"] < start:
                        continue
                    row = self._judge(owner, name, pr)
                    old = self.db.execute("SELECT outcome30, reply7_any, reply7_member, author_kind FROM prs WHERE repo_id = ? AND number = ?",
                                          (repo["id"], row["number"])).fetchone()
                    judged += 1
                    if old is None or tuple(old) != (row["outcome30"], row["reply7_any"], row["reply7_member"], row["author_kind"]):
                        changed += 1
                    self.db.execute("""UPDATE prs SET author_kind = :author_kind, began_draft = :began_draft, ready_at = :ready_at, closed_by = :closed_by,
                        outcome30 = :outcome30, first_reply_at = :first_reply_at, first_member_reply_at = :first_member_reply_at,
                        reply7_any = :reply7_any, reply7_member = :reply7_member
                        WHERE repo_id = :repo_id AND number = :number AND COALESCE(state_now, '') != 'GONE'""",
                                    {**row, "repo_id": repo["id"]})
            store.mark_first_prs(self.db, repo["id"])
            store.set_merged30(self.db, repo["id"])
            self.db.commit()
        return {"judged": judged, "changed": changed, "author_kinds_changed": kinds, "follow_up_pages_missing": self.missing}
