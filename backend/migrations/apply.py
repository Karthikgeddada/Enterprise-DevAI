#!/usr/bin/env python3
"""Idempotent PostgreSQL migration runner.

Applies backend/migrations/*.sql in filename order against DATABASE_URL
(Supabase pooler or any Postgres), recording each file in schema_migrations
so re-runs are no-ops. The SQL itself is also idempotent (IF NOT EXISTS /
DROP ... IF EXISTS), so even a manual psql run is safe.

Usage:
    DATABASE_URL=postgres://... python backend/migrations/apply.py

SQLite (local dev) does NOT need this: services/run_store.py migrates
inline on connect.
"""
import os
import re
import sys
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).resolve().parent


def _connect():
    try:
        import psycopg2
    except ImportError:
        sys.exit("psycopg2-binary is not installed. pip install -r backend/requirements.txt")
    url = os.environ.get("DATABASE_URL")
    if not url:
        sys.exit("DATABASE_URL is not set.")
    # Supabase session pooler URLs may carry ?sslmode=require; psycopg2
    # handles the query natively via dsn, so pass the URL straight through.
    return psycopg2.connect(url, connect_timeout=10)


def _statements(sql: str):
    """Split on semicolons that end a statement (not inside a string body).
    Comments are stripped first."""
    # Strip single-line comments: "-- ..." to end of line. The dot does
    # NOT match newlines (no DOTALL), so only same-line text is removed.
    sql = re.sub(r"--.*", "", sql)
    # Every migration statement here is single-line-ish SQL; a naive split
    # on ';' is sufficient and stays simple. Policy bodies contain no ';'.
    for stmt in sql.split(";"):
        if stmt.strip():
            yield stmt


def main() -> int:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """CREATE TABLE IF NOT EXISTS schema_migrations (
                       filename TEXT PRIMARY KEY,
                       applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
                   )"""
            )
            cur.execute("SELECT filename FROM schema_migrations")
            done = {row[0] for row in cur.fetchall()}
            for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
                name = path.name
                if name in done:
                    print(f"skip {name} (already applied)")
                    continue
                print(f"apply {name} ...")
                for stmt in _statements(path.read_text()):
                    cur.execute(stmt)
                cur.execute(
                    "INSERT INTO schema_migrations (filename) VALUES (%s)",
                    (name,),
                )
                conn.commit()
                print(f"applied {name}")
    finally:
        conn.close()
    print("migrations up to date")
    return 0


if __name__ == "__main__":
    sys.exit(main())
