"""PostgreSQL connection and SQL execution helpers."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import psycopg

from parcel_sla.config import Settings


@contextmanager
def get_connection(settings: Settings) -> Iterator[psycopg.Connection]:
    """Open and cleanly close a PostgreSQL connection."""
    conn = psycopg.connect(settings.dsn)
    try:
        yield conn
    finally:
        conn.close()


def execute_sql_file(conn: psycopg.Connection, sql_path: Path) -> None:
    """Execute a multi-statement SQL script file inside the active transaction."""
    if not sql_path.exists():
        raise FileNotFoundError(f"SQL file not found: {sql_path}")
    sql_text = sql_path.read_text(encoding="utf-8")
    with conn.cursor() as cur:
        cur.execute(sql_text)
