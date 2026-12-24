"""Stage 1 (Step 2): Load all 9 raw Olist CSVs into PostgreSQL `raw_oltp` via COPY."""

from __future__ import annotations

import csv
import time
from dataclasses import dataclass
from pathlib import Path

import psycopg
from psycopg import sql

from parcel_sla.config import REPO_ROOT, Settings, load_settings
from parcel_sla.db import execute_sql_file, get_connection

RAW_OLTP_DDL_PATH = REPO_ROOT / "sql" / "stage1" / "01_create_raw_oltp.sql"
COPY_CHUNK_CHARS = 65_536


@dataclass(frozen=True)
class RawTableSpec:
    """Mapping from an Olist CSV extract to its unconstrained `raw_oltp` table."""

    table_name: str
    csv_filename: str


OLIST_RAW_TABLES: tuple[RawTableSpec, ...] = (
    RawTableSpec("customers", "olist_customers_dataset.csv"),
    RawTableSpec("geolocation", "olist_geolocation_dataset.csv"),
    RawTableSpec("order_items", "olist_order_items_dataset.csv"),
    RawTableSpec("order_payments", "olist_order_payments_dataset.csv"),
    RawTableSpec("order_reviews", "olist_order_reviews_dataset.csv"),
    RawTableSpec("orders", "olist_orders_dataset.csv"),
    RawTableSpec("products", "olist_products_dataset.csv"),
    RawTableSpec("sellers", "olist_sellers_dataset.csv"),
    RawTableSpec("product_category_translation", "product_category_name_translation.csv"),
)


@dataclass(frozen=True)
class TableLoadResult:
    """Verification record comparing source CSV rows against PostgreSQL loaded rows."""

    table_name: str
    csv_filename: str
    csv_rows: int
    db_rows: int
    elapsed_seconds: float

    @property
    def matches(self) -> bool:
        return self.csv_rows == self.db_rows


def resolve_csv_files(data_dir: Path) -> list[tuple[RawTableSpec, Path]]:
    """Validate that the data directory and all 9 expected Olist CSVs exist."""
    if not data_dir.exists():
        raise FileNotFoundError(
            f"Olist dataset directory does not exist: {data_dir}. "
            "Extract the 9 Kaggle CSVs there or set OLIST_DATA_DIR in .env."
        )

    resolved: list[tuple[RawTableSpec, Path]] = []
    missing: list[str] = []
    for spec in OLIST_RAW_TABLES:
        csv_path = data_dir / spec.csv_filename
        if not csv_path.is_file():
            missing.append(spec.csv_filename)
        else:
            resolved.append((spec, csv_path))

    if missing:
        raise FileNotFoundError(
            f"Missing {len(missing)} Olist CSV file(s) in {data_dir}: {', '.join(missing)}"
        )

    return resolved


def count_csv_rows(csv_path: Path) -> int:
    """Count logical RFC-4180 data rows (excluding header), stripping UTF-8 BOM if present."""
    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.reader(fh)
        next(reader, None)  # skip header
        return sum(1 for _ in reader)


def load_raw_oltp(
    conn: psycopg.Connection,
    data_dir: Path,
    ddl_path: Path = RAW_OLTP_DDL_PATH,
) -> list[TableLoadResult]:
    """Create `raw_oltp` tables (idempotently), truncate, COPY-load all 9 CSVs, and verify."""
    file_pairs = resolve_csv_files(data_dir)
    execute_sql_file(conn, ddl_path)

    results: list[TableLoadResult] = []
    for spec, csv_path in file_pairs:
        started = time.perf_counter()
        csv_rows = count_csv_rows(csv_path)

        with conn.cursor() as cur:
            cur.execute(
                sql.SQL("TRUNCATE TABLE {schema}.{table}").format(
                    schema=sql.Identifier("raw_oltp"),
                    table=sql.Identifier(spec.table_name),
                )
            )
            copy_stmt = sql.SQL(
                "COPY {schema}.{table} FROM STDIN WITH (FORMAT csv, HEADER true, ENCODING 'UTF8')"
            ).format(
                schema=sql.Identifier("raw_oltp"),
                table=sql.Identifier(spec.table_name),
            )
            with (
                csv_path.open("r", encoding="utf-8-sig", newline="") as fh,
                cur.copy(copy_stmt) as copy,
            ):
                while chunk := fh.read(COPY_CHUNK_CHARS):
                    copy.write(chunk)

            cur.execute(
                sql.SQL("SELECT COUNT(*) FROM {schema}.{table}").format(
                    schema=sql.Identifier("raw_oltp"),
                    table=sql.Identifier(spec.table_name),
                )
            )
            row = cur.fetchone()
            db_rows = int(row[0]) if row is not None else 0

        elapsed = time.perf_counter() - started
        result = TableLoadResult(
            table_name=spec.table_name,
            csv_filename=spec.csv_filename,
            csv_rows=csv_rows,
            db_rows=db_rows,
            elapsed_seconds=elapsed,
        )
        if not result.matches:
            raise RuntimeError(
                f"Row count mismatch for raw_oltp.{spec.table_name}: "
                f"CSV has {csv_rows:,} rows, PostgreSQL loaded {db_rows:,} rows."
            )
        results.append(result)

    conn.commit()
    return results


def print_load_summary(results: list[TableLoadResult]) -> None:
    """Print a compact tabular verification summary of the raw load."""
    header = f"{'Table':38s} {'CSV Rows':>12s} {'DB Rows':>12s} {'Match':>6s} {'Time':>7s}"
    print(header)
    print("-" * len(header))
    total_rows = 0
    total_time = 0.0
    for r in results:
        total_rows += r.db_rows
        total_time += r.elapsed_seconds
        status = "OK" if r.matches else "FAIL"
        full_name = f"raw_oltp.{r.table_name}"
        print(
            f"{full_name:38s} {r.csv_rows:>12,d} {r.db_rows:>12,d} "
            f"{status:>6s} {r.elapsed_seconds:>6.2f}s"
        )
    print("-" * len(header))
    print(
        f"{'TOTAL (9 tables)':38s} {total_rows:>12,d} {total_rows:>12,d} "
        f"{'OK':>6s} {total_time:>6.2f}s"
    )


def main(settings: Settings | None = None) -> None:
    cfg = settings if settings is not None else load_settings()
    with get_connection(cfg) as conn:
        results = load_raw_oltp(conn, cfg.olist_data_dir)
    print_load_summary(results)


if __name__ == "__main__":
    main()
