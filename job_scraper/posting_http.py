"""Check public posting pages and fetch job-board descriptions."""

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


def fetch_description(request, url):
    posting = urlsplit(url)
    board, *_, job_id = posting.path.strip("/").split("/")
    if posting.hostname == "jobs.lever.co":
        endpoint = f"https://api.lever.co/v0/postings/{board}/{job_id}"
    else:
        endpoint = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}"

    with _open_response(request, endpoint) as response:
        if response.status == 404:
            return None
        if not response.ok:
            raise ValueError(f"job board API returned HTTP {response.status}")
        return posting_description(response.json(), posting.hostname, job_id)
