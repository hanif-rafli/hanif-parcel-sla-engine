"""Deterministic end-to-end Stage 1 PostgreSQL test (runs both locally and in GitHub Actions CI).

Creates an isolated temporary database (`parcel_sla_ci_test`) so running this test locally
never touches the full 1.55M-row Olist warehouse (`parcel_sla_dw`).
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import psycopg
import pytest
from psycopg import sql

from parcel_sla.config import Settings, load_settings
from parcel_sla.db import get_connection
from parcel_sla.stage1_audit import run_dirty_data_audit
from parcel_sla.stage1_clean import build_clean_oltp
from parcel_sla.stage1_dq import build_dq_quarantine
from parcel_sla.stage1_ingest import load_raw_oltp

CI_TEST_DB = "parcel_sla_ci_test"


def _write_synthetic_olist_csvs(data_dir: Path) -> None:
    """Write synthetic 9-table Olist CSVs covering Taniar & Rahayu (2021) Ch. 20.1 classes."""
    (data_dir / "olist_customers_dataset.csv").write_text(
        "customer_id,customer_unique_id,customer_zip_code_prefix,customer_city,customer_state\n"
        "c1,cu1,01037,são paulo,SP\n"
        "c2,cu2,87025,maringa,PR\n"
        "c3,cu3,99999,cidade fantasma,SP\n",
        encoding="utf-8",
    )
    (data_dir / "olist_geolocation_dataset.csv").write_text(
        "geolocation_zip_code_prefix,geolocation_lat,geolocation_lng,"
        "geolocation_city,geolocation_state\n"
        "01037,-23.5456,-46.6392,são paulo,SP\n"
        "01037,-23.5456,-46.6392,são paulo,SP\n"
        "01037,-23.5500,-46.6400,sao paulo,SP\n"
        "01037,-23.5500,-46.6400,sao paulo,AC\n"
        "01037,41.6140,-8.4116,vila nova de campos,SP\n"
        "87025,-23.4200,-51.9330,maringa,PR\n",
        encoding="utf-8",
    )
    (data_dir / "olist_sellers_dataset.csv").write_text(
        "seller_id,seller_zip_code_prefix,seller_city,seller_state\n"
        "s1,01037,sao paulo / sao paulo,SP\n"
        "s2,87025,vendas@creditparts.com.br,PR\n",
        encoding="utf-8",
    )
    # Include UTF-8 BOM on category translation (matching real Kaggle file)
    (data_dir / "product_category_name_translation.csv").write_bytes(
        b"\xef\xbb\xbfproduct_category_name,product_category_name_english\n"
        b"beleza_saude,health_beauty\n"
    )
    (data_dir / "olist_products_dataset.csv").write_text(
        "product_id,product_category_name,product_name_lenght,product_description_lenght,"
        "product_photos_qty,product_weight_g,product_length_cm,product_height_cm,product_width_cm\n"
        "p1,beleza_saude,40,287,1,225,16,10,14\n"
        "p2,pc_gamer,30,150,2,0,20,15,10\n"
        "p3,,25,100,1,,12,8,8\n",
        encoding="utf-8",
    )
    (data_dir / "olist_orders_dataset.csv").write_text(
        "order_id,customer_id,order_status,order_purchase_timestamp,order_approved_at,"
        "order_delivered_carrier_date,order_delivered_customer_date,"
        "order_estimated_delivery_date\n"
        "o1,c1,delivered,2018-05-01 10:00:00,2018-05-01 11:00:00,"
        "2018-05-02 12:00:00,2018-05-06 15:00:00,2018-05-10 00:00:00\n"
        "o2,c2,delivered,2018-05-01 10:00:00,2018-05-01 11:00:00,"
        "2018-05-10 12:00:00,2018-05-08 15:00:00,2018-05-15 00:00:00\n"
        "o3,c3,canceled,2018-05-02 09:00:00,2018-05-02 09:30:00,"
        ",2018-05-05 10:00:00,2018-05-12 00:00:00\n",
        encoding="utf-8",
    )
    (data_dir / "olist_order_items_dataset.csv").write_text(
        "order_id,order_item_id,product_id,seller_id,shipping_limit_date,price,freight_value\n"
        "o1,1,p1,s1,2018-05-04 10:00:00,100.00,15.00\n"
        "o2,1,p2,s2,2018-05-04 10:00:00,200.00,20.00\n",
        encoding="utf-8",
    )
    (data_dir / "olist_order_payments_dataset.csv").write_text(
        "order_id,payment_sequential,payment_type,payment_installments,payment_value\n"
        "o1,1,credit_card,2,100.00\n"
        "o1,2,voucher,1,15.00\n"
        "o2,1,credit_card,0,220.00\n"
        "o3,1,not_defined,1,0.00\n",
        encoding="utf-8",
    )
    (data_dir / "olist_order_reviews_dataset.csv").write_text(
        "review_id,order_id,review_score,review_comment_title,review_comment_message,"
        "review_creation_date,review_answer_timestamp\n"
        'r1,o1,5,"   ","great",2018-05-07 00:00:00,2018-05-07 10:00:00\n'
        'r2,o1,4,"good","updated",2018-05-08 00:00:00,2018-05-08 10:00:00\n'
        'r3,o2,1,"late","arrived weird",2018-05-09 00:00:00,2018-05-09 10:00:00\n',
        encoding="utf-8",
    )


@pytest.fixture()
def isolated_ci_db() -> Iterator[Settings]:
    """Create and drop an isolated temporary Postgres DB for end-to-end pipeline testing."""
    base = load_settings()
    admin_settings = replace(base, pg_db="postgres")
    test_settings = replace(base, pg_db=CI_TEST_DB)

    with psycopg.connect(admin_settings.dsn, autocommit=True) as admin_conn:
        with admin_conn.cursor() as cur:
            cur.execute(
                sql.SQL("DROP DATABASE IF EXISTS {db} WITH (FORCE)").format(
                    db=sql.Identifier(CI_TEST_DB)
                )
            )
            cur.execute(sql.SQL("CREATE DATABASE {db}").format(db=sql.Identifier(CI_TEST_DB)))

    try:
        yield test_settings
    finally:
        with psycopg.connect(admin_settings.dsn, autocommit=True) as admin_conn:
            with admin_conn.cursor() as cur:
                cur.execute(
                    sql.SQL("DROP DATABASE IF EXISTS {db} WITH (FORCE)").format(
                        db=sql.Identifier(CI_TEST_DB)
                    )
                )


def test_stage1_full_pipeline_end_to_end_on_synthetic_dirty_data(
    tmp_path: Path,
    isolated_ci_db: Settings,
) -> None:
    """Runs 01_raw -> 02_audit -> 03_dq -> 04_clean on dirty synthetic fixtures in Postgres."""
    _write_synthetic_olist_csvs(tmp_path)

    with get_connection(isolated_ci_db) as conn:
        load_results = load_raw_oltp(conn, tmp_path)
        assert all(r.matches for r in load_results)

        audit_findings = run_dirty_data_audit(conn)
        triggered_audit = {
            f.rule_code: f.defect_count for f in audit_findings if f.defect_count > 0
        }

        dq_summary = build_dq_quarantine(conn)
        dq_map = {row.rule_code: row.total_affected_rows for row in dq_summary}

        # Every triggered Ch. 20.1 audit rule must reconcile 1-to-1 with dq.audit_summary
        assert dq_map == triggered_audit
        assert triggered_audit["INC_DELIVERED_BEFORE_CARRIER"] == 1
        assert triggered_audit["RANGE_GEO_OUTSIDE_BRAZIL"] == 1
        assert triggered_audit["RANGE_PRODUCT_WEIGHT_ZERO"] == 1
        assert triggered_audit["RANGE_PAYMENT_INST_ZERO"] == 1
        assert triggered_audit["NULL_EMPTY_STR_IN_REVIEWS"] == 1

        clean_counts = {r.clean_table: r for r in build_clean_oltp(conn)}
        assert clean_counts["orders"].clean_rows == 3
        assert clean_counts["geolocation_zip"].clean_rows == 2
        assert clean_counts["order_reviews_latest"].clean_rows == 2

        with conn.cursor() as cur:
            # o1 is SLA-valid; o2 (negative transit) & o3 (canceled w/ delivery date) are FALSE
            cur.execute("SELECT order_id, is_sla_valid FROM clean_oltp.orders ORDER BY order_id")
            assert cur.fetchall() == [("o1", True), ("o2", False), ("o3", False)]

            # Messy seller cities normalized/repaired via zip lookup
            cur.execute("SELECT seller_id, seller_city FROM clean_oltp.sellers ORDER BY seller_id")
            assert cur.fetchall() == [("s1", "sao paulo"), ("s2", "maringa")]

            # Sentinel 0g weight -> NULL; unmapped pc_gamer & NULL category resolved
            cur.execute(
                """
                SELECT product_id, product_category_name_english, product_weight_g
                FROM clean_oltp.products
                ORDER BY product_id
                """
            )
            rows = cur.fetchall()
            assert rows[0][1] == "health_beauty" and rows[0][2] == 225
            assert rows[1][1] == "pc_gamer" and rows[1][2] is None
            assert rows[2][1] == "unknown" and rows[2][2] is None

            # Blank review title -> NULL; latest review per order kept (r2 for o1)
            cur.execute(
                "SELECT review_comment_title FROM clean_oltp.order_reviews WHERE review_id = 'r1'"
            )
            assert cur.fetchone()[0] is None
            cur.execute(
                "SELECT review_id, raw_review_count FROM clean_oltp.order_reviews_latest "
                "WHERE order_id = 'o1'"
            )
            assert cur.fetchone() == ("r2", 2)

            # Modal state for 01037 resolves to SP (not AC), excluding out-of-Brazil point
            cur.execute(
                "SELECT state, city FROM clean_oltp.geolocation_zip WHERE zip_code_prefix = '01037'"
            )
            assert cur.fetchone() == ("SP", "sao paulo")
