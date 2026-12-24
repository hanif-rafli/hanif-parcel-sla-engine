"""Tests for Stage 1 Step 4b: `clean_oltp` reconciliation, finance totals, and DQ invariants."""

from __future__ import annotations

import pytest

from parcel_sla.config import load_settings
from parcel_sla.db import get_connection
from parcel_sla.stage1_clean import build_clean_oltp, fetch_clean_reconciliation

pytestmark = pytest.mark.local_olist


def test_clean_oltp_exact_row_reconciliation() -> None:
    """Core operational tables reconcile 1:1 with raw_oltp; derived tables match expected grain."""
    settings = load_settings()
    with get_connection(settings) as conn:
        counts = {r.clean_table: r for r in fetch_clean_reconciliation(conn)}

        for tbl in (
            "customers",
            "sellers",
            "products",
            "orders",
            "order_items",
            "order_payments",
            "order_reviews",
        ):
            assert counts[tbl].clean_rows == counts[tbl].raw_rows, (
                f"clean_oltp.{tbl} ({counts[tbl].clean_rows}) != raw ({counts[tbl].raw_rows})"
            )

        assert counts["product_category_translation"].clean_rows == (
            counts["product_category_translation"].raw_rows + 2
        )

        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(DISTINCT order_id) FROM raw_oltp.order_reviews")
            distinct_review_orders = int(cur.fetchone()[0])
            assert counts["order_reviews_latest"].clean_rows == distinct_review_orders

            cur.execute("SELECT SUM(raw_review_count) FROM clean_oltp.order_reviews_latest")
            total_rolled_reviews = int(cur.fetchone()[0])
            assert total_rolled_reviews == counts["order_reviews"].raw_rows


def test_clean_oltp_preserves_exact_finance_totals() -> None:
    """Cleaning must never alter total item price, freight, or payment value by even 1 cent."""
    settings = load_settings()
    with get_connection(settings) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT
                (SELECT SUM(price::numeric(12, 2)) FROM raw_oltp.order_items),
                (SELECT SUM(price) FROM clean_oltp.order_items),
                (SELECT SUM(freight_value::numeric(12, 2)) FROM raw_oltp.order_items),
                (SELECT SUM(freight_value) FROM clean_oltp.order_items),
                (SELECT SUM(payment_value::numeric(12, 2)) FROM raw_oltp.order_payments),
                (SELECT SUM(payment_value) FROM clean_oltp.order_payments)
            """
        )
        raw_p, clean_p, raw_f, clean_f, raw_pay, clean_pay = cur.fetchone()
        assert clean_p == raw_p
        assert clean_f == raw_f
        assert clean_pay == raw_pay


def test_clean_orders_sla_flag_and_monotonic_invariants() -> None:
    """`is_sla_valid = FALSE` matches dq.quarantine exactly; valid orders have 0 bad durations."""
    settings = load_settings()
    with get_connection(settings) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT COUNT(DISTINCT record_key)
            FROM dq.quarantine
            WHERE table_name = 'raw_oltp.orders'
              AND action_taken = 'quarantined_from_sla'
            """
        )
        quarantined_orders = int(cur.fetchone()[0])

        cur.execute("SELECT COUNT(*) FROM clean_oltp.orders WHERE NOT is_sla_valid")
        flagged_orders = int(cur.fetchone()[0])
        assert flagged_orders == quarantined_orders

        cur.execute(
            """
            SELECT COUNT(*)
            FROM clean_oltp.orders
            WHERE is_sla_valid
              AND order_status = 'delivered'
              AND (
                  order_approved_at IS NULL
                  OR order_delivered_carrier_date IS NULL
                  OR order_delivered_customer_date IS NULL
                  OR order_delivered_customer_date < order_delivered_carrier_date
                  OR order_delivered_carrier_date < order_approved_at
                  OR order_delivered_carrier_date < order_purchase_timestamp
                  OR order_approved_at < order_purchase_timestamp
              )
            """
        )
        assert int(cur.fetchone()[0]) == 0


def test_clean_geolocation_and_city_standardization() -> None:
    """Centroids stay strictly inside Brazil; messy seller cities are cleanly repaired."""
    settings = load_settings()
    with get_connection(settings) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT COUNT(*)
            FROM clean_oltp.geolocation_zip
            WHERE centroid_lat NOT BETWEEN -34.0 AND 6.0
               OR centroid_lng NOT BETWEEN -75.0 AND -34.0
               OR zip_code_prefix !~ '^\\d{5}$'
            """
        )
        assert int(cur.fetchone()[0]) == 0

        cur.execute(
            """
            SELECT COUNT(*)
            FROM clean_oltp.sellers
            WHERE seller_city ~ '[/\\\\,@]' OR seller_city ~ '^\\d+$'
            """
        )
        assert int(cur.fetchone()[0]) == 0

        # Spot-check the two famously corrupted seller city entries repaired via zip lookup
        cur.execute(
            """
            SELECT seller_id, seller_city
            FROM clean_oltp.sellers
            WHERE seller_id IN (
                '4b5f66b7adcf57f1ecc0d3c07dd6b177',
                'ceb7b4fb9401cd378de7886317ad1b47'
            )
            """
        )
        repaired = dict(cur.fetchall())
        assert repaired["4b5f66b7adcf57f1ecc0d3c07dd6b177"] == "maringa"
        assert repaired["ceb7b4fb9401cd378de7886317ad1b47"] == "rio de janeiro"


def test_clean_products_payments_and_reviews_null_standardization() -> None:
    """Zero-gram weights, zero installments, unmapped categories, and blank reviews are clean."""
    settings = load_settings()
    with get_connection(settings) as conn, conn.cursor() as cur:
        # 4 sentinel-zero weights converted to NULL -> 0 non-positive weights remain
        cur.execute("SELECT COUNT(*) FROM clean_oltp.products WHERE product_weight_g <= 0")
        assert int(cur.fetchone()[0]) == 0

        # 2 originally NULL weights + 4 sentinel zeros = 6 NULL weights in clean_oltp.products
        cur.execute("SELECT COUNT(*) FROM clean_oltp.products WHERE product_weight_g IS NULL")
        assert int(cur.fetchone()[0]) == 6

        # Both previously unmapped Portuguese categories are cleanly translated
        cur.execute(
            """
            SELECT product_category_name, product_category_name_english, COUNT(*)
            FROM clean_oltp.products
            WHERE product_category_name IN (
                'pc_gamer', 'portateis_cozinha_e_preparadores_de_alimentos'
            )
            GROUP BY 1, 2
            """
        )
        mapped = {r[0]: (r[1], int(r[2])) for r in cur.fetchall()}
        assert mapped == {
            "pc_gamer": ("pc_gamer", 3),
            "portateis_cozinha_e_preparadores_de_alimentos": ("small_kitchen_appliances", 10),
        }

        # Zero <=0 payment installments remain; 2 sentinel rows converted to NULL
        cur.execute(
            "SELECT COUNT(*) FROM clean_oltp.order_payments WHERE payment_installments <= 0"
        )
        assert int(cur.fetchone()[0]) == 0
        cur.execute(
            "SELECT COUNT(*) FROM clean_oltp.order_payments WHERE payment_installments IS NULL"
        )
        assert int(cur.fetchone()[0]) == 2

        # Zero blank/whitespace-only comment strings remain in reviews
        cur.execute(
            """
            SELECT COUNT(*)
            FROM clean_oltp.order_reviews
            WHERE (review_comment_title IS NOT NULL AND btrim(review_comment_title) = '')
               OR (review_comment_message IS NOT NULL AND btrim(review_comment_message) = '')
            """
        )
        assert int(cur.fetchone()[0]) == 0


def test_build_clean_oltp_is_idempotent() -> None:
    """Re-running 04_build_clean_oltp.sql reproduces identical reconciliation counts."""
    settings = load_settings()
    with get_connection(settings) as conn:
        before = fetch_clean_reconciliation(conn)
        after = build_clean_oltp(conn)
    assert after == before
