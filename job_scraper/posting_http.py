"""Check public posting pages and fetch job-board details."""

import time
from collections.abc import Iterator, Mapping, MutableMapping, Set
from contextlib import contextmanager
from urllib.parse import urlsplit

from playwright.sync_api import APIRequestContext, APIResponse
from playwright.sync_api import Error as PlaywrightError

from .discovery import posting_url
from .exclusions import ashby_posting_description, html_text, normalize_text, posting_description


TRANSIENT_STATUSES = {408, 429, 500, 502, 503, 504}
PUBLIC_PAGE_RETRY_STATUSES = TRANSIENT_STATUSES | {403}

AshbyBoard = dict[str, dict[str, object]]
PostingDetails = tuple[str, str | None, str, str]


def _get_response(
    request: APIRequestContext,
    url: str,
    retry_statuses: Set[int],
    delay_seconds: float,
    attempts: int,
) -> APIResponse:
    if attempts < 1:
        raise ValueError("attempts must be at least 1")
    for attempt in range(attempts):
        can_retry = attempt + 1 < attempts
        if attempt:
            time.sleep(delay_seconds)
        try:
            response = request.get(url, timeout=10_000)
        except PlaywrightError:
            if not can_retry:
                raise
            continue
        if response.status in retry_statuses and can_retry:
            response.dispose()
            continue
        return response


@contextmanager
def _open_response(
    request: APIRequestContext,
    url: str,
    *,
    delay_seconds: float,
    attempts: int,
    retry_statuses: Set[int] = TRANSIENT_STATUSES,
) -> Iterator[APIResponse]:
    response = _get_response(request, url, retry_statuses, delay_seconds, attempts)
    try:
        yield response
    finally:
        response.dispose()


def posting_page_exists(
    request: APIRequestContext, url: str, *, delay_seconds: float = 1, attempts: int = 2
) -> bool:
    with _open_response(
        request, url, delay_seconds=delay_seconds, attempts=attempts,
        retry_statuses=PUBLIC_PAGE_RETRY_STATUSES,
    ) as response:
        if response.status == 404:
            return False
        if not response.ok:
            raise ValueError(f"public posting page returned HTTP {response.status}")
        return True


def _posting_location(payload: Mapping[str, object], host: str | None) -> str | None:
    if host == "jobs.lever.co":
        categories = payload.get("categories")
        if not isinstance(categories, dict):
            return None
        locations = [categories.get("location")]
        additional = categories.get("allLocations")
        if isinstance(additional, list):
            locations.extend(additional)
    elif host == "jobs.ashbyhq.com":
        locations = [payload.get("location")]
        additional = payload.get("secondaryLocations")
        if isinstance(additional, list):
            locations.extend(item.get("location") for item in additional if isinstance(item, dict))
    else:
        location = payload.get("location")
        if not isinstance(location, dict):
            return None
        locations = [location.get("name")]

    names = dict.fromkeys(
        name.strip() for name in locations if isinstance(name, str) and name.strip()
    )
    return " / ".join(names) or None


def _fetch_ashby_board(
    request: APIRequestContext, board: str, *, delay_seconds: float, attempts: int
) -> AshbyBoard | None:
    endpoint = f"https://api.ashbyhq.com/posting-api/job-board/{board}"
    with _open_response(request, endpoint, delay_seconds=delay_seconds, attempts=attempts) as response:
        if response.status == 404:
            return None
        if not response.ok:
            raise ValueError(f"job board API returned HTTP {response.status}")
        payload = response.json()

    if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
        raise ValueError("missing or invalid Ashby jobs list")

    postings = {}
    for job in payload["jobs"]:
        url = job.get("jobUrl") if isinstance(job, dict) else None
        canonical_url = posting_url(url, "ashby") if isinstance(url, str) else None
        if canonical_url is None:
            raise ValueError("missing or invalid Ashby jobUrl")
        postings[canonical_url.casefold()] = job
    return postings


def _fetch_smartrecruiters_posting(
    request: APIRequestContext, board: str, job_id: str, *, delay_seconds: float, attempts: int
) -> PostingDetails | None:
    endpoint = f"https://api.smartrecruiters.com/v1/companies/{board}/postings/{job_id}"
    with _open_response(request, endpoint, delay_seconds=delay_seconds, attempts=attempts) as response:
        if response.status in (404, 410):
            return None
        if not response.ok:
            raise ValueError(f"job board API returned HTTP {response.status}")
        payload = response.json()

    if not isinstance(payload, dict) or str(payload.get("id")) != job_id:
        raise ValueError("SmartRecruiters payload does not identify the requested posting")
    company = payload.get("company")
    identifier = company.get("identifier") if isinstance(company, dict) else None
    if isinstance(identifier, str) and identifier.casefold() != board.casefold():
        raise ValueError("SmartRecruiters payload does not identify the requested company")
    if payload.get("active") is False:
        return None

    job_ad = payload.get("jobAd")
    sections = job_ad.get("sections") if isinstance(job_ad, dict) else None
    texts = []
    if isinstance(sections, dict):
        for section in sections.values():
            content = section.get("text") if isinstance(section, dict) else None
            if isinstance(content, str):
                texts.append(html_text(content))
    description = "\n\n".join(text for text in texts if text)
    if not normalize_text(description):
        raise ValueError("missing or empty SmartRecruiters posting description")

    name = company.get("name") if isinstance(company, dict) else None
    company_name = (name.strip() if isinstance(name, str) else "") or board
    location = payload.get("location")
    full_location = location.get("fullLocation") if isinstance(location, dict) else None
    location_name = (full_location.strip() or None) if isinstance(full_location, str) else None
    return description, location_name, company_name, "smartrecruiters"


def fetch_posting_details(
    request: APIRequestContext,
    url: str,
    *,
    delay_seconds: float = 1,
    attempts: int = 2,
    ashby_boards: MutableMapping[str, AshbyBoard] | None = None,
) -> PostingDetails | None:
    posting = urlsplit(url)
    board, *_, job_id = posting.path.strip("/").split("/")
    if posting.hostname == "jobs.smartrecruiters.com":
        if posting_url(url, "smartrecruiters") is None:
            raise ValueError("invalid SmartRecruiters posting URL")
        return _fetch_smartrecruiters_posting(
            request, board, job_id.split("-", 1)[0], delay_seconds=delay_seconds, attempts=attempts
        )

    if posting.hostname == "jobs.ashbyhq.com":
        canonical_url = posting_url(url, "ashby")
        if canonical_url is None:
            raise ValueError("invalid Ashby posting URL")
        if ashby_boards is None:
            ashby_boards = {}
        board_key = board.casefold()
        if board_key not in ashby_boards:
            postings = _fetch_ashby_board(
                request, board, delay_seconds=delay_seconds, attempts=attempts
            )
            if postings is None:
                return None
            ashby_boards[board_key] = postings
        payload = ashby_boards[board_key].get(canonical_url.casefold())
        if payload is None:
            return None
        description = ashby_posting_description(payload)
        location = _posting_location(payload, posting.hostname)
        return description, location, board, "ashby"

    if posting.hostname == "jobs.lever.co":
        source = "lever.co"
        endpoint = f"https://api.lever.co/v0/postings/{board}/{job_id}"
    else:
        source = "greenhouse"
        endpoint = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}"

    with _open_response(request, endpoint, delay_seconds=delay_seconds, attempts=attempts) as response:
        if response.status == 404:
            return None
        if not response.ok:
            raise ValueError(f"job board API returned HTTP {response.status}")
        payload = response.json()
        description = posting_description(payload, posting.hostname, job_id)
        location = _posting_location(payload, posting.hostname)
        return description, location, board, source
