from datetime import datetime, timezone
from unittest.mock import Mock

import pytest
from playwright.sync_api import APIRequestContext, APIResponse

import review_jobs
from job_scraper.exclusions import exclusion_patterns
from scrape_jobs import verify_rows


POSTING_ID = "12345678-9abc-4def-abcd-123456789abc"
ASHBY_URL = f"https://jobs.ashbyhq.com/example/{POSTING_ID}"


@pytest.mark.parametrize(
    ("url", "payload", "description"),
    [
        (
            f"https://jobs.lever.co/example/{POSTING_ID}",
            {
                "id": POSTING_ID,
                "description": "<p>Build APIs</p>",
                "lists": [{"text": "Requirements", "content": "<li>Use Python</li>"}],
                "additionalPlain": "Apply Today",
            },
            "Build APIs\n\nRequirements\n\nUse Python\n\nApply Today",
        ),
        (
            "https://job-boards.greenhouse.io/example/jobs/123",
            {"id": 123, "content": "&lt;p&gt;Build APIs&lt;/p&gt;&lt;p&gt;Use Python&lt;/p&gt;"},
            "Build APIs\nUse Python",
        ),
        (
            ASHBY_URL,
            {"jobs": [{"jobUrl": ASHBY_URL, "descriptionPlain": "Build APIs\n\nUse Python"}]},
            "Build APIs\n\nUse Python",
        ),
        (
            ASHBY_URL,
            {"jobs": [{"jobUrl": ASHBY_URL, "descriptionHtml": "<p>Build APIs</p><p>Use Python</p>"}]},
            "Build APIs\nUse Python",
        ),
        (
            "https://jobs.smartrecruiters.com/example/123-engineer",
            {
                "id": "123",
                "jobAd": {
                    "sections": {
                        "jobDescription": {"text": "<p>Build APIs</p>"},
                        "qualifications": {"text": "<p>Use Python</p>"},
                    }
                },
            },
            "Build APIs\n\nUse Python",
        ),
    ],
)
def test_verified_rows_keep_readable_descriptions(
    url: str, payload: dict[str, object], description: str
) -> None:
    request = Mock(spec=APIRequestContext)
    request.get.return_value = Mock(spec=APIResponse, status=200, ok=True)
    request.get.return_value.json.return_value = payload
    candidates = [("Engineer", url)]

    rows = verify_rows(request, candidates, [], [])
    assert len(rows) == 1
    assert rows[0][-1] == description
    assert verify_rows(request, candidates, exclusion_patterns(["use PYTHON"]), []) == []


def test_empty_description_fails_verification() -> None:
    request = Mock(spec=APIRequestContext)
    response = Mock(spec=APIResponse, status=200, ok=True)
    response.json.return_value = {"id": 123, "content": "<p>&nbsp;</p>"}
    request.get.return_value = response
    candidates = [("Engineer", "https://job-boards.greenhouse.io/example/jobs/123")]

    with pytest.raises(RuntimeError, match=r"Could not verify 1 posting\(s\)"):
        verify_rows(request, candidates, [], [])


@pytest.mark.parametrize("view", ["/", "/?view=all"])
def test_review_renders_description_as_escaped_text(
    monkeypatch: pytest.MonkeyPatch, view: str
) -> None:
    list_jobs = Mock(return_value=[{
        "url": ASHBY_URL,
        "title": "Engineer",
        "company_name": "Example",
        "source": "ashby",
        "location": None,
        "description": "Build APIs\n<script>Example</script>",
        "first_seen": datetime(2026, 1, 1, tzinfo=timezone.utc),
        "checked": False,
    }])
    monkeypatch.setattr(review_jobs, "list_jobs", list_jobs)

    response = review_jobs.create_app().test_client().get(view)

    assert response.status_code == 200
    assert b"<details>" in response.data
    assert b"<summary>Job description</summary>" in response.data
    assert b"Build APIs\n&lt;script&gt;Example&lt;/script&gt;" in response.data
    list_jobs.assert_called_once_with(view == "/?view=all")
