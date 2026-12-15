# Java job search scraper

Run Google searches for Java jobs mentioning phrases from `data/target-filters.txt`
on Lever, Greenhouse, and Ashby. Verified postings are stored in PostgreSQL and
can be reviewed from a local web page.

## Setup

Use Python 3.10 or newer and an open Google Chrome session with support for remote
debugging from the settings page.

From the repository root, create a virtual environment and install the runtime
dependencies. Dependency groups require pip 25.1 or newer.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade 'pip>=25.1'
python -m pip install --group runtime
```

In your current Chrome window, open `chrome://inspect/#remote-debugging` and
enable remote debugging. When the script connects, click **Allow** in Chrome.
The script opens one search tab and closes it when finished.

## Run

Start PostgreSQL and apply the schema from the repository root. The schema
command can be rerun with the same Docker volume.

```sh
docker compose up -d --wait
docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U user -d db < schema.sql
```

Launch the review page on the same machine as Chrome.

```sh
python review_jobs.py
```

Open [Job review](http://127.0.0.1:8000). Use **Run scrape** to fetch jobs and
**Mark checked** to clear them from the unchecked view. Open **All jobs** to
see checked posts or reopen them.

Copy `.env.example` to `.env` next to `scrape_jobs.py` to change the scraper
settings. Exported environment variables override the file. The same settings
apply when the review page starts the scraper.

```sh
cp .env.example .env
python scrape_jobs.py
MAX_PAGES=1 python scrape_jobs.py
SPECIFIC_COUNTRIES_ONLY=true python scrape_jobs.py
```

| Variable | Default | Description |
|---|---:|---|
| `MAX_PAGES` | `20` | Google result pages per query, at least one. |
| `DELAY_SECONDS` | `1` | Finite, non-negative wait in seconds for Google result pages and verification retries. |
| `SPECIFIC_COUNTRIES_ONLY` | `false` | Set to `true` to search by target country. |
| `POSTING_ATTEMPTS` | `2` | Total attempts per public page or job-board API request, including the initial request. Set to `1` to disable retries. |

Edit `data/target-filters.txt` with one phrase per line. The scraper ignores blank
lines and runs a separate Google query for each source and phrase, combining the
quoted phrase with `"java"`. Save the file as UTF-8 with at least one phrase.

Country-specific search reads `data/target-locations.txt` and runs one Google query
per source, filter phrase, and country. Edit the UTF-8 file with one country per
line. The country is a quoted search term, so a posting can match when it mentions
the country even if its listed location is elsewhere.

New links are saved with
their first-seen time and start unchecked. Rediscovered links can get updated
titles and locations and keep their first-seen time and review status. Jobs
without a location from the job board are stored with a NULL location. Older
postings stay in the database, including after an empty scrape. The scraper excludes
postings that return HTTP 404 and reports verification errors before saving
anything from the run. The previous `jobs.csv` is an archive.

Both commands use the local Compose database by default. Set `DATABASE_URL`
to use a different PostgreSQL connection, and apply `schema.sql` there first.

If Google requests consent, complete the prompt in Chrome before rerunning.
If Google presents a CAPTCHA, solve it in the Chrome tab opened by the scraper.
Discovery pauses and resumes automatically once the challenge clears.

## Run tests

From the repository root with the virtual environment active, install the test
group, which includes the runtime dependencies, and run pytest.

```sh
python -m pip install --group test
python -m pytest
```

## Edit search exclusions

Add or remove phrases in `exclusions.txt`, one plain phrase per line. The
scraper ignores blank lines and applies every phrase as a quoted Google
exclusion to all searches. It also checks the descriptions fetched from Lever,
Greenhouse, and Ashby for those phrases, allowing differences in case, Unicode
formatting, and whitespace. Save the file as UTF-8.

Add or remove locations in `data/location-exclusions.txt`, one full location
per line. The scraper compares each line with the full location it would save,
including case, spaces, and punctuation. For a posting with several locations,
copy the whole value, including the ` / ` separators. Blank lines are ignored.
The filter applies during scraping. Jobs already saved stay in the database.
