from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest

import scrape_jobs
from job_scraper import discovery


@pytest.mark.parametrize("specific_countries_only", [False, True])
def test_scrape_searches_each_target_filter(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, specific_countries_only: bool
) -> None:
    target_filters = tmp_path / "target-filters.txt"
    target_filters.write_text(" visa sponsorship\n\nVisa Process Sponsorship  ", encoding="utf-8-sig")
    monkeypatch.setattr(scrape_jobs, "TARGET_FILTERS_FILE", target_filters)
    target_locations = tmp_path / "target-locations.txt"
    target_locations.write_text("Canada\nUnited Kingdom\n", encoding="utf-8")
    monkeypatch.setattr(scrape_jobs, "TARGET_LOCATIONS_FILE", target_locations)
    exclusions = tmp_path / "exclusions.txt"
    exclusions.write_text("no visa sponsorship\n", encoding="utf-8")
    monkeypatch.setattr(scrape_jobs, "EXCLUSIONS_FILE", exclusions)

    playwright = Mock()
    browser = playwright.chromium.connect_over_cdp.return_value
    page = Mock()
    browser.contexts = [Mock()]
    browser.contexts[0].new_page.return_value = page
    monkeypatch.setattr(scrape_jobs, "sync_playwright", Mock(return_value=nullcontext(playwright)))
    posting = "https://jobs.lever.co/example/12345678-1234-1234-1234-123456789abc"
    monkeypatch.setattr(
        discovery, "search_page", Mock(return_value=[{"title": "Java Engineer", "href": posting}])
    )
    verify_rows = Mock(return_value=[])
    monkeypatch.setattr(scrape_jobs, "verify_rows", verify_rows)

    scrape_jobs.scrape(1, delay_seconds=0, specific_countries_only=specific_countries_only)

    queries = [parse_qs(urlsplit(call.args[0]).query)["q"][0] for call in page.goto.call_args_list]
    country_terms = [' AND "Canada"', ' AND "United Kingdom"'] if specific_countries_only else [""]
    assert queries == [
        f'site:{host} ("java" AND "{phrase}"{country_term}) -"no visa sponsorship"'
        for host in ("jobs.lever.co", "job-boards.greenhouse.io", "jobs.ashbyhq.com")
        for phrase in ("visa sponsorship", "Visa Process Sponsorship")
        for country_term in country_terms
    ]
    assert verify_rows.call_args.args[1] == [("Java Engineer", posting)]


@pytest.mark.parametrize(
    ("contents", "message"),
    [(None, "Could not read"), ("\n \n", "No target filters in")],
)
def test_invalid_target_filters_fail_before_chrome(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, contents: str | None, message: str
) -> None:
    target_filters = tmp_path / "target-filters.txt"
    if contents is not None:
        target_filters.write_text(contents, encoding="utf-8")
    monkeypatch.setattr(scrape_jobs, "TARGET_FILTERS_FILE", target_filters)
    sync_playwright = Mock()
    monkeypatch.setattr(scrape_jobs, "sync_playwright", sync_playwright)

    with pytest.raises(RuntimeError, match=message) as error:
        scrape_jobs.scrape(1)

    assert str(target_filters) in str(error.value)
    sync_playwright.assert_not_called()
