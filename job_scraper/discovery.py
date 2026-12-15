"""Discover candidate postings through Google Search."""

import logging
import re
import time
from collections.abc import Iterable, Iterator
from typing import TypedDict
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit, urlunsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page


log = logging.getLogger(__name__)

SEARCHES = (
    ("lever", 'site:jobs.lever.co ("java" AND "visa sponsorship")'),
    ("greenhouse", 'site:job-boards.greenhouse.io ("java" AND "visa sponsorship")'),
    ("ashby", 'site:jobs.ashbyhq.com ("java" AND "visa sponsorship")'),
)
UUID_PATTERN = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
POSTINGS = {
    "lever": ("jobs.lever.co", re.compile(rf"/[^/]+/{UUID_PATTERN}", re.I)),
    "greenhouse": ("job-boards.greenhouse.io", re.compile(r"/[^/]+/jobs/[0-9]+")),
    "ashby": ("jobs.ashbyhq.com", re.compile(rf"/[^/]+/{UUID_PATTERN}", re.I)),
}
NO_RESULTS = re.compile(
    r"did not match any documents|no results found|couldn't find any results", re.I
)


class SearchResult(TypedDict):
    title: str
    href: str


CandidateRow = tuple[str, str]


def search_url(query: str) -> str:
    return "https://www.google.com/search?" + urlencode({"q": query, "hl": "en"})


def posting_url(href: str, source: str) -> str | None:
    url = urlsplit(href)
    if url.path == "/url" and url.netloc in ("", "www.google.com"):
        params = parse_qs(url.query)
        target = params.get("q") or params.get("url")
        if not target:
            return None
        url = urlsplit(target[0])

    host, path_pattern = POSTINGS[source]
    path = url.path.rstrip("/")
    if url.scheme != "https" or url.netloc.lower() != host:
        return None
    if not path_pattern.fullmatch(path):
        return None
    return urlunsplit(("https", host, path, "", ""))


def extract_rows(
    results: Iterable[SearchResult], source: str, seen: set[str]
) -> Iterator[CandidateRow]:
    for result in results:
        title = result["title"].strip()
        try:
            url = posting_url(result["href"], source)
        except ValueError:
            continue
        if title and url and url not in seen:
            seen.add(url)
            yield title, url


def captcha_present(page: Page) -> bool | int:
    url = urlsplit(page.url)
    return url.hostname != "consent.google.com" and (
        url.path.startswith("/sorry")
        or page.locator('form#captcha-form, iframe[src*="recaptcha"]').count()
    )


def wait_for_captcha(page: Page) -> None:
    log.warning("Google presented a CAPTCHA. Solve it in Chrome to resume discovery.")
    try:
        while True:
            page.wait_for_timeout(1000)
            if page.is_closed():
                raise RuntimeError("Chrome tab closed while waiting for the CAPTCHA.")
            page.wait_for_load_state("domcontentloaded", timeout=0)
            if not captcha_present(page):
                return
    except PlaywrightError as error:
        if page.is_closed():
            raise RuntimeError("Chrome tab closed while waiting for the CAPTCHA.") from error
        raise


def search_page(page: Page) -> list[SearchResult]:
    if captcha_present(page):
        wait_for_captcha(page)
    url = urlsplit(page.url)
    if url.hostname == "consent.google.com":
        raise RuntimeError("Complete Google's consent prompt in Chrome, then rerun.")
    if url.hostname != "www.google.com" or url.path != "/search":
        raise RuntimeError("Google redirected the search. Check Google Search in Chrome.")

    results = page.locator("#search h3").evaluate_all(
        """headings => headings.flatMap(heading => {
            const link = heading.closest('a[href]');
            if (!link || heading.closest('#tads, #tadsb, [data-text-ad]')) return [];
            return [{title: heading.innerText, href: link.href}];
        })"""
    )
    if not results and not page.get_by_text(NO_RESULTS).count():
        raise RuntimeError("Unrecognized Google results page. Check Google Search in Chrome.")
    return results


def fetch_jobs(
    page: Page,
    max_pages: int,
    phrases: Iterable[str],
    delay_seconds: float = 2,
    *,
    countries: Iterable[str] = (),
) -> list[CandidateRow]:
    exclusions = [f'-"{phrase}"' for phrase in phrases]
    searches: Iterable[tuple[str, str]] = SEARCHES
    if countries:
        searches = [
            (source, f'{query.removesuffix(")")} AND "{country}")')
            for source, query in SEARCHES
            for country in countries
        ]
    rows = []
    seen = set()
    for source, query in searches:
        url = search_url(" ".join([query, *exclusions]))
        page.goto(url, wait_until="domcontentloaded")
        for page_number in range(max_pages):
            time.sleep(delay_seconds)
            rows.extend(extract_rows(search_page(page), source, seen))
            if page_number + 1 == max_pages:
                break
            next_link = page.locator("a#pnnext[href]").or_(
                page.get_by_role("link", name="Next", exact=True)
            ).first
            if not next_link.count():
                break
            href = next_link.get_attribute("href")
            if not href:
                break
            page.goto(urljoin(page.url, href), wait_until="domcontentloaded")
    return rows
