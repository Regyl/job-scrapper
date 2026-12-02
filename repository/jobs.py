import os

import psycopg
from psycopg.rows import dict_row


def connect():
    return psycopg.connect(
        os.environ.get("DATABASE_URL", "postgresql://user:pwd@127.0.0.1:5432/db"),
        connect_timeout=5,
    )


def save_jobs(rows):
    with connect() as connection, connection.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO jobs (title, url, location, company_name, source)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (url) DO UPDATE
                SET title = EXCLUDED.title,
                    location = EXCLUDED.location,
                    company_name = EXCLUDED.company_name,
                    source = EXCLUDED.source
            """,
            rows,
        )


def list_jobs(show_all):
    with connect() as connection, connection.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            """
            SELECT title, url, location, company_name, source, first_seen, checked
            FROM jobs
            WHERE %s OR NOT checked
            ORDER BY first_seen DESC, url
            """,
            (show_all,),
        )
        return cursor.fetchall()


def set_checked(url, checked):
    with connect() as connection:
        result = connection.execute(
            "UPDATE jobs SET checked = %s WHERE url = %s", (checked, url)
        )
        return result.rowcount == 1
