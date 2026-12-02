import logging
import sys
from unittest.mock import MagicMock, Mock, call

import pytest
from playwright.sync_api import Error as PlaywrightError

import scrape_jobs
from job_scraper import posting_http
from job_scraper.exclusions import exclusion_patterns, load_location_exclusions


BOARD = "https://job-boards.greenhouse.io/ninjaone/jobs"
API = "https://boards-api.greenhouse.io/v1/boards/ninjaone/jobs"
NINJAONE_JOB_ID = "4479946009"


@pytest.fixture(autouse=True)
def isolate_scraper_settings(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    monkeypatch.setattr(scrape_jobs, "ENV_FILE", env_file)
    monkeypatch.setattr(sys, "argv", ["scrape_jobs.py"])
    for name in ("MAX_PAGES", "DELAY_SECONDS", "SPECIFIC_COUNTRIES_ONLY", "POSTING_ATTEMPTS"):
        monkeypatch.delenv(name, raising=False)
    return env_file


@pytest.mark.parametrize("with_dotenv", [False, True])
def test_scraper_settings(monkeypatch, isolate_scraper_settings, with_dotenv):
    expected = call(20, delay_seconds=1, specific_countries_only=False, attempts=2)
    if with_dotenv:
        isolate_scraper_settings.write_text(
            "MAX_PAGES=3\nDELAY_SECONDS=' 0 '\nSPECIFIC_COUNTRIES_ONLY=' TrUe '\n"
            "POSTING_ATTEMPTS=4\n",
            encoding="utf-8",
        )
        monkeypatch.setenv("MAX_PAGES", " 5 ")
        expected = call(5, delay_seconds=0, specific_countries_only=True, attempts=4)
    scrape = Mock(return_value=[])
    monkeypatch.setattr(scrape_jobs, "scrape", scrape)
    monkeypatch.setattr(scrape_jobs, "save_jobs", Mock())

    assert scrape_jobs.main() == 0
    assert scrape.call_args == expected


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("MAX_PAGES", "abc"),
        ("MAX_PAGES", "0"),
        ("DELAY_SECONDS", "NaN"),
        ("DELAY_SECONDS", "inf"),
        ("DELAY_SECONDS", "-1"),
        ("SPECIFIC_COUNTRIES_ONLY", "yes"),
        ("POSTING_ATTEMPTS", "1.5"),
        ("POSTING_ATTEMPTS", "0"),
    ],
)
def test_invalid_settings_exit_before_scraping(monkeypatch, capsys, name, value):
    monkeypatch.setenv(name, value)
    scrape = Mock()
    save = Mock()
    monkeypatch.setattr(scrape_jobs, "scrape", scrape)
    monkeypatch.setattr(scrape_jobs, "save_jobs", save)

    with pytest.raises(SystemExit) as error:
        scrape_jobs.main()

    assert error.value.code == 2
    assert name in capsys.readouterr().err
    scrape.assert_not_called()
    save.assert_not_called()


@pytest.mark.parametrize("args", [
    ["--max-pages", "1"],
    ["--delay-seconds", "2"],
    ["--specific-countries-only"],
])
def test_cli_rejects_old_setting_flags(monkeypatch, capsys, args):
    monkeypatch.setattr(sys, "argv", ["scrape_jobs.py", *args])

    with pytest.raises(SystemExit) as error:
        scrape_jobs.main()

    assert error.value.code == 2
    assert args[0] in capsys.readouterr().err


@pytest.mark.parametrize("enabled", [False, True])
def test_cli_passes_target_countries_to_discovery(monkeypatch, tmp_path, enabled):
    target_file = tmp_path / "target-locations.txt"
    monkeypatch.setattr(scrape_jobs, "TARGET_LOCATIONS_FILE", target_file)
    monkeypatch.setenv("MAX_PAGES", "1")
    monkeypatch.setenv("DELAY_SECONDS", "2.5")
    monkeypatch.setenv("POSTING_ATTEMPTS", "3")
    expected = ()
    if enabled:
        target_file.write_text(" Spain  \n\nUnited Kingdom\nSpain\n", encoding="utf-8")
        monkeypatch.setenv("SPECIFIC_COUNTRIES_ONLY", "true")
        expected = ("Spain", "United Kingdom")
    playwright = MagicMock()
    session = playwright.return_value.__enter__.return_value
    session.chromium.connect_over_cdp.return_value.contexts = [Mock()]
    monkeypatch.setattr(scrape_jobs, "sync_playwright", playwright)
    fetch_jobs = Mock(return_value=[])
    verify_rows = Mock(wraps=scrape_jobs.verify_rows)
    save_jobs = Mock()
    monkeypatch.setattr(scrape_jobs, "fetch_jobs", fetch_jobs)
    monkeypatch.setattr(scrape_jobs, "verify_rows", verify_rows)
    monkeypatch.setattr(scrape_jobs, "save_jobs", save_jobs)

    assert scrape_jobs.main() == 0
    assert fetch_jobs.call_args.args[1] == 1
    assert fetch_jobs.call_args.kwargs["countries"] == expected
    assert fetch_jobs.call_args.kwargs["delay_seconds"] == 2.5
    assert verify_rows.call_args.kwargs["delay_seconds"] == 2.5
    assert verify_rows.call_args.kwargs["attempts"] == 3
    save_jobs.assert_called_once_with([])


@pytest.mark.parametrize("contents", [None, "  \n", b"\xff"])
def test_cli_reports_invalid_target_file_before_chrome(monkeypatch, tmp_path, caplog, contents):
    target_file = tmp_path / "target-locations.txt"
    if isinstance(contents, bytes):
        target_file.write_bytes(contents)
    elif contents is not None:
        target_file.write_text(contents, encoding="utf-8")
    monkeypatch.setattr(scrape_jobs, "TARGET_LOCATIONS_FILE", target_file)
    monkeypatch.setenv("SPECIFIC_COUNTRIES_ONLY", "true")
    playwright = Mock()
    monkeypatch.setattr(scrape_jobs, "sync_playwright", playwright)

    assert scrape_jobs.main() == 1
    assert caplog.records[-1].levelno == logging.ERROR
    assert str(target_file) in caplog.records[-1].getMessage()
    playwright.assert_not_called()


def response(status, payload=None):
    return Mock(status=status, ok=200 <= status < 300, **{"json.return_value": payload})


@pytest.mark.parametrize("statuses", [(403, 403, 200), (403, 403, 403), (403,)])
def test_public_posting_retry_attempts(monkeypatch, statuses):
    replies = [response(status) for status in statuses]
    request = Mock(**{"get.side_effect": replies})
    sleep = Mock()
    monkeypatch.setattr(posting_http.time, "sleep", sleep)

    def verify():
        return posting_http.posting_page_exists(
            request, f"{BOARD}/1", delay_seconds=2.5, attempts=len(statuses)
        )

    if statuses[-1] == 200:
        assert verify()
    else:
        with pytest.raises(ValueError, match="HTTP 403"):
            verify()

    assert request.get.call_args_list == [call(f"{BOARD}/1", timeout=10_000)] * len(statuses)
    assert sleep.call_args_list == [call(2.5)] * (len(statuses) - 1)
    for reply in replies:
        reply.dispose.assert_called_once_with()


@pytest.mark.parametrize("final_error", [False, True])
def test_job_board_api_retries_transient_status_and_request_error(monkeypatch, final_error):
    transient = response(503)
    success = response(200, {"id": 1, "content": "Java developer"})
    error = PlaywrightError("request failed")
    request = Mock(**{"get.side_effect": [error, transient, error if final_error else success]})
    sleep = Mock()
    monkeypatch.setattr(posting_http.time, "sleep", sleep)

    def fetch():
        return posting_http.fetch_posting_details(
            request, f"{BOARD}/1", delay_seconds=0.25, attempts=3
        )

    if final_error:
        with pytest.raises(PlaywrightError, match="request failed") as raised:
            fetch()
        assert raised.value is error
    else:
        assert fetch() == ("java developer", None, "ninjaone", "greenhouse")
        success.dispose.assert_called_once_with()

    assert request.get.call_args_list == [call(f"{API}/1", timeout=10_000)] * 3
    assert sleep.call_args_list == [call(0.25), call(0.25)]
    transient.dispose.assert_called_once_with()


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
    first_denial = response(403)
    api_reply = response(api_status, payload)
    if isinstance(payload, Exception):
        api_reply.json.side_effect = payload
    replies = {
        failed_url: public_reply,
        f"{API}/1": api_reply,
        later_url: response(200),
        f"{API}/2": response(200, {"id": 2, "content": "Java developer"}),
    }
    request = Mock()

    def get(url, timeout):
        if url == failed_url and public_status == 403 and request.get.call_count == 1:
            return first_denial
        return replies[url]

    request.get.side_effect = get
    sleep = Mock()
    monkeypatch.setattr(posting_http.time, "sleep", sleep)
    rows = [("Failed", failed_url), ("Later", later_url)]
    save = Mock()
    def scrape(max_pages, delay_seconds, specific_countries_only, attempts):
        return scrape_jobs.verify_rows(
            request, rows, [], set(), delay_seconds=delay_seconds, attempts=attempts
        )

    monkeypatch.setattr(scrape_jobs, "scrape", scrape)
    monkeypatch.setattr(scrape_jobs, "save_jobs", save)

    assert scrape_jobs.main() == 1

    save.assert_not_called()
    request.get.assert_called_with(f"{API}/2", timeout=10_000)
    public_reply.dispose.assert_called_once_with()
    if public_status == 403:
        first_denial.dispose.assert_called_once_with()
        sleep.assert_called_once_with(1)
    else:
        sleep.assert_not_called()
    if public_status == 200:
        api_reply.dispose.assert_called_once_with()
    else:
        api_reply.dispose.assert_not_called()
    assert caplog.records[0].levelno == logging.ERROR
    assert caplog.records[0].getMessage() == f"Could not verify {failed_url} ({stage})"
    assert detail in str(caplog.records[0].exc_info[1])
