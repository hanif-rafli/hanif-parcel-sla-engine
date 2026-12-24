"""Tests for Stage 1 Step 1-2: raw Olist CSV validation and PostgreSQL raw_oltp load."""

from __future__ import annotations

from pathlib import Path

import psycopg
import pytest

from parcel_sla.config import load_settings
from parcel_sla.db import get_connection
from parcel_sla.stage1_ingest import (
    OLIST_RAW_TABLES,
    count_csv_rows,
    resolve_csv_files,
)


def test_registry_covers_all_nine_olist_tables() -> None:
    assert len(OLIST_RAW_TABLES) == 9
    assert len({spec.table_name for spec in OLIST_RAW_TABLES}) == 9
    assert len({spec.csv_filename for spec in OLIST_RAW_TABLES}) == 9


def test_resolve_csv_files_raises_on_missing_directory(tmp_path: Path) -> None:
    missing_dir = tmp_path / "does_not_exist"
    with pytest.raises(FileNotFoundError, match="does not exist"):
        resolve_csv_files(missing_dir)


def test_resolve_csv_files_raises_on_incomplete_directory(tmp_path: Path) -> None:
    (tmp_path / "olist_orders_dataset.csv").write_text("order_id\n1\n", encoding="utf-8")
    with pytest.raises(FileNotFoundError, match="Missing 8 Olist CSV"):
        resolve_csv_files(tmp_path)


def test_count_csv_rows_handles_bom_and_multiline_quotes(tmp_path: Path) -> None:
    sample = tmp_path / "sample.csv"
    sample.write_bytes(
        b"\xef\xbb\xbfid,comment\r\n"
        b'1,"line one\r\nline two"\r\n'
        b"2,plain\r\n"
    )
    assert count_csv_rows(sample) == 2


@pytest.mark.local_olist
def test_raw_oltp_tables_reconcile_exact_csv_counts() -> None:
    settings = load_settings()
    file_pairs = resolve_csv_files(settings.olist_data_dir)

    with get_connection(settings) as conn, conn.cursor() as cur:
        for spec, csv_path in file_pairs:
            expected = count_csv_rows(csv_path)
            cur.execute(
                psycopg.sql.SQL("SELECT COUNT(*) FROM raw_oltp.{table}").format(
                    table=psycopg.sql.Identifier(spec.table_name)
                )
            )
            actual = cur.fetchone()[0]
            assert actual == expected, f"raw_oltp.{spec.table_name}: {actual} != {expected}"


@pytest.mark.local_olist
def test_raw_oltp_preserves_leading_zero_zip_prefixes() -> None:
    settings = load_settings()
    with get_connection(settings) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT COUNT(*)
            FROM raw_oltp.geolocation
            WHERE geolocation_zip_code_prefix LIKE '0%'
            """
        )
        leading_zero_rows = cur.fetchone()[0]
        assert leading_zero_rows > 0
