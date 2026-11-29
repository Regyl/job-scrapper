import argparse
import logging
import sys
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError, sync_playwright
from psycopg import Error as DatabaseError

from job_scraper.discovery import fetch_jobs
from job_scraper.exclusions import exclusion_patterns, load_phrases, matches_exclusion
from job_scraper.posting_http import fetch_description, posting_page_exists
from repository.jobs import save_jobs


log = logging.getLogger(__name__)

EXCLUSIONS_FILE = Path(__file__).with_name("exclusions.txt")


def verify_rows(request, rows, patterns):
    verified = []
    failures = 0
    for title, url in rows:
        stage = "public posting page"
        try:
            if not posting_page_exists(request, url):
                log.info("Excluded %s (%s returned HTTP 404)", url, stage)
                continue

            stage = "job board API"
            description = fetch_description(request, url)
            if description is None:
                log.info("Excluded %s (%s returned HTTP 404)", url, stage)
                continue
        except (PlaywrightError, ValueError):
            log.exception("Could not verify %s (%s)", url, stage)
            failures += 1
            continue

        if not matches_exclusion(description, patterns):
            verified.append((title, url))

    if failures:
        raise RuntimeError(f"Could not verify {failures} posting(s)")
    return verified


def scrape(max_pages):
    phrases = load_phrases(EXCLUSIONS_FILE)
    patterns = exclusion_patterns(phrases)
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
            rows = fetch_jobs(page, max_pages, phrases)
        finally:
            if not page.is_closed():
                page.close()
        request = playwright.request.new_context()
        try:
            return verify_rows(request, rows, patterns)
        finally:
            request.dispose()


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    parser = argparse.ArgumentParser(description="Save Java job search results to PostgreSQL.")
    parser.add_argument("--max-pages", type=int, default=5, help="pages per query (default: 3)")
    args = parser.parse_args()
    if args.max_pages < 1:
        parser.error("--max-pages must be at least 1")

    try:
        rows = scrape(args.max_pages)
        save_jobs(rows)
    except (RuntimeError, PlaywrightError, DatabaseError, OSError, UnicodeError) as error:
        log.error("%s", error)
        return 1
    log.info("Saved %d job(s) to PostgreSQL", len(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
