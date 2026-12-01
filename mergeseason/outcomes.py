"""Design spec R4: what had happened to a pull request 30 days after it was opened.

Everything here is pure: it takes times and names that were already read from
GitHub and returns the answer. Each function has its own tests in tests/.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from . import rules

JUDGED_AFTER = timedelta(days=30)
REPLY_WINDOW = timedelta(days=7)
# GitHub's roles for people who belong to the project. These are today's roles,
# not the roles on the day of the comment: GitHub does not keep the history.
MAINTAINER_ROLES = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
OUTCOMES = ("merged", "closed_author", "closed_other", "open_reply", "open_no_reply")


def ready_time(opened: datetime, is_draft_now: bool, draft_events: list[tuple[str, datetime]]) -> tuple[bool, datetime | None]:
    """Whether the PR began as a draft, and when it was first ready for review.

    `draft_events` are ("ready" | "draft", time) in time order. A PR that began
    ready is ready from the moment it was opened. A draft never marked ready has
    no ready time.
    """
    if not draft_events:
        return (True, None) if is_draft_now else (False, opened)
    kind, when = draft_events[0]
    if kind == "ready":            # the first change was draft -> ready, so it began as a draft
        return True, when
    return False, opened           # the first change was ready -> draft, so it began ready


def state_at(when: datetime, merged_at: datetime | None,
             state_events: list[tuple[str, datetime, str | None, str | None]]) -> tuple[str, tuple[str | None, str | None] | None]:
    """The PR's state at `when`: ("merged" | "closed" | "open", who closed it).

    `state_events` are ("closed" | "reopened", time, actor login, actor type) in
    time order. A PR closed on day 5 and reopened on day 10 is open on day 30.
    """
    if merged_at is not None and merged_at <= when:
        return "merged", None
    state, closer = "open", None
    for kind, at, login, typename in state_events:
        if at > when:
            break
        if kind == "closed":
            state, closer = "closed", (login, typename)
        elif kind == "reopened":
            state, closer = "open", None
    return state, closer


def closed_by(author: str | None, closer: tuple[str | None, str | None] | None) -> str:
    """"author", "other", "bot" or "unknown" for the account that closed a PR."""
    if closer is None or not closer[0]:
        return "unknown"
    login, typename = closer
    if rules.author_kind(login, typename) == "bot":
        return "bot"
    if author and login.lower() == author.lower():
        return "author"
    return "other"


def first_replies(author: str | None, replies: list[tuple[datetime, str | None, str | None, str | None]]) -> tuple[datetime | None, datetime | None]:
    """Times of the first reply from any other person, and from a project member.

    `replies` are (time, login, account type, role) for comments and reviews in
    time order. The PR's author, bots and deleted accounts are not replies.
    """
    first_any = first_member = None
    mine = (author or "").lower()
    for at, login, typename, role in replies:
        if rules.author_kind(login, typename) != "person" or login.lower() == mine:
            continue
        if first_any is None:
            first_any = at
        if first_member is None and role in MAINTAINER_ROLES:
            first_member = at
        if first_any and first_member:
            break
    return first_any, first_member


def outcome_at_day_30(opened: datetime, now: datetime, author: str | None, merged_at: datetime | None,
                      state_events: list, first_reply_at: datetime | None) -> tuple[str | None, str | None]:
    """(outcome, closed_by) judged 30 days after opening, or (None, None) if the PR is younger.

    The outcome is one of OUTCOMES, or "closed_unknown" when GitHub does not say
    who closed it: a missing value is never guessed (R9).
    """
    day30 = opened + JUDGED_AFTER
    if now < day30:
        return None, None
    state, closer = state_at(day30, merged_at, state_events)
    if state == "merged":
        return "merged", None
    if state == "closed":
        who = closed_by(author, closer)
        if who == "unknown":
            return "closed_unknown", who
        return ("closed_author" if who == "author" else "closed_other"), who
    replied = first_reply_at is not None and first_reply_at <= day30
    return ("open_reply" if replied else "open_no_reply"), None


def replied_within_window(ready_at: datetime | None, now: datetime, reply_at: datetime | None) -> bool | None:
    """True or False for "a reply within 7 days of being ready", or None when it cannot be judged.

    None for a draft never marked ready, and while the 7 days are still running.
    A reply made while the PR was still a draft counts.
    """
    if ready_at is None or now < ready_at + REPLY_WINDOW:
        return None
    return reply_at is not None and reply_at <= ready_at + REPLY_WINDOW
