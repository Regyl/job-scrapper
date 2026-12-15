import argparse
import logging
import math
import os
import re
import sys
from collections.abc import Callable, Collection, Iterable, Mapping
from pathlib import Path
from typing import TypeVar

from dotenv import dotenv_values
from playwright.sync_api import APIRequestContext
from playwright.sync_api import Error as PlaywrightError, sync_playwright
from psycopg import Error as DatabaseError

from job_scraper.discovery import CandidateRow, fetch_jobs
from job_scraper.exclusions import (
    exclusion_patterns,
    load_location_exclusions,
    load_phrases,
    matches_exclusion,
)
from job_scraper.posting_http import AshbyBoard, fetch_posting_details, posting_page_exists
from repository.jobs import JobRow, save_jobs


log = logging.getLogger(__name__)

EXCLUSIONS_FILE = Path(__file__).parent / "data" / "exclusions.txt"
ENV_FILE = Path(__file__).resolve().with_name(".env")
LOCATION_EXCLUSIONS_FILE = EXCLUSIONS_FILE.with_name("location-exclusions.txt")
TARGET_FILTERS_FILE = EXCLUSIONS_FILE.with_name("target-filters.txt")
TARGET_LOCATIONS_FILE = EXCLUSIONS_FILE.with_name("target-locations.txt")

Number = TypeVar("Number", int, float)


def verify_rows(
    request: APIRequestContext,
    rows: Iterable[CandidateRow],
    patterns: Collection[re.Pattern[str]],
    excluded_locations: Collection[str],
    *,
    delay_seconds: float = 1,
    attempts: int = 2,
) -> list[JobRow]:
    verified = []
    failures = 0
    ashby_boards: dict[str, AshbyBoard] = {}
    for title, url in rows:
        stage = "public posting page"
        try:
            if not posting_page_exists(request, url, delay_seconds=delay_seconds, attempts=attempts):
                log.info("Excluded %s (%s returned HTTP 404)", url, stage)
                continue

            stage = "job board API"
            details = fetch_posting_details(
                request, url, delay_seconds=delay_seconds, attempts=attempts, ashby_boards=ashby_boards
            )
            if details is None:
                log.info("Excluded %s (%s not found details)", url, stage)
                continue
            description, location, company_name, source = details
        except (PlaywrightError, ValueError):
            log.exception("Could not verify %s (%s)", url, stage)
            failures += 1
            continue

        if location is not None and any(exclusion in location for exclusion in excluded_locations):
            log.info("Excluded %s (location matches %r)", url, location)
            continue
        if not matches_exclusion(description, patterns):
            verified.append((title, url, location, company_name, source))

    if failures:
        raise RuntimeError(f"Could not verify {failures} posting(s)")
    return verified


def scrape(
    max_pages: int,
    delay_seconds: float = 2,
    *,
    specific_countries_only: bool = False,
    attempts: int = 2,
) -> list[JobRow]:
    try:
        target_filters = load_phrases(TARGET_FILTERS_FILE)
    except (OSError, UnicodeError) as error:
        raise RuntimeError(f"Could not read {TARGET_FILTERS_FILE}: {error}") from error
    if not target_filters:
        raise RuntimeError(f"No target filters in {TARGET_FILTERS_FILE}")

    countries: tuple[str, ...] = ()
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
                page, max_pages, phrases, delay_seconds=delay_seconds,
                target_filters=target_filters, countries=countries,
            )
        finally:
            if not page.is_closed():
                page.close()
        request = playwright.request.new_context()
        try:
            return verify_rows(
                request, rows, patterns, excluded_locations,
                delay_seconds=delay_seconds, attempts=attempts,
            )
        finally:
            request.dispose()


def _read_number(
    settings: Mapping[str, str | None],
    name: str,
    default: str,
    convert: Callable[[str], Number],
    is_valid: Callable[[Number], bool],
    requirement: str,
) -> Number:
    try:
        value = convert((settings.get(name, default) or "").strip())
    except ValueError:
        raise ValueError(f"{name} must be {requirement}") from None
    if not is_valid(value):
        raise ValueError(f"{name} must be {requirement}")
    return value


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    try:
        settings = dotenv_values(ENV_FILE)
        settings.update(os.environ)
        max_pages = _read_number(
            settings, "MAX_PAGES", "20", int, lambda value: value >= 1, "an integer of at least 1"
        )
        delay_seconds = _read_number(
            settings, "DELAY_SECONDS", "1", float, lambda value: math.isfinite(value) and value >= 0,
            "a finite, non-negative number",
        )
        attempts = _read_number(
            settings, "POSTING_ATTEMPTS", "2", int, lambda value: value >= 1, "an integer of at least 1"
        )
        countries_setting = (settings.get("SPECIFIC_COUNTRIES_ONLY", "false") or "").strip().lower()
        if countries_setting not in {"true", "false"}:
            raise ValueError("SPECIFIC_COUNTRIES_ONLY must be true or false")
    except (ValueError, OSError) as e:
        log.error(e)

    try:
        rows = scrape(
            max_pages, delay_seconds=delay_seconds,
            specific_countries_only=countries_setting == "true", attempts=attempts,
        )
        save_jobs(rows)
    except (RuntimeError, PlaywrightError, DatabaseError, OSError, UnicodeError) as error:
        log.error("%s", error)
        return 1
    log.info("Saved %d job(s) to PostgreSQL", len(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
