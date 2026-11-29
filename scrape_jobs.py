import argparse
import csv
import re
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile
import time
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from playwright.sync_api import Error as PlaywrightError, sync_playwright


EXCLUSIONS_FILE = Path(__file__).with_name("exclusions.txt")
SEARCHES = (
    ("lever", 'site:jobs.lever.co ("java" AND "visa sponsorship")'),
    ("greenhouse", 'site:job-boards.greenhouse.io ("java" AND "visa sponsorship")'),
)
POSTINGS = {
    "lever": (
        "jobs.lever.co",
        re.compile(r"/[^/]+/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I),
    ),
    "greenhouse": ("job-boards.greenhouse.io", re.compile(r"/[^/]+/jobs/[0-9]+")),
}
NO_RESULTS = re.compile(
    r"did not match any documents|no results found|couldn't find any results", re.I
)


def search_url(query):
    return "https://www.google.com/search?" + urlencode({"q": query, "hl": "en"})


def posting_url(href, source):
    url = urlsplit(href)
    if url.path == "/url" and url.netloc in ("", "www.google.com"):
        params = parse_qs(url.query)
        target = params.get("q") or params.get("url")
        if not target:
            return None
        url = urlsplit(target[0])

    host, path_pattern = POSTINGS[source]
    path = url.path.rstrip("/")
    if url.scheme != "https" or url.netloc.lower() != host:
        return None
    if not path_pattern.fullmatch(path):
        return None
    return urlunsplit(("https", host, path, "", ""))


def extract_rows(results, source, seen):
    for result in results:
        title = result["title"].strip()
        try:
            url = posting_url(result["href"], source)
        except ValueError:
            continue
        if title and url and url not in seen:
            seen.add(url)
            yield title, url


def search_page(page):
    url = urlsplit(page.url)
    if url.hostname == "consent.google.com":
        raise RuntimeError("Complete Google's consent prompt in Chrome, then rerun.")
    if (
        url.path.startswith("/sorry")
        or page.locator('form#captcha-form, iframe[src*="recaptcha"]').count()
    ):
        raise RuntimeError("Google presented a CAPTCHA. Try again later in Chrome.")
    if url.hostname != "www.google.com" or url.path != "/search":
        raise RuntimeError("Google redirected the search. Check Google Search in Chrome.")

    results = page.locator("#search h3").evaluate_all(
        """headings => headings.flatMap(heading => {
            const link = heading.closest('a[href]');
            if (!link || heading.closest('#tads, #tadsb, [data-text-ad]')) return [];
            return [{title: heading.innerText, href: link.href}];
        })"""
    )
    if not results and not page.get_by_text(NO_RESULTS).count():
        raise RuntimeError("Unrecognized Google results page. Check Google Search in Chrome.")
    return results


def scrape(max_pages):
    lines = EXCLUSIONS_FILE.read_text(encoding="utf-8-sig").splitlines()
    exclusions = [f'-"{phrase}"' for line in lines if (phrase := line.strip())]
    rows = []
    seen = set()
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
            for source, query in SEARCHES:
                url = search_url(" ".join([query, *exclusions]))
                page.goto(url, wait_until="domcontentloaded")
                time.sleep(10) 
                for page_number in range(max_pages):
                    rows.extend(extract_rows(search_page(page), source, seen))
                    if page_number + 1 == max_pages:
                        break
                    next_link = page.locator("a#pnnext").or_(
                        page.get_by_role("link", name="Next", exact=True)
                    ).first
                    if not next_link.count():
                        break
                    next_link.click()
                    page.wait_for_load_state("domcontentloaded")
        finally:
            if not page.is_closed():
                page.close()
    return rows


def write_csv(output, rows):
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="", dir=output.parent, delete=False
    ) as temporary:
        temporary_path = Path(temporary.name)
        try:
            writer = csv.writer(temporary)
            writer.writerow(("title", "url"))
            writer.writerows(rows)
            temporary.close()
            temporary_path.replace(output)
        finally:
            temporary_path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description="Save Java job search results to CSV.")
    parser.add_argument("--max-pages", type=int, default=3, help="pages per query (default: 3)")
    parser.add_argument("--output", type=Path, default=Path("jobs.csv"), help="CSV destination")
    args = parser.parse_args()
    if args.max_pages < 1:
        parser.error("--max-pages must be at least 1")

    try:
        rows = scrape(args.max_pages)
        write_csv(args.output, rows)
    except (RuntimeError, PlaywrightError, OSError, UnicodeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    print(f"Saved {len(rows)} job(s) to {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
