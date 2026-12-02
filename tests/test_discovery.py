from unittest.mock import Mock, call
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import Error as PlaywrightError

from job_scraper import discovery


SEARCH_URL = "https://www.google.com/search?q=java"
CAPTCHA_URL = "https://www.google.com/sorry/index"
BOARD_URL = "https://job-boards.greenhouse.io/company/jobs"


def test_search_resumes_after_manual_captcha_redirect(caplog):
    page = Mock(url=CAPTCHA_URL, **{"is_closed.return_value": False})
    results = [{"title": "Java developer", "href": f"{BOARD_URL}/1"}]
    page.locator.return_value.count.return_value = 0
    page.locator.return_value.evaluate_all.return_value = results

    def poll(_milliseconds):
        if page.wait_for_timeout.call_count == 2:
            page.url = SEARCH_URL

    page.wait_for_timeout.side_effect = poll

    assert discovery.search_page(page) == results
    assert page.wait_for_timeout.call_count == 2
    assert caplog.messages == [
        "Google presented a CAPTCHA. Solve it in Chrome to resume discovery."
    ]


def test_captcha_during_pagination_preserves_results(monkeypatch):
    monkeypatch.setattr(discovery, "SEARCHES", (("greenhouse", "java"),))
    monkeypatch.setattr(discovery.time, "sleep", Mock())
    page = Mock(url=SEARCH_URL, **{"is_closed.return_value": False})
    captcha = Mock()
    captcha.count.side_effect = [0, 1, 0]
    headings = Mock()
    headings.evaluate_all.side_effect = [
        [{"title": "First", "href": f"{BOARD_URL}/1"}],
        [{"title": "Second", "href": f"{BOARD_URL}/2"}],
    ]
    next_link = Mock()
    next_link.or_.return_value.first.count.return_value = 1
    next_link.or_.return_value.first.get_attribute.return_value = (
        "/search?q=java&start=10&hl=en"
    )
    page.locator.side_effect = {
        'form#captcha-form, iframe[src*="recaptcha"]': captcha,
        "#search h3": headings,
        "a#pnnext[href]": next_link,
    }.__getitem__

    assert discovery.fetch_jobs(page, max_pages=2, phrases=[]) == [
        ("First", f"{BOARD_URL}/1"),
        ("Second", f"{BOARD_URL}/2"),
    ]
    assert page.goto.call_args_list == [
        call(discovery.search_url("java"), wait_until="domcontentloaded"),
        call(f"{SEARCH_URL}&start=10&hl=en", wait_until="domcontentloaded"),
    ]
    next_link.or_.return_value.first.click.assert_not_called()
    page.wait_for_timeout.assert_called_once()


def test_chrome_tab_closure_ends_captcha_wait():
    page = Mock(url=CAPTCHA_URL)
    page.wait_for_timeout.side_effect = PlaywrightError("Target page has been closed")
    page.is_closed.return_value = True

    with pytest.raises(RuntimeError, match="Chrome tab closed while waiting for the CAPTCHA"):
        discovery.search_page(page)


@pytest.mark.parametrize(
    "countries",
    [(), ("Spain", "Portugal", "Canada", "United Kingdom", "Ireland", "Netherlands")],
)
def test_searches_by_board_and_country(monkeypatch, countries):
    page = Mock()
    lever = "https://jobs.lever.co/company/12345678-1234-1234-1234-123456789abc"
    greenhouse = f"{BOARD_URL}/1"
    monkeypatch.setattr(discovery, "search_page", lambda page: [
        {"title": "Lever job", "href": lever},
        {"title": "Greenhouse job", "href": greenhouse},
    ])

    assert discovery.fetch_jobs(
        page, max_pages=1, phrases=["no visa"], delay_seconds=0, countries=countries
    ) == [("Lever job", lever), ("Greenhouse job", greenhouse)]

    queries = [
        parse_qs(urlsplit(call.args[0]).query)["q"][0]
        for call in page.goto.call_args_list
    ]
    assert queries == [
        f'site:{host} ("java" AND "visa sponsorship"{country_term}) -"no visa"'
        for host in ("jobs.lever.co", "job-boards.greenhouse.io")
        for country_term in ([f' AND "{country}"' for country in countries] or [""])
    ]
