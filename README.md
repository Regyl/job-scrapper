# Java job search scraper

Run the two Google searches for Java jobs mentioning visa sponsorship on Lever
and Greenhouse. The CSV contains search-result titles and links. Review the
postings to confirm sponsorship eligibility.

## Setup

Use Python 3.10 or newer and an open Google Chrome session with support for remote
debugging from the settings page.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

In your current Chrome window, open `chrome://inspect/#remote-debugging` and
enable remote debugging. When the script connects, click **Allow** in Chrome.
The script opens one search tab and closes it when finished.

## Run

```sh
python scrape_jobs.py
python scrape_jobs.py --max-pages 1 --output jobs.csv
```

The default is three Google result pages per query. A successful run replaces
`jobs.csv` with UTF-8 columns `title` and `url`. Duplicate posting
links appear once. A successful search with no matching postings produces a
header-only file. If a search fails, the previous CSV is preserved.

If Google requests consent, complete the prompt in Chrome before rerunning.
If Google presents a CAPTCHA, try again later.

## Edit search exclusions

Add or remove phrases in `exclusions.txt`, one plain phrase per line. The
scraper ignores blank lines and applies every phrase as a quoted Google
exclusion to both searches. Save the file as UTF-8.
