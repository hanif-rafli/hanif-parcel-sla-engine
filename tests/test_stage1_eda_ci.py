"""Deterministic CI tests for Stage 1 Attribute EDA (SQL, stats, SVGs, HTML, and PDF wrapper)."""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import numpy as np
import psycopg
import pytest
from psycopg import sql

from parcel_sla.config import Settings, load_settings
from parcel_sla.db import get_connection
from parcel_sla.stage1_clean import build_clean_oltp
from parcel_sla.stage1_dq import build_dq_quarantine
from parcel_sla.stage1_eda_charts import render_all_charts
from parcel_sla.stage1_eda_data import load_stage1_eda_bundle
from parcel_sla.stage1_eda_report import (
    build_report_html,
    find_headless_browser,
    render_html_to_pdf,
)
from parcel_sla.stage1_ingest import load_raw_oltp

CI_EDA_TEST_DB = "parcel_sla_eda_ci_test"


def _write_eda_synthetic_csvs(data_dir: Path) -> None:
    """Write synthetic 9-table CSVs covering early, 0d same-day, late, and mixed-lane orders."""
    (data_dir / "olist_customers_dataset.csv").write_text(
        "customer_id,customer_unique_id,customer_zip_code_prefix,customer_city,customer_state\n"
        "c1,cu1,01037,sao paulo,SP\n"
        "c2,cu2,20040,rio de janeiro,RJ\n"
        "c3,cu3,01037,sao paulo,SP\n"
        "c4,cu4,87025,maringa,PR\n",
        encoding="utf-8",
    )
    (data_dir / "olist_geolocation_dataset.csv").write_text(
        "geolocation_zip_code_prefix,geolocation_lat,geolocation_lng,"
        "geolocation_city,geolocation_state\n"
        "01037,-23.5456,-46.6392,sao paulo,SP\n"
        "20040,-22.9068,-43.1729,rio de janeiro,RJ\n"
        "87025,-23.4200,-51.9330,maringa,PR\n",
        encoding="utf-8",
    )
    (data_dir / "olist_sellers_dataset.csv").write_text(
        "seller_id,seller_zip_code_prefix,seller_city,seller_state\n"
        "s1,01037,sao paulo,SP\n"
        "s2,87025,maringa,PR\n",
        encoding="utf-8",
    )
    (data_dir / "product_category_name_translation.csv").write_bytes(
        b"\xef\xbb\xbfproduct_category_name,product_category_name_english\n"
        b"beleza_saude,health_beauty\n"
        b"moveis_decoracao,furniture_decor\n"
    )
    (data_dir / "olist_products_dataset.csv").write_text(
        "product_id,product_category_name,product_name_lenght,product_description_lenght,"
        "product_photos_qty,product_weight_g,product_length_cm,product_height_cm,product_width_cm\n"
        "p1,beleza_saude,40,287,1,200,16,10,14\n"
        "p2,beleza_saude,35,200,2,1500,25,15,20\n"
        "p3,moveis_decoracao,30,150,2,5000,40,30,30\n"
        "p4,moveis_decoracao,30,150,2,30000,80,50,50\n",
        encoding="utf-8",
    )
    # o1: Same-State, very early (-8d)
    # o2: Interstate, delivered ON promised day at 14:30 (calendar=on-time, midnight-ts=breach!)
    # o3: Mixed-Lane (SP + PR sellers -> SP customer), 3 days late
    # o4: SLA-invalid (customer_ts < carrier_ts -> quarantined)
    (data_dir / "olist_orders_dataset.csv").write_text(
        "order_id,customer_id,order_status,order_purchase_timestamp,order_approved_at,"
        "order_delivered_carrier_date,order_delivered_customer_date,"
        "order_estimated_delivery_date\n"
        "o1,c1,delivered,2018-05-01 10:00:00,2018-05-01 11:00:00,"
        "2018-05-02 10:00:00,2018-05-04 12:00:00,2018-05-12 00:00:00\n"
        "o2,c2,delivered,2018-05-01 09:00:00,2018-05-01 12:00:00,"
        "2018-05-03 12:00:00,2018-05-10 14:30:00,2018-05-10 00:00:00\n"
        "o3,c3,delivered,2018-05-01 08:00:00,2018-05-02 08:00:00,"
        "2018-05-04 08:00:00,2018-05-15 16:00:00,2018-05-12 00:00:00\n"
        "o4,c4,delivered,2018-05-01 10:00:00,2018-05-01 11:00:00,"
        "2018-05-10 12:00:00,2018-05-08 12:00:00,2018-05-15 00:00:00\n",
        encoding="utf-8",
    )
    (data_dir / "olist_order_items_dataset.csv").write_text(
        "order_id,order_item_id,product_id,seller_id,shipping_limit_date,price,freight_value\n"
        "o1,1,p1,s1,2018-05-04 10:00:00,100.00,12.00\n"
        "o2,1,p2,s1,2018-05-04 10:00:00,250.00,24.00\n"
        "o3,1,p3,s1,2018-05-04 10:00:00,500.00,45.00\n"
        "o3,2,p4,s2,2018-05-04 10:00:00,900.00,95.00\n"
        "o4,1,p1,s2,2018-05-04 10:00:00,50.00,10.00\n",
        encoding="utf-8",
    )
    (data_dir / "olist_order_payments_dataset.csv").write_text(
        "order_id,payment_sequential,payment_type,payment_installments,payment_value\n"
        "o1,1,credit_card,1,112.00\n"
        "o2,1,credit_card,3,274.00\n"
        "o3,1,boleto,1,1540.00\n"
        "o4,1,credit_card,1,60.00\n",
        encoding="utf-8",
    )
    (data_dir / "olist_order_reviews_dataset.csv").write_text(
        "review_id,order_id,review_score,review_comment_title,review_comment_message,"
        "review_creation_date,review_answer_timestamp\n"
        'r1,o1,5,"fast","arrived early",2018-05-05 00:00:00,2018-05-05 08:00:00\n'
        'r2,o2,4,"ok","on promised day",2018-05-11 00:00:00,2018-05-11 09:00:00\n'
        'r3,o3,1,"late","3 days late",2018-05-16 00:00:00,2018-05-16 10:00:00\n',
        encoding="utf-8",
    )


@pytest.fixture()
def isolated_eda_db() -> Iterator[Settings]:
    """Provision and tear down a temporary PostgreSQL DB isolated from `parcel_sla_dw`."""
    base = load_settings()
    admin_settings = replace(base, pg_db="postgres")
    test_settings = replace(base, pg_db=CI_EDA_TEST_DB)

    with psycopg.connect(admin_settings.dsn, autocommit=True) as admin_conn:
        with admin_conn.cursor() as cur:
            cur.execute(
                sql.SQL("DROP DATABASE IF EXISTS {db} WITH (FORCE)").format(
                    db=sql.Identifier(CI_EDA_TEST_DB)
                )
            )
            cur.execute(sql.SQL("CREATE DATABASE {db}").format(db=sql.Identifier(CI_EDA_TEST_DB)))

    try:
        yield test_settings
    finally:
        with psycopg.connect(admin_settings.dsn, autocommit=True) as admin_conn:
            with admin_conn.cursor() as cur:
                cur.execute(
                    sql.SQL("DROP DATABASE IF EXISTS {db} WITH (FORCE)").format(
                        db=sql.Identifier(CI_EDA_TEST_DB)
                    )
                )


def test_stage1_eda_sql_charts_and_html_end_to_end(
    tmp_path: Path,
    isolated_eda_db: Settings,
) -> None:
    """Runs Stage 1 -> all 5 SQL EDA queries -> SVG charts -> HTML assembly in isolated Postgres."""
    _write_eda_synthetic_csvs(tmp_path)

    with get_connection(isolated_eda_db) as conn:
        load_raw_oltp(conn, tmp_path)
        build_dq_quarantine(conn)
        build_clean_oltp(conn)
        bundle = load_stage1_eda_bundle(conn)

    # KPI dual-breach reconciliation
    kpi = bundle.kpi
    assert kpi.total_orders == 4
    assert kpi.delivered_sla_valid == 3
    assert kpi.quarantined_sla_orders == 1
    assert kpi.breach_calendar_count == 1
    assert kpi.breach_timestamp_count == 2
    assert kpi.same_day_midnight_gap_count == 1
    assert kpi.products_at_30kg_cap == 1

    # Theme A basic stats invariants
    assert len(bundle.theme_a_stats) == 6
    assert (bundle.theme_a_stats["non_null_count"] == 3).all()
    assert (bundle.theme_a_stats["null_count"] == 0).all()
    assert (bundle.theme_a_stats["min_val"] <= bundle.theme_a_stats["median_val"]).all()
    assert (bundle.theme_a_stats["median_val"] <= bundle.theme_a_stats["max_val"]).all()

    # All 5 outlier spotlight categories populated
    assert set(bundle.extreme_outliers["spotlight_key"]) == {
        "slowest_deliveries",
        "heaviest_orders",
        "heaviest_products",
        "highest_item_prices",
        "worst_freight_to_price_ratio",
    }

    # 3-bucket lane reconciliation (Same-State + Interstate + Mixed-Lane == 3)
    lane_counts = dict(
        zip(
            bundle.lane_transit_sla["lane_type"],
            bundle.lane_transit_sla["order_count"],
            strict=True,
        )
    )
    assert lane_counts == {"Same-State": 1, "Interstate": 1, "Mixed-Lane": 1}

    # Exact positive correlations via pandas/numpy (no scipy required)
    assert bundle.weight_freight_corr.n_pairs == 5
    assert np.isfinite(bundle.weight_freight_corr.pearson_r)
    assert bundle.weight_freight_corr.pearson_r > 0.9
    assert bundle.weight_freight_corr.spearman_rho > 0.9

    # Inline SVG generation & HTML5 report assembly
    charts = render_all_charts(bundle)
    for svg in (
        charts.theme_a_histograms_svg,
        charts.theme_a_boxplots_svg,
        charts.sla_vs_reviews_svg,
        charts.weight_vs_freight_svg,
        charts.lane_comparison_svg,
    ):
        assert svg.startswith("<svg")
        assert svg.endswith("</svg>")

    html_doc = build_report_html(bundle, charts, report_date="2026-12-30")
    assert "<!DOCTYPE html>" in html_doc
    assert "SLA Breach (Calendar-Day)" in html_doc
    assert "SLA Breach (Midnight-TS)" in html_doc
    assert "0d (Promised Day)" in html_doc
    assert "Mixed-Lane" in html_doc


def test_find_headless_browser_raises_when_missing(tmp_path: Path) -> None:
    missing = [tmp_path / "no_edge.exe", tmp_path / "no_chrome.exe"]
    with pytest.raises(FileNotFoundError, match="No headless Chromium/Edge executable"):
        find_headless_browser(candidates=missing)


def test_render_html_to_pdf_handles_browser_error_and_valid_pdf(tmp_path: Path) -> None:
    fake_browser = tmp_path / "msedge.exe"
    fake_browser.write_bytes(b"")
    out_pdf = tmp_path / "out.pdf"
    captured_cmds: list[list[str]] = []

    def failing_runner(
        cmd: list[str], **_kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, returncode=1, stdout="", stderr="gpu init failed")

    with pytest.raises(RuntimeError, match="Headless PDF conversion failed"):
        render_html_to_pdf(
            "<html></html>",
            output_pdf_path=out_pdf,
            browser_path=fake_browser,
            runner=failing_runner,
        )

    def ok_runner(
        cmd: list[str], **_kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        captured_cmds.append(cmd)
        out_pdf.write_bytes(b"%PDF-1.4\n%fake-pdf\n")
        return subprocess.CompletedProcess(cmd, returncode=0, stdout="", stderr="")

    result = render_html_to_pdf(
        "<html><body>ok</body></html>",
        output_pdf_path=out_pdf,
        browser_path=fake_browser,
        runner=ok_runner,
    )
    assert result == out_pdf.resolve()
    assert len(captured_cmds) == 1
    cmd = captured_cmds[0]
    assert "--headless" in cmd
    assert "--disable-gpu" in cmd
    assert "--no-pdf-header-footer" in cmd
    assert any(arg.startswith("--print-to-pdf=") for arg in cmd)
