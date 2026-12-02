import argparse
import logging
import math
import sys
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError, sync_playwright
from psycopg import Error as DatabaseError

from job_scraper.discovery import fetch_jobs
from job_scraper.exclusions import (
    exclusion_patterns,
    load_location_exclusions,
    load_phrases,
    matches_exclusion,
)
from job_scraper.posting_http import fetch_posting_details, posting_page_exists
from repository.jobs import save_jobs


log = logging.getLogger(__name__)

EXCLUSIONS_FILE = Path(__file__).parent / "data" / "exclusions.txt"
LOCATION_EXCLUSIONS_FILE = EXCLUSIONS_FILE.with_name("location-exclusions.txt")
TARGET_LOCATIONS_FILE = EXCLUSIONS_FILE.with_name("target-locations.txt")


def verify_rows(request, rows, patterns, excluded_locations):
    verified = []
    failures = 0
    for title, url in rows:
        stage = "public posting page"
        try:
            if not posting_page_exists(request, url):
                log.info("Excluded %s (%s returned HTTP 404)", url, stage)
                continue

            stage = "job board API"
            details = fetch_posting_details(request, url)
            if details is None:
                log.info("Excluded %s (%s not found details)", url, stage)
                continue
            description, location, company_name, source = details
        except (PlaywrightError, ValueError):
            log.exception("Could not verify %s (%s)", url, stage)
            failures += 1
            continue

        excluded_by_location = False
        for exclusion in excluded_locations:
            if exclusion in location:
                log.info("Excluded %s (location matches %r)", url, location)
                excluded_by_location = True
                break
        if not excluded_by_location and not matches_exclusion(description, patterns):
            verified.append((title, url, location, company_name, source))

    if failures:
        raise RuntimeError(f"Could not verify {failures} posting(s)")
    return verified


def scrape(max_pages, delay_seconds=2, *, specific_countries_only=False):
    countries = ()
    if specific_countries_only:
        try:
            countries = tuple(dict.fromkeys(load_phrases(TARGET_LOCATIONS_FILE)))
        except (OSError, UnicodeError) as error:
            raise RuntimeError(f"Could not read {TARGET_LOCATIONS_FILE}: {error}") from error
        if not countries:
            raise RuntimeError(f"No target countries in {TARGET_LOCATIONS_FILE}")

    phrases = load_phrases(EXCLUSIONS_FILE)
    patterns = exclusion_patterns(phrases)
    excluded_locations = load_location_exclusions(LOCATION_EXCLUSIONS_FILE)
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.connect_over_cdp(
                "chrome", no_defaults=True, timeout=30_000
            )
        except PlaywrightError as error:
            raise RuntimeError(
                "Could not attach to Chrome. Open chrome://inspect/#remote-debugging, "
                "enable remote debugging, and approve the connection when prompted. "
                f"Playwright reported: {error}"
            ) from error

        if not browser.contexts:
            raise RuntimeError("Chrome did not expose a browser context.")
        page = browser.contexts[0].new_page()
        try:
            rows = fetch_jobs(
                page, max_pages, phrases, delay_seconds=delay_seconds, countries=countries
            )
        finally:
            if not page.is_closed():
                page.close()
        request = playwright.request.new_context()
        try:
            return verify_rows(request, rows, patterns, excluded_locations)
        finally:
            request.dispose()


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    parser = argparse.ArgumentParser(description="Save Java job search results to PostgreSQL.")
    parser.add_argument("--max-pages", type=int, default=20, help="pages per query")
    parser.add_argument(
        "--specific-countries-only", action="store_true", default=False,
        help="run one search per job board and country in data/target-locations.txt",
    )
    parser.add_argument(
        "--delay-seconds", type=float, default=1,
        help="seconds to wait before reading each search results page",
    )
    args = parser.parse_args()
    if args.max_pages < 1:
        parser.error("--max-pages must be at least 1")
    if not math.isfinite(args.delay_seconds) or args.delay_seconds < 0:
        parser.error("--delay-seconds must be a finite, non-negative number")

    try:
        rows = scrape(
            args.max_pages, delay_seconds=args.delay_seconds,
            specific_countries_only=args.specific_countries_only,
        )
        save_jobs(rows)
    except (RuntimeError, PlaywrightError, DatabaseError, OSError, UnicodeError) as error:
        log.error("%s", error)
        return 1
    log.info("Saved %d job(s) to PostgreSQL", len(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
