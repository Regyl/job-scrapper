import logging
import sys
from unittest.mock import MagicMock, Mock

import pytest
from playwright.sync_api import Error as PlaywrightError

import scrape_jobs
from job_scraper.exclusions import exclusion_patterns, load_location_exclusions


BOARD = "https://job-boards.greenhouse.io/ninjaone/jobs"
API = "https://boards-api.greenhouse.io/v1/boards/ninjaone/jobs"
NINJAONE_JOB_ID = "4479946009"


@pytest.mark.parametrize("enabled", [False, True])
def test_cli_passes_target_countries_to_discovery(monkeypatch, tmp_path, enabled):
    target_file = tmp_path / "target-locations.txt"
    monkeypatch.setattr(scrape_jobs, "TARGET_LOCATIONS_FILE", target_file)
    argv = ["scrape_jobs.py", "--max-pages", "1"]
    expected = ()
    if enabled:
        target_file.write_text(" Spain  \n\nUnited Kingdom\nSpain\n", encoding="utf-8")
        argv.append("--specific-countries-only")
        expected = ("Spain", "United Kingdom")
    monkeypatch.setattr(sys, "argv", argv)
    playwright = MagicMock()
    session = playwright.return_value.__enter__.return_value
    session.chromium.connect_over_cdp.return_value.contexts = [Mock()]
    monkeypatch.setattr(scrape_jobs, "sync_playwright", playwright)
    fetch_jobs = Mock(return_value=[])
    save_jobs = Mock()
    monkeypatch.setattr(scrape_jobs, "fetch_jobs", fetch_jobs)
    monkeypatch.setattr(scrape_jobs, "save_jobs", save_jobs)

    assert scrape_jobs.main() == 0
    assert fetch_jobs.call_args.kwargs["countries"] == expected
    save_jobs.assert_called_once_with([])


@pytest.mark.parametrize("contents", [None, "  \n", b"\xff"])
def test_cli_reports_invalid_target_file_before_chrome(monkeypatch, tmp_path, caplog, contents):
    target_file = tmp_path / "target-locations.txt"
    if isinstance(contents, bytes):
        target_file.write_bytes(contents)
    elif contents is not None:
        target_file.write_text(contents, encoding="utf-8")
    monkeypatch.setattr(scrape_jobs, "TARGET_LOCATIONS_FILE", target_file)
    monkeypatch.setattr(sys, "argv", ["scrape_jobs.py", "--specific-countries-only"])
    playwright = Mock()
    monkeypatch.setattr(scrape_jobs, "sync_playwright", playwright)

    assert scrape_jobs.main() == 1
    assert caplog.records[-1].levelno == logging.ERROR
    assert str(target_file) in caplog.records[-1].getMessage()
    playwright.assert_not_called()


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
        f"{API}/4": response(
            200, {"id": 4, "content": "<p>Java developer</p>", "location": {"name": " Berlin "}}
        ),
    }
    request = Mock(**{"get.side_effect": lambda url, timeout: replies[url]})
    caplog.set_level(logging.INFO, logger=scrape_jobs.__name__)

    assert scrape_jobs.verify_rows(
        request, rows, exclusion_patterns(["no sponsorship"]), set()
    ) == [
        (*rows[-1], "Berlin", "ninjaone", "greenhouse")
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
    ("categories", "location"),
    [
        ({"location": "Berlin", "allLocations": ["Berlin", "Paris"]}, "Berlin / Paris"),
        ({"location": "Remote"}, "Remote"),
        (None, None),
    ],
)
def test_verifies_lever_location(categories, location):
    job_id = "a1234567-1234-1234-1234-123456789abc"
    url = f"https://jobs.lever.co/example/{job_id}"
    payload = {
        "id": job_id,
        "descriptionPlain": "Java developer",
        "lists": [],
        "categories": categories,
    }
    request = Mock(**{"get.side_effect": [response(200), response(200, payload)]})

    assert scrape_jobs.verify_rows(request, [("Java developer", url)], [], set()) == [
        ("Java developer", url, location, "example", "lever.co")
    ]


def test_load_location_exclusions_preserves_line_text(tmp_path):
    path = tmp_path / "location-exclusions.txt"
    path.write_bytes(b"\xef\xbb\xbfUnited States\r\n\r\n \r\n USA \r\nRemote / Boston")

    assert load_location_exclusions(path) == {"United States", " USA ", "Remote / Boston"}


@pytest.mark.parametrize(
    ("location", "excluded_line", "skipped"),
    [
        ("United States", "United States", True),
        ("Remote / Boston", "Remote / Boston", True),
        ("Remote / Boston", "Boston", False),
        ("New York, NY, United States", "United States", False),
        ("United States", "united states", False),
        ("United States", "United States ", False),
        ("New York, NY", "New York NY", False),
        (None, "United States", False),
    ],
)
def test_filters_only_exact_location_lines(location, excluded_line, skipped, tmp_path, caplog):
    path = tmp_path / "location-exclusions.txt"
    path.write_text(excluded_line, encoding="utf-8")
    url = f"{BOARD}/1"
    payload = {"id": 1, "content": "Java developer", "location": {"name": location}}
    request = Mock(**{"get.side_effect": [response(200), response(200, payload)]})
    caplog.set_level(logging.INFO, logger=scrape_jobs.__name__)

    rows = scrape_jobs.verify_rows(
        request, [("Java developer", url)], [], load_location_exclusions(path)
    )

    assert rows == ([] if skipped else [("Java developer", url, location, "ninjaone", "greenhouse")])
    if skipped:
        assert caplog.messages == [f"Excluded {url} (location matches {location!r})"]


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
    monkeypatch.setattr(
        scrape_jobs, "scrape",
            lambda max_pages, delay_seconds, specific_countries_only=False:
                scrape_jobs.verify_rows(request, rows, [], set()),
    )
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
