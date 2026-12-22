from datetime import datetime, timezone
from unittest.mock import patch

from review_jobs import create_app


def test_no_sponsorship_on_already_checked_job() -> None:
    client = create_app().test_client()
    url = "https://example.org/job"
    job = dict(url=url, first_seen=datetime.now(timezone.utc), checked=True, sponsor_visa=True)
    with patch("review_jobs.list_jobs", return_value=[job]):
        page = client.get("/?view=all")
        assert b'formaction="/jobs/no-sponsorship?view=all"' in page.data

        # The shared form carries the Reopen value for a checked job.
        with patch("review_jobs.mark_no_sponsorship", return_value=True) as mark:
            response = client.post(
                "/jobs/no-sponsorship?view=all",
                data={"url": url, "checked": "false"},
                headers={"Origin": "http://localhost"},
            )
            mark.assert_called_once_with(url)
            assert response.status_code == 303
            assert response.location == "/?view=all"

        job["sponsor_visa"] = False
        page = client.get(response.location)
        assert b"<small>No visa sponsorship</small>" in page.data
        assert b'formaction="/jobs/no-sponsorship' not in page.data
        assert b"Reopen" in page.data
