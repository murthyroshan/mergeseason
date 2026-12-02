"""The site, in a real browser, against a small made-up data set.

Skipped when Playwright or a browser is not installed: it is a development check, not a dependency.
"""
import functools
import http.server
import shutil
import threading
from pathlib import Path

import pytest

from mergeseason import export, findings

from test_outcomes_and_collect import PERIODS, PretendGitHub, run_collection

sync_api = pytest.importorskip("playwright.sync_api")
SITE = Path(__file__).parent.parent / "site"
NASTY = '<img src=x onerror="document.title=1">'           # an organisation name that tries to be HTML


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as pw:
        for options in ({}, {"channel": "msedge"}, {"channel": "chrome"}):
            try:
                found = pw.chromium.launch(**options)
                break
            except Exception:
                found = None
        if found is None:
            pytest.skip("no browser available for Playwright")
        yield found
        found.close()


@pytest.fixture()
def site(tmp_path):
    """A copy of the site with data exported from the pretend repository, served on a free local port."""
    root = tmp_path / "site"
    root.mkdir()
    for item in SITE.iterdir():
        if item.is_file():
            shutil.copy(item, root / item.name)
    db, repo, _ = run_collection(tmp_path, PretendGitHub())
    db.execute("INSERT INTO orgs (slug, years) VALUES ('org', '2026')")
    db.execute("UPDATE repos SET org_slug = 'org'")
    picks = [
        {"slug": "org", "name": "Org", "status": "scored", "repo": "org/repo"},
        {"slug": "bad", "name": NASTY, "status": "umbrella", "repo": ""},
        {"slug": "new", "name": "Zeta, not collected", "status": "scored", "repo": "zeta/zeta"},
    ]
    listed = [{"slug": "org", "tech_tags": "['python']", "tagline": NASTY, "categories": ["Web"], "ideas_link": "https://example.org/ideas",
               "website_url": "javascript:document.title=2", "contributor_guidance_url": "https://example.org/guide",
               "direct_comm_methods": [{"name": "email", "value": "mentor@example.org"}, {"name": "chat", "value": "https://chat.example.org"}]},
              {"slug": "bad", "categories": ["Data"]}]
    extra = {"archive": {"accepted": {2025: set(), 2026: {"org"}}, "projects": {2026: {"org": 3}}}, "contributing": {"org/repo": "https://github.com/org/repo/blob/main/CONTRIBUTING.md"}}
    entries, evidence = export.build(db, picks, listed, PERIODS, extra)
    comparison = {**findings.build(db, PERIODS), "collection": export.collection_counts(db, entries), "periods": PERIODS}
    export.write(root / "data", entries, evidence, comparison, generated="2026-12-01T00:00:00Z")
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(root))
    handler.log_message = lambda *a, **k: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/"
    server.shutdown()


def open_page(browser, url, width=1280):
    page = browser.new_page(viewport={"width": width, "height": 900})
    problems = []
    page.on("console", lambda m: problems.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: problems.append(str(e)))
    page.goto(url, wait_until="networkidle")
    return page, problems


def test_the_table_lists_every_organisation_with_counts_and_plain_statuses(browser, site):
    page, problems = open_page(browser, site)
    # To start with, only organisations with figures are listed, and the page says how many are not.
    assert page.locator("#rows > tr").count() == 1
    assert page.locator("#count").inner_text() == "Showing 1 of 1 organisations with figures. 2 more have no figures."
    page.uncheck("#withfig")
    assert page.locator("#rows > tr").count() == 3
    assert page.locator("#count").inner_text() == "Showing 3 of 3 organisations."
    row = page.locator("#rows > tr", has_text="org/repo")
    assert "Too few to give a rate" in row.inner_text() and "%" not in row.inner_text()        # two first PRs: counts only (R7)
    assert "Umbrella organisation: see its member projects" in page.locator("#rows").inner_text()
    assert "Not available" in page.locator("#rows > tr", has_text="Zeta").inner_text()         # never zeros (R9)
    assert problems == []
    page.close()


def test_text_from_the_data_is_never_run_as_html(browser, site):
    page, problems = open_page(browser, site)
    page.uncheck("#withfig")
    assert page.locator("#rows img").count() == 0
    assert NASTY in page.locator("#rows").inner_text()            # shown as the characters it is
    assert page.title() == "MergeSeason"
    page.close()


def test_all_figures_and_the_pull_request_numbers_can_be_opened(browser, site):
    page, problems = open_page(browser, site)
    page.click("button.ev")
    detail = page.locator("tr.detail")
    assert "Closed by its author: 1 of 2" in detail.inner_text()
    page.click("text=Show the pull request numbers")
    page.wait_for_selector(".nums a")
    links = page.eval_on_selector_all(".nums a", "els => els.map(a => a.href)")
    assert sorted(links) == ["https://github.com/org/repo/pull/2", "https://github.com/org/repo/pull/3"]
    assert page.eval_on_selector_all(".nums a", "els => els.every(a => a.rel.includes('noopener'))")
    assert problems == []
    page.close()


def test_search_and_the_period_switch_change_what_is_shown(browser, site):
    page, problems = open_page(browser, site)
    page.fill("#q", "python")
    page.wait_for_timeout(400)
    assert page.locator("#rows > tr").count() == 1
    page.check('input[name="period"][value="in"]', force=True)
    assert "opened in the application period" in page.locator("#cap").inner_text()
    assert page.locator("#rows > tr").first.locator("td").first.inner_text() == "1"
    page.close()


@pytest.mark.parametrize("name", ["index.html", "findings.html", "method.html", "maintainers.html"])
def test_every_page_loads_without_errors_and_fits_a_phone(browser, site, name):
    page, problems = open_page(browser, site + name, width=390)
    assert page.locator("h1").count() == 1
    assert page.locator("nav a[aria-current]").count() == 1
    assert not page.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth")
    for href in set(page.eval_on_selector_all("a[href]", "els => els.map(a => a.getAttribute('href'))")):
        if not href.startswith("http"):
            assert page.request.get(site + href).status == 200, href
    assert problems == []
    page.close()


def test_a_missing_data_file_shows_a_plain_message_and_nothing_stale(browser, site, tmp_path):
    (tmp_path / "site" / "data" / "orgs.json").unlink()
    page, problems = open_page(browser, site)
    assert "could not be loaded" in page.locator("#rows").inner_text()
    page.close()


def test_a_long_list_is_shown_a_page_at_a_time(browser, tmp_path):
    """With many organisations, 30 are shown first and a button brings the next 30."""
    import functools, http.server, json, shutil, threading
    root = tmp_path / "many"
    root.mkdir()
    for item in SITE.iterdir():
        if item.is_file():
            shutil.copy(item, root / item.name)
    (root / "data").mkdir()
    figures = {"first_prs": 20, "merged": 5, "closed_author": 3, "closed_other": 2, "open_reply": 6, "open_no_reply": 4, "closed_unknown": 0,
               "reply7_project": [8, 20], "reply7_anyone": [10, 20], "drafts_never_ready": 0, "merge_rate_range": [0.1, 0.5]}
    orgs = [{"slug": f"org{i:02d}", "name": f"Org {i:02d}", "tech": ["python"], "repo": f"o/r{i}", "status": "scored", "pr_policy": "ALL",
             "partial_history": False, "accepted_years": [2026], "periods": {"all": figures, "in": figures, "out": figures}} for i in range(70)]
    (root / "data" / "orgs.json").write_text(json.dumps({"schema": 1, "generated": "2026-12-01T00:00:00Z", "organisations": orgs}), encoding="utf-8")
    (root / "data" / "findings.json").write_text("{}", encoding="utf-8")
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(root))
    handler.log_message = lambda *a, **k: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        page, problems = open_page(browser, f"http://127.0.0.1:{server.server_address[1]}/")
        assert page.locator("#rows > tr").count() == 30
        assert page.locator("#count").inner_text() == "Showing 30 of 70 organisations with figures."
        assert page.locator("#more").inner_text() == "Show 30 more"
        page.click("#more")
        assert page.locator("#rows > tr").count() == 60
        page.click("#more")
        assert page.locator("#rows > tr").count() == 70 and page.locator("#more").is_hidden()
        assert "25%" in page.locator("#rows > tr").first.inner_text()        # 5 of 20: a rate is shown from 10 upwards
        page.close()
    finally:
        server.shutdown()


def test_all_figures_opens_the_official_links_and_the_plain_counts(browser, site):
    page, problems = open_page(browser, site)
    page.click("button.ev")
    detail = page.locator("tr.detail")
    links = dict(page.eval_on_selector_all("tr.detail .links a", "els => els.map(a => [a.textContent, a.href])"))
    assert links["GSoC ideas list"] == "https://example.org/ideas" and links["Contributor guide"] == "https://example.org/guide"
    assert links["Chat"] == "https://chat.example.org/" and links["CONTRIBUTING file"].endswith("/CONTRIBUTING.md")
    assert links["Issues for newcomers"] == "https://github.com/org/repo/contribute"
    assert "Website" not in links                                  # a link that is not a web address is not shown at all
    assert page.eval_on_selector_all("tr.detail .links a", "els => els.every(a => a.rel.includes('noopener') && a.target === '_blank')")
    text = detail.inner_text()
    assert "mentor@example.org" not in page.content()               # a mentor's email address never reaches the page
    assert NASTY in text and page.title() not in ("1", "2")        # the tagline is shown as text, and neither script ran
    assert "AI policy: not given in Google's list" in text
    assert "ACCEPTED INTO GSOC" in text.upper() and "1 of the 2 years from 2025 to 2026" in text
    assert "3 in 2026" in text and "Too few to say" in text         # R7: counts under 10 give no figure
    assert problems == []
    page.close()


def test_the_category_filter_narrows_the_list(browser, site):
    page, problems = open_page(browser, site)
    assert page.eval_on_selector_all("#cat option", "els => els.map(o => o.textContent)") == ["Any category", "Data", "Web"]
    page.uncheck("#withfig")
    assert page.locator("#rows > tr").count() == 3
    page.select_option("#cat", "Data")
    assert page.locator("#rows > tr").count() == 1 and "matching your search" in page.locator("#count").inner_text()
    page.select_option("#cat", "Web")
    assert page.locator("#rows > tr").first.locator("th .org").inner_text() == "Org"
    assert problems == []
    page.close()


def test_an_organisation_without_figures_still_offers_its_official_links(browser, site):
    page, problems = open_page(browser, site)
    page.uncheck("#withfig")
    page.select_option("#cat", "Data")                             # the umbrella organisation, which has no figures
    page.click("#rows button.ev")
    text = page.locator("tr.detail").inner_text()
    assert "Past GSoC projects" in text and "AI policy: not given" in text and "Every outcome" not in text
    assert page.locator("tr.detail button").count() == 0            # nothing to count, so no pull-request numbers to show
    page.click("#rows tr.muted button.ev")
    assert page.locator("tr.detail").count() == 0
    assert problems == []
    page.close()
