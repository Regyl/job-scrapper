import os
from collections.abc import Iterable

import psycopg
from psycopg.rows import DictRow, TupleRow, dict_row


JobRow = tuple[str, str, str | None, str, str, str]


def connect() -> psycopg.Connection[TupleRow]:
    return psycopg.connect(
        os.environ.get("DATABASE_URL", "postgresql://user:pwd@127.0.0.1:5432/db"),
        connect_timeout=5,
    )


def existing_job_urls(urls: list[str]) -> set[str]:
    with connect() as connection:
        rows = connection.execute("SELECT url FROM jobs WHERE url = ANY(%s)", (urls,))
        return {url for (url,) in rows}


def save_jobs(rows: Iterable[JobRow]) -> None:
    with connect() as connection, connection.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO jobs (title, url, location, company_name, source, description)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (url) DO UPDATE
                SET title = EXCLUDED.title,
                    location = EXCLUDED.location,
                    company_name = EXCLUDED.company_name,
                    source = EXCLUDED.source,
                    description = EXCLUDED.description
            """,
            rows,
        )


def list_jobs(show_all: bool) -> list[DictRow]:
    with connect() as connection, connection.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            """
            SELECT title, url, location, company_name, source, description, first_seen, checked, sponsor_visa
            FROM jobs
            WHERE %s OR NOT checked
            ORDER BY first_seen DESC, url
            """,
            (show_all,),
        )
        return cursor.fetchall()


def set_checked(url: str, checked: bool) -> bool:
    with connect() as connection:
        result = connection.execute(
            "UPDATE jobs SET checked = %s WHERE url = %s", (checked, url)
        )
        return result.rowcount == 1


def mark_no_sponsorship(url: str) -> bool:
    with connect() as connection:
        result = connection.execute(
            "UPDATE jobs SET sponsor_visa = FALSE, checked = TRUE WHERE url = %s",
            (url,),
        )
        return result.rowcount == 1
