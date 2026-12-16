CREATE TABLE IF NOT EXISTS jobs (
    url TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    location TEXT,
    company_name TEXT NOT NULL,
    source TEXT NOT NULL,
    description TEXT NOT NULL,
    first_seen TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    checked BOOLEAN NOT NULL DEFAULT FALSE
);
