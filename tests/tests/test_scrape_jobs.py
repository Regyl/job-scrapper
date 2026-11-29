import logging
from unittest.mock import Mock

import pytest
from playwright.sync_api import Error as PlaywrightError

import scrape_jobs
from job_scraper.exclusions import exclusion_patterns


BOARD = "https://job-boards.greenhouse.io/ninjaone/jobs"
API = "https://boards-api.greenhouse.io/v1/boards/ninjaone/jobs"
NINJAONE_JOB_ID = "4479946009"


def response(status, payload=None):
    return Mock(status=status, ok=200 <= status < 300, **{"json.return_value": payload})


def test_skips_missing_and_excluded_postings(caplog):
    rows = [
        ("Gone from public page", f"{BOARD}/1"),
        ("Gone from API", f"{BOARD}/{NINJAONE_JOB_ID}"),
        ("Excluded description", f"{BOARD}/3"),
        ("Live and eligible", f"{BOARD}/4"),
    ]
    replies = {
        f"{BOARD}/1": response(404),
        f"{BOARD}/{NINJAONE_JOB_ID}": response(200),
        f"{API}/{NINJAONE_JOB_ID}": response(404),
        f"{BOARD}/3": response(200),
        f"{API}/3": response(200, {"id": 3, "content": "<p>NO&nbsp;SPONSORSHIP</p>"}),
        f"{BOARD}/4": response(200),
        f"{API}/4": response(200, {"id": 4, "content": "<p>Java developer</p>"}),
    }
    request = Mock(**{"get.side_effect": lambda url, timeout: replies[url]})
    caplog.set_level(logging.INFO, logger=scrape_jobs.__name__)

    assert scrape_jobs.verify_rows(request, rows, exclusion_patterns(["no sponsorship"])) == [
        rows[-1]
    ]

    assert [(record.levelno, record.getMessage()) for record in caplog.records] == [
        (logging.INFO, f"Excluded {BOARD}/1 (public posting page returned HTTP 404)"),
        (
            logging.INFO,
            f"Excluded {BOARD}/{NINJAONE_JOB_ID} (job board API returned HTTP 404)",
        ),
    ]
    replies[f"{API}/{NINJAONE_JOB_ID}"].json.assert_not_called()
    for reply in replies.values():
        reply.dispose.assert_called_once_with()


@pytest.mark.parametrize(
    ("public_status", "api_status", "payload", "stage", "detail"),
    [
        (403, 200, None, "public posting page", "HTTP 403"),
        (200, 403, None, "job board API", "HTTP 403"),
        (200, 200, {"id": 1}, "job board API", "missing or invalid Greenhouse content"),
        (200, 200, PlaywrightError("Invalid JSON"), "job board API", "Invalid JSON"),
    ],
)
def test_verification_failure_logs_context_and_prevents_saving(
    monkeypatch, caplog, public_status, api_status, payload, stage, detail
):
    failed_url = f"{BOARD}/1"
    later_url = f"{BOARD}/2"
    public_reply = response(public_status)
    api_reply = response(api_status, payload)
    if isinstance(payload, Exception):
        api_reply.json.side_effect = payload
    replies = {
        failed_url: public_reply,
        f"{API}/1": api_reply,
        later_url: response(200),
        f"{API}/2": response(200, {"id": 2, "content": "Java developer"}),
    }
    request = Mock(**{"get.side_effect": lambda url, timeout: replies[url]})
    rows = [("Failed", failed_url), ("Later", later_url)]
    save = Mock()
    monkeypatch.setattr(scrape_jobs, "scrape", lambda _: scrape_jobs.verify_rows(request, rows, []))
    monkeypatch.setattr(scrape_jobs, "save_jobs", save)
    monkeypatch.setattr(scrape_jobs.sys, "argv", ["scrape_jobs.py"])

    assert scrape_jobs.main() == 1

    save.assert_not_called()
    request.get.assert_called_with(f"{API}/2", timeout=10_000)
    public_reply.dispose.assert_called_once_with()
    if public_status == 200:
        api_reply.dispose.assert_called_once_with()
    else:
        api_reply.dispose.assert_not_called()
    assert caplog.records[0].levelno == logging.ERROR
    assert caplog.records[0].getMessage() == f"Could not verify {failed_url} ({stage})"
    assert detail in str(caplog.records[0].exc_info[1])
