"""The organisation list and the repository picker, tested without the network."""
import csv
import re
from datetime import datetime, timezone

import pytest

from mergeseason import gsoc, picker
from mergeseason.gh import GitHubError, NotFound

NOW = datetime(2026, 11, 30, tzinfo=timezone.utc)


# --- reading an organisation's source link ----------------------------------

def test_a_link_to_one_repository():
    assert gsoc.parse_source("https://github.com/numpy/numpy") == gsoc.Source("repo", "numpy", "numpy")
    assert gsoc.parse_source("https://github.com/numfocus/gsoc#organizations").repo == "gsoc"


def test_a_link_to_an_account_with_many_repositories():
    assert gsoc.parse_source("https://github.com/rizinorg") == gsoc.Source("owner", "rizinorg")
    assert gsoc.parse_source("https://github.com/orgs/QubesOS/repositories") == gsoc.Source("owner", "QubesOS")


def test_a_search_page_is_not_an_account():
    assert gsoc.parse_source("https://github.com/search?q=topic:gsoc-2026+org:mandiant").kind == "unreadable"


def test_code_hosted_elsewhere_is_not_covered():
    assert gsoc.parse_source("https://git.sagemath.org/sage.git/").kind == "not_github"
    assert gsoc.parse_source("https://gitlab.com/inkscape/inkscape").kind == "not_github"


def test_a_missing_link_is_unreadable():
    assert gsoc.parse_source(None).kind == "unreadable"
    assert gsoc.parse_source("  ").kind == "unreadable"


def test_a_changed_api_shape_is_rejected():
    with pytest.raises(ValueError):
        gsoc.check_shape({"message": "moved"})
    with pytest.raises(ValueError):
        gsoc.check_shape([{"name": "x", "slug": "x"}] * 60)        # no source_code field


# --- the picker --------------------------------------------------------------

def node(name, **changes):
    base = {"name": name, "nameWithOwner": changes.pop("nameWithOwner", f"acme/{name}"), "isArchived": False, "isFork": False, "isMirror": False, "mirrorUrl": None,
            "hasIssuesEnabled": True, "description": "code", "pullRequestCreationPolicy": "ALL",
            "pullRequests": {"totalCount": 500}, "repositoryTopics": {"nodes": []}}
    return base | changes


class FakeClient:
    """Answers the picker's two kinds of question from a small table."""

    def __init__(self, repos, activity, fail=None):
        self.repos, self.activity, self.fail, self.calls = repos, activity, fail, 0

    def query(self, q):
        self.calls += 1
        if self.fail:
            raise self.fail
        if "repositoryOwner" in q:
            return {"repositoryOwner": {"repositories": {"nodes": self.repos}}}
        if "repository(owner" in q:
            return {"repository": self.repos[0]}
        if "c0:" in q:                                   # the one call that counts PRs for the shortlist
            names = re.findall(r"repo:[^/]+/(\S+) is:pr", q)
            self.searched = re.findall(r"repo:(\S+) is:pr", q)
            return {f"c{i}": {"issueCount": self.activity.get(n, (0,))[0]} for i, n in enumerate(names)}
        name = next(n for n in self.activity if f"/{n} is:pr" in q)
        opened, merged, unmerged, recent = self.activity[name]
        return {"opened": {"issueCount": opened}, "merged": {"issueCount": merged},
                "unmerged": {"issueCount": unmerged}, "recent": {"issueCount": recent}}


ORG = {"slug": "acme", "name": "Acme", "source_code": "https://github.com/acme"}


def test_the_busiest_usable_repository_is_picked_and_the_website_is_skipped():
    client = FakeClient([node("acme.org"), node("engine"), node("plugins")],
                        {"engine": (300, 200, 60, 40), "plugins": (50, 30, 10, 5)})
    row = picker.pick_one(client, ORG, set(), NOW)
    assert (row["status"], row["repo"], row["prs_12m"]) == ("scored", "acme/engine", 300)
    assert "1 skipped" in row["reason"]


def test_a_renamed_repository_is_searched_and_recorded_under_its_current_name():
    """projectmesa/mesa moved to mesa/mesa; searching the old name finds nothing."""
    org = ORG | {"source_code": "https://github.com/projectmesa/mesa"}
    client = FakeClient([node("mesa", nameWithOwner="mesa/mesa")], {"mesa": (400, 300, 50, 60)})
    row = picker.pick_one(client, org, set(), NOW)
    assert client.searched == ["mesa/mesa"]
    assert (row["status"], row["repo"], row["prs_12m"]) == ("scored", "mesa/mesa", 400)


def test_an_umbrella_organisation_is_not_scored_and_costs_no_api_calls():
    client = FakeClient([], {})
    row = picker.pick_one(client, ORG, {"acme"}, NOW)
    assert row["status"] == "umbrella" and client.calls == 0


def test_an_organisation_off_github_is_listed_as_not_covered():
    row = picker.pick_one(FakeClient([], {}), ORG | {"source_code": "https://gitlab.com/acme"}, set(), NOW)
    assert row["status"] == "not_covered"


def test_too_few_pull_requests_is_said_plainly():
    client = FakeClient([node("engine")], {"engine": (7, 5, 1, 2)})
    assert picker.pick_one(client, ORG, set(), NOW)["status"] == "too_few_prs"


def test_a_project_that_merges_elsewhere_is_flagged_not_scored():
    client = FakeClient([node("engine")], {"engine": (90, 1, 70, 0)})
    assert picker.pick_one(client, ORG, set(), NOW)["status"] == "merges_outside"


def test_only_websites_and_forks_means_a_person_must_look():
    client = FakeClient([node("website"), node("upstream", isFork=True)], {})
    row = picker.pick_one(client, ORG, set(), NOW)
    assert row["status"] == "needs_review" and "fork" in row["reason"] and "not_code" in row["reason"]


def test_a_missing_account_needs_review_but_a_silent_github_is_unavailable():
    """Design spec R9: 'GitHub did not answer' is never recorded as a fact about the project."""
    assert picker.pick_one(FakeClient([], {}, fail=NotFound("x")), ORG, set(), NOW)["status"] == "needs_review"
    assert picker.pick_one(FakeClient([], {}, fail=GitHubError("rate limit")), ORG, set(), NOW)["status"] == "unavailable"


def test_overrides_replace_or_skip_a_pick(tmp_path):
    path = tmp_path / "overrides.csv"
    path.write_text("slug,action,repo,reason\nacme,use,acme/core,the engine moved\nbeta,skip,,course material\n", encoding="utf-8")
    rows = [{"slug": "acme", "repo": "acme/engine", "status": "scored", "reason": ""},
            {"slug": "beta", "repo": "beta/x", "status": "scored", "reason": ""}]
    out = picker.apply_overrides(rows, path)
    assert (out[0]["repo"], out[0]["status"]) == ("acme/core", "override")
    assert out[1]["status"] == "skipped" and "course material" in out[1]["reason"]


def test_an_override_for_an_unknown_organisation_is_an_error(tmp_path):
    path = tmp_path / "overrides.csv"
    path.write_text("slug,action,repo,reason\nnope,skip,,x\n", encoding="utf-8")
    with pytest.raises(ValueError):
        picker.apply_overrides([{"slug": "acme"}], path)


def test_a_stopped_run_resumes_and_retries_only_what_was_unavailable(tmp_path):
    out = tmp_path / "picks.csv"
    with out.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=picker.FIELDS); w.writeheader()
        w.writerow({k: "" for k in picker.FIELDS} | {"slug": "acme", "name": "Acme", "status": "scored", "repo": "acme/old"})
        w.writerow({k: "" for k in picker.FIELDS} | {"slug": "beta", "name": "Beta", "status": "unavailable"})
    client = FakeClient([node("engine", nameWithOwner="beta/engine")], {"engine": (100, 60, 20, 9)})
    orgs = [ORG, {"slug": "beta", "name": "Beta", "source_code": "https://github.com/beta"}]
    rows = picker.pick_all(client, orgs, set(), out, NOW)
    assert rows[0]["repo"] == "acme/old"            # kept from the earlier run
    assert rows[1]["repo"] == "beta/engine"         # tried again


def test_the_main_repository_is_found_even_when_many_others_were_pushed_more_recently():
    # 60 small plugin repositories were pushed after the main one. Counting only the most recent few missed it.
    repos = [node(f"plugin-{i}") for i in range(60)] + [node("core")]
    activity = {f"plugin-{i}": (30, 20, 5, 3) for i in range(60)} | {"core": (900, 600, 100, 80)}
    row = picker.pick_one(FakeClient(repos, activity), ORG, set(), NOW)
    assert (row["status"], row["repo"], row["prs_12m"]) == ("scored", "acme/core", 900)
    assert "among 61 usable repositories" in row["reason"]


def test_a_pick_led_by_one_person_or_by_bots_is_marked_for_the_reviewer():
    def authored(*logins):
        return {"repository": {"pullRequests": {"nodes": [{"author": {"login": name, "__typename": kind}} for name, kind in logins]}}}

    class Solo(FakeClient):
        answer = None

        def query(self, q):
            if "pullRequests(last: 100)" in q:
                return self.answer
            return super().query(q)

    client = Solo([node("engine")], {"engine": (300, 200, 60, 40)})
    client.answer = authored(*[("sam", "User")] * 80, *[("lee", "User")] * 20)
    assert "CHECK: 80 of the last 100 PRs are from one person" in picker.pick_one(client, ORG, set(), NOW)["reason"]
    client.answer = authored(*[("renovate[bot]", "Bot")] * 60, *[(f"p{i}", "User") for i in range(40)])
    assert "CHECK: 60 of the last 100 PRs are from bots" in picker.pick_one(client, ORG, set(), NOW)["reason"]
    client.answer = authored(*[(f"p{i}", "User") for i in range(100)])
    row = picker.pick_one(client, ORG, set(), NOW)
    assert row["status"] == "scored" and "CHECK" not in row["reason"]
