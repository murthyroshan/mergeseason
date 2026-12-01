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
    entries, evidence = export.build(db, picks, [{"slug": "org", "tech_tags": "['python']"}], PERIODS)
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
    assert page.locator("#rows > tr").count() == 3
    assert "3 of 3 organisations shown (1 with figures)" in page.locator("#count").inner_text()
    row = page.locator("#rows > tr", has_text="org/repo")
    assert "Too few to give a rate" in row.inner_text() and "%" not in row.inner_text()        # two first PRs: counts only (R7)
    assert "Umbrella organisation: see its member projects" in page.locator("#rows").inner_text()
    assert "Not available" in page.locator("#rows > tr", has_text="Zeta").inner_text()         # never zeros (R9)
    assert problems == []
    page.close()


def test_text_from_the_data_is_never_run_as_html(browser, site):
    page, problems = open_page(browser, site)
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
    page.select_option("#period", "in")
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
