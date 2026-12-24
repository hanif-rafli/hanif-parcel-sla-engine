"""Stage 1 (Step 4b): Materialize typed, constrained `clean_oltp` staging tables."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import psycopg
from psycopg import sql

from parcel_sla.config import REPO_ROOT, Settings, load_settings
from parcel_sla.db import execute_sql_file, get_connection

CLEAN_OLTP_SQL_PATH = REPO_ROOT / "sql" / "stage1" / "04_build_clean_oltp.sql"

# Pairs of (clean_oltp table, corresponding raw_oltp table, reconciliation note)
CLEAN_TABLE_SPECS: tuple[tuple[str, str, str], ...] = (
    ("geolocation_zip", "geolocation", "1 centroid per valid Brazil zip"),
    ("customers", "customers", "1:1 exact reconciliation"),
    ("sellers", "sellers", "1:1 exact reconciliation"),
    ("product_category_translation", "product_category_translation", "+2 manual mappings"),
    ("products", "products", "1:1 exact reconciliation"),
    ("orders", "orders", "1:1 exact (1,411 is_sla_valid=FALSE)"),
    ("order_items", "order_items", "1:1 exact reconciliation"),
    ("order_payments", "order_payments", "1:1 exact reconciliation"),
    ("order_reviews", "order_reviews", "1:1 exact reconciliation"),
    ("order_reviews_latest", "order_reviews", "1 latest review per order_id"),
)


@dataclass(frozen=True)
class CleanTableCount:
    """Reconciliation count comparing `raw_oltp` against `clean_oltp`."""

    clean_table: str
    raw_table: str
    raw_rows: int
    clean_rows: int
    note: str


def build_clean_oltp(
    conn: psycopg.Connection,
    sql_path: Path = CLEAN_OLTP_SQL_PATH,
) -> list[CleanTableCount]:
    """Execute `04_build_clean_oltp.sql` atomically and return row-count reconciliation."""
    execute_sql_file(conn, sql_path)
    conn.commit()
    return fetch_clean_reconciliation(conn)


def fetch_clean_reconciliation(conn: psycopg.Connection) -> list[CleanTableCount]:
    """Query exact row counts for each `clean_oltp` table alongside its `raw_oltp` source."""
    results: list[CleanTableCount] = []
    with conn.cursor() as cur:
        for clean_tbl, raw_tbl, note in CLEAN_TABLE_SPECS:
            cur.execute(
                sql.SQL("SELECT COUNT(*) FROM raw_oltp.{t}").format(t=sql.Identifier(raw_tbl))
            )
            raw_rows = int(cur.fetchone()[0])

            cur.execute(
                sql.SQL("SELECT COUNT(*) FROM clean_oltp.{t}").format(t=sql.Identifier(clean_tbl))
            )
            clean_rows = int(cur.fetchone()[0])

            results.append(
                CleanTableCount(
                    clean_table=clean_tbl,
                    raw_table=raw_tbl,
                    raw_rows=raw_rows,
                    clean_rows=clean_rows,
                    note=note,
                )
            )
    return results


def print_clean_summary(rows: list[CleanTableCount]) -> None:
    """Print the `raw_oltp` -> `clean_oltp` reconciliation table."""
    header = (
        f"{'clean_oltp Table':40s} {'Raw Rows':>11s} {'Clean Rows':>11s}  {'Reconciliation Note'}"
    )
    print(header)
    print("-" * (len(header) + 18))
    for r in rows:
        full_name = f"clean_oltp.{r.clean_table}"
        print(f"{full_name:40s} {r.raw_rows:>11,d} {r.clean_rows:>11,d}  {r.note}")


def main(settings: Settings | None = None) -> None:
    cfg = settings if settings is not None else load_settings()
    with get_connection(cfg) as conn:
        summary = build_clean_oltp(conn)
    print_clean_summary(summary)


if __name__ == "__main__":
    main()
