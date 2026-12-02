"""Each test states one rule from the design spec in plain English, then checks it."""
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from mergeseason import rules

PERIODS = json.loads((Path(__file__).parent.parent / "config" / "periods.json").read_text(encoding="utf-8"))


def at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


# --- R2: who is a person ----------------------------------------------------

@pytest.mark.parametrize("login,typename", [
    ("dependabot[bot]", "Bot"),        # GitHub says it is a bot
    ("renovate[bot]", "User"),         # the name ends in [bot], whatever the type says
    ("k8s-ci-robot", "User"),          # a project bot that is an ordinary account
    ("sympy-bot", "User"),
    ("codecov", "User"),               # on the known list
    ("some-project-ci", "User"),
    ("deploy-automation", "User"),
    ("AP-Review", "User"),             # an AI review tool run from an ordinary account
    ("ceph-jenkins", "User"),          # a build server that comments on every pull request
    ("jabref-machine", "User"),
    ("someone-machineaccount", "User"),
    ("freecad-ci-runner", "User"),
    ("llvmbot", "User"),
    ("SomeNameBot", "User"),           # ends in Bot with a capital B
    ("KotlinBuild", "User"),
    ("google-admin", "User"),
    ("r-ryantm", "User"),              # an update bot that opened over a third of one repository's pull requests
    ("bors", "User"), ("rustbot", "User"), ("rust-log-analyzer", "User"),
    ("CLAassistant", "User"), ("weblate", "User"), ("mttrbrts-agent", "User"),
])
def test_bots_are_recognised(login, typename):
    assert rules.author_kind(login, typename) == "bot"


@pytest.mark.parametrize("login", ["torvalds", "robotics-fan", "abbott", "cibot2000", "botanist"])
def test_people_with_botlike_names_are_still_people(login):
    """A name that merely contains 'bot' or 'ci' is a person."""
    assert rules.author_kind(login, "User") == "person"


def test_a_deleted_account_is_unknown_not_a_person():
    assert rules.author_kind(None, None) == "unknown"
    assert rules.author_kind("", "User") == "unknown"


# --- R8: repositories that are not scored -----------------------------------

def repo(**changes):
    base = {"name": "engine", "is_archived": False, "is_fork": False, "description": "A fast engine",
            "has_issues": True, "mirror_url": None, "topics": []}
    return base | changes


def test_an_ordinary_code_repository_is_scored():
    assert rules.repo_flag(repo()) is None


def test_archived_is_checked_before_everything_else():
    assert rules.repo_flag(repo(is_archived=True, is_fork=True, name="website")) == "archived"


def test_a_fork_is_not_scored():
    assert rules.repo_flag(repo(is_fork=True)) == "fork"


def test_a_read_only_mirror_is_not_scored():
    assert rules.repo_flag(repo(description="Read-only mirror of https://gitlab.gnome.org/GNOME/gitg", has_issues=False)) == "mirror"
    assert rules.repo_flag(repo(description="Mirror of the upstream tree")) == "mirror"


def test_a_tool_that_makes_mirrors_is_not_itself_a_mirror():
    assert rules.repo_flag(repo(description="A tool to create a mirror of a website")) is None


@pytest.mark.parametrize("name", ["website", "project-website", "docs", "kolibrios.org", "opensciencelabs.github.io",
                                  "gsoc", "gsoc-2026-ideas", "gsoc2026_projects", ".github", "awesome-project", "community"])
def test_websites_docs_and_application_repositories_are_not_code(name):
    assert rules.repo_flag(repo(name=name)) == "not_code"


@pytest.mark.parametrize("name", ["docsify", "metadata-parser", "communityhub", "webcore", "gsocket"])
def test_names_that_only_look_similar_are_still_code(name):
    """'gsoc' or 'docs' must be a whole part of the name, not a piece of a longer word."""
    assert rules.repo_flag(repo(name=name)) is None


def test_a_dummy_or_test_repository_is_not_code():
    assert rules.repo_flag(repo(name="testrepo")) == "not_code"
    assert rules.repo_flag(repo(name="bundles", description="A dummy repo for testing")) == "not_code"


def test_a_testing_framework_is_still_code():
    assert rules.repo_flag(repo(name="pytest-plugin", description="A framework for testing web apps")) is None


def test_a_topic_can_mark_a_repository_as_not_code():
    assert rules.repo_flag(repo(name="main", topics=["Documentation"])) == "not_code"


def test_a_project_that_merges_outside_github_is_flagged():
    """At least 20 closed in a year and under 5% recorded as merged."""
    assert rules.activity_flag(merged_last_year=0, closed_unmerged_last_year=40, merged_last_90_days=0) == "merges_outside"
    assert rules.activity_flag(merged_last_year=1, closed_unmerged_last_year=39, merged_last_90_days=1) == "merges_outside"


def test_few_closed_prs_are_not_enough_to_say_it_merges_outside():
    assert rules.activity_flag(merged_last_year=0, closed_unmerged_last_year=19, merged_last_90_days=0) == "quiet"


def test_no_merge_in_90_days_is_quiet():
    assert rules.activity_flag(merged_last_year=30, closed_unmerged_last_year=10, merged_last_90_days=0) == "quiet"


def test_an_active_repository_has_no_flag():
    assert rules.activity_flag(merged_last_year=30, closed_unmerged_last_year=10, merged_last_90_days=5) is None


# --- R5: application period -------------------------------------------------

def test_the_period_starts_when_google_announces_the_organisations():
    assert rules.period_year(at("2026-02-19T17:59:59"), PERIODS) is None
    assert rules.period_year(at("2026-02-19T18:00:00"), PERIODS) == 2026


def test_the_period_ends_at_the_proposal_deadline():
    assert rules.period_year(at("2026-03-31T17:59:59"), PERIODS) == 2026
    assert rules.period_year(at("2026-03-31T18:00:00"), PERIODS) is None


def test_each_year_has_its_own_dates():
    assert rules.period_year(at("2025-03-15T00:00:00"), PERIODS) == 2025
    assert rules.period_year(at("2025-02-20T00:00:00"), PERIODS) is None   # inside 2026's dates, a year early


def test_a_pr_counts_as_in_the_period_only_if_the_organisation_was_accepted_that_year():
    opened = at("2025-03-15T00:00:00")
    assert rules.in_application_period(opened, PERIODS, {2025, 2026}) is True
    assert rules.in_application_period(opened, PERIODS, {2026}) is False


@pytest.mark.parametrize("login", [
    "talbot", "abbot", "jtalbot",      # surnames that happen to end in "bot"
    # Made-up names in the shapes of real accounts that were checked by hand. Real people's names are not kept here (R10).
    "robot-to-the-moon", "example-tester", "sams-ai-automations", "KExample", "Helper2020x", "cexample",
    "samplebot", "Examplebot", "mathexbot", "r0xbot", "SDxExample", "Examplegalvani",
])
def test_people_whose_names_look_a_little_like_bots_are_still_people(login):
    # A lower-case "bot" ending, or "robot", "tester", "ai" or "automations" inside a name, is not enough to call someone a bot.
    assert rules.author_kind(login, "User") == "person"
