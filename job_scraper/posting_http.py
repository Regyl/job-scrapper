"""Check public posting pages and fetch job-board details."""

import time
from contextlib import contextmanager
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError

from .exclusions import posting_description


TRANSIENT_STATUSES = {408, 429, 500, 502, 503, 504}


def _get_response(request, url):
    for attempt in range(2):
        if attempt:
            time.sleep(1)
        try:
            response = request.get(url, timeout=10_000)
        except PlaywrightError:
            if attempt:
                raise
            continue
        if response.status in TRANSIENT_STATUSES and not attempt:
            response.dispose()
            continue
        return response


@contextmanager
def _open_response(request, url):
    response = _get_response(request, url)
    try:
        yield response
    finally:
        response.dispose()


def posting_page_exists(request, url):
    with _open_response(request, url) as response:
        if response.status == 404:
            return False
        if not response.ok:
            raise ValueError(f"public posting page returned HTTP {response.status}")
        return True


def _posting_location(payload, host):
    if host == "jobs.lever.co":
        categories = payload.get("categories")
        if not isinstance(categories, dict):
            return None
        locations = [categories.get("location")]
        additional = categories.get("allLocations")
        if isinstance(additional, list):
            locations.extend(additional)
    else:
        location = payload.get("location")
        if not isinstance(location, dict):
            return None
        locations = [location.get("name")]

    names = dict.fromkeys(
        name.strip() for name in locations if isinstance(name, str) and name.strip()
    )
    return " / ".join(names) or None


def fetch_posting_details(request, url):
    posting = urlsplit(url)
    board, *_, job_id = posting.path.strip("/").split("/")
    if posting.hostname == "jobs.lever.co":
        source = "lever.co"
        endpoint = f"https://api.lever.co/v0/postings/{board}/{job_id}"
    else:
        source = "greenhouse"
        endpoint = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}"

    with _open_response(request, endpoint) as response:
        if response.status == 404:
            return None
        if not response.ok:
            raise ValueError(f"job board API returned HTTP {response.status}")
        payload = response.json()
        description = posting_description(payload, posting.hostname, job_id)
        location = _posting_location(payload, posting.hostname)
        return description, location, board, source
