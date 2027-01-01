"""Stage 1 Attribute EDA: SQL data extraction plus pandas/numpy derived statistics.

Executes `sql/eda/01..05_*.sql` against `clean_oltp` (grounded in Taniar & Rahayu's
*Data Warehousing and Analytics*, 2021, Ch. 20.2.3–20.2.5) and computes skewness plus
Pearson/Spearman correlations via pandas and numpy.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import psycopg

from parcel_sla.config import REPO_ROOT

EDA_SQL_DIR = REPO_ROOT / "sql" / "eda"
SQL_THEME_A_STATS = EDA_SQL_DIR / "01_theme_a_basic_stats.sql"
SQL_EXTREME_OUTLIERS = EDA_SQL_DIR / "02_extreme_outliers.sql"
SQL_SLA_VS_REVIEWS = EDA_SQL_DIR / "03_sla_vs_reviews.sql"
SQL_WEIGHT_VS_FREIGHT = EDA_SQL_DIR / "04_weight_vs_freight_bins.sql"
SQL_LANE_TRANSIT_SLA = EDA_SQL_DIR / "05_lane_transit_sla.sql"


@dataclass(frozen=True)
class EdaKpiSummary:
    """Top-level dataset coverage and dual SLA breach KPI counts."""

    total_orders: int
    delivered_orders: int
    delivered_sla_valid: int
    quarantined_sla_orders: int
    breach_calendar_count: int
    breach_calendar_pct: float
    breach_timestamp_count: int
    breach_timestamp_pct: float
    same_day_midnight_gap_count: int
    reviewed_sla_valid_orders: int
    missing_review_sla_valid_orders: int
    total_items: int
    non_null_weight_items: int
    zero_freight_items: int
    products_at_30kg_cap: int
    max_catalog_weight_g: float
    min_purchase_date: str
    max_purchase_date: str
    order_status_counts: tuple[tuple[str, int, float], ...]


@dataclass(frozen=True)
class WeightFreightCorrelations:
    """Exact linear and rank correlation metrics between product weight and freight."""

    n_pairs: int
    pearson_r: float
    spearman_rho: float
    log10_weight_pearson_r: float


@dataclass(frozen=True)
class Stage1EdaBundle:
    """Complete data payload driving Stage 1 EDA charts and the editorial PDF report."""

    kpi: EdaKpiSummary
    theme_a_stats: pd.DataFrame
    extreme_outliers: pd.DataFrame
    sla_vs_reviews: pd.DataFrame
    weight_vs_freight_bins: pd.DataFrame
    lane_transit_sla: pd.DataFrame
    raw_timings: pd.DataFrame
    raw_weight_freight: pd.DataFrame
    weight_freight_corr: WeightFreightCorrelations


def _query_to_dataframe(conn: psycopg.Connection, query: str) -> pd.DataFrame:
    """Execute a SQL SELECT and return a typed pandas DataFrame with float-safe numerics."""
    with conn.cursor() as cur:
        cur.execute(query)
        columns = [desc.name for desc in cur.description or ()]
        rows = cur.fetchall()
    df = pd.DataFrame(rows, columns=columns)
    for col in df.columns:
        if df[col].dtype == object and not df[col].empty:
            first_valid = df[col].dropna()
            if not first_valid.empty and type(first_valid.iloc[0]).__name__ == "Decimal":
                df[col] = df[col].astype(float)
    return df


def _run_sql_file_df(conn: psycopg.Connection, sql_path: Path) -> pd.DataFrame:
    """Read and execute a SQL file from `sql/eda/` into a pandas DataFrame."""
    if not sql_path.exists():
        raise FileNotFoundError(f"EDA SQL file not found: {sql_path}")
    return _query_to_dataframe(conn, sql_path.read_text(encoding="utf-8"))


def _fetch_kpi_summary(conn: psycopg.Connection) -> EdaKpiSummary:
    """Fetch executive KPI counts, dual SLA breach totals, and order status distribution."""
    kpi_query = """
        WITH order_kpis AS (
            SELECT
                COUNT(*)::bigint AS total_orders,
                COUNT(*) FILTER (WHERE order_status = 'delivered')::bigint AS delivered_orders,
                COUNT(*) FILTER (
                    WHERE order_status = 'delivered' AND is_sla_valid
                )::bigint AS delivered_sla_valid,
                COUNT(*) FILTER (WHERE NOT is_sla_valid)::bigint AS quarantined_sla_orders,
                COUNT(*) FILTER (
                    WHERE order_status = 'delivered' AND is_sla_valid
                      AND order_delivered_customer_date::date > order_estimated_delivery_date::date
                )::bigint AS breach_calendar_count,
                COUNT(*) FILTER (
                    WHERE order_status = 'delivered' AND is_sla_valid
                      AND order_delivered_customer_date > order_estimated_delivery_date
                )::bigint AS breach_timestamp_count,
                COUNT(*) FILTER (
                    WHERE order_status = 'delivered' AND is_sla_valid
                      AND order_delivered_customer_date::date = order_estimated_delivery_date::date
                      AND order_delivered_customer_date > order_estimated_delivery_date
                )::bigint AS same_day_midnight_gap_count,
                MIN(order_purchase_timestamp)::date::text AS min_purchase_date,
                MAX(order_purchase_timestamp)::date::text AS max_purchase_date
            FROM clean_oltp.orders
        ),
        review_kpis AS (
            SELECT
                COUNT(r.review_score)::bigint AS reviewed_sla_valid_orders,
                (COUNT(*) - COUNT(r.review_score))::bigint AS missing_review_sla_valid_orders
            FROM clean_oltp.orders o
            LEFT JOIN clean_oltp.order_reviews_latest r ON r.order_id = o.order_id
            WHERE o.order_status = 'delivered' AND o.is_sla_valid
        ),
        item_kpis AS (
            SELECT
                COUNT(*)::bigint AS total_items,
                COUNT(p.product_weight_g)::bigint AS non_null_weight_items,
                COUNT(*) FILTER (WHERE oi.freight_value = 0)::bigint AS zero_freight_items
            FROM clean_oltp.order_items oi
            JOIN clean_oltp.products p ON p.product_id = oi.product_id
        ),
        product_kpis AS (
            SELECT
                COUNT(*) FILTER (WHERE product_weight_g = 30000)::bigint AS products_at_30kg_cap,
                COALESCE(MAX(product_weight_g), 0)::double precision AS max_catalog_weight_g
            FROM clean_oltp.products
        )
        SELECT
            o.total_orders,
            o.delivered_orders,
            o.delivered_sla_valid,
            o.quarantined_sla_orders,
            o.breach_calendar_count,
            o.breach_timestamp_count,
            o.same_day_midnight_gap_count,
            r.reviewed_sla_valid_orders,
            r.missing_review_sla_valid_orders,
            i.total_items,
            i.non_null_weight_items,
            i.zero_freight_items,
            p.products_at_30kg_cap,
            p.max_catalog_weight_g,
            o.min_purchase_date,
            o.max_purchase_date
        FROM order_kpis o
        CROSS JOIN review_kpis r
        CROSS JOIN item_kpis i
        CROSS JOIN product_kpis p
    """
    status_query = """
        SELECT
            order_status,
            COUNT(*)::bigint AS cnt
        FROM clean_oltp.orders
        GROUP BY order_status
        ORDER BY cnt DESC, order_status ASC
    """
    with conn.cursor() as cur:
        cur.execute(kpi_query)
        row: tuple[Any, ...] | None = cur.fetchone()
        if row is None:
            raise RuntimeError("KPI summary query returned no rows from clean_oltp.orders.")
        cur.execute(status_query)
        status_rows = cur.fetchall()

    total_orders = int(row[0])
    delivered_sla_valid = int(row[2])
    breach_cal = int(row[4])
    breach_ts = int(row[5])

    denom_sla = delivered_sla_valid if delivered_sla_valid > 0 else 1
    denom_all = total_orders if total_orders > 0 else 1

    status_tuple = tuple(
        (str(st), int(cnt), round(100.0 * int(cnt) / denom_all, 2))
        for st, cnt in status_rows
    )

    return EdaKpiSummary(
        total_orders=total_orders,
        delivered_orders=int(row[1]),
        delivered_sla_valid=delivered_sla_valid,
        quarantined_sla_orders=int(row[3]),
        breach_calendar_count=breach_cal,
        breach_calendar_pct=round(100.0 * breach_cal / denom_sla, 2),
        breach_timestamp_count=breach_ts,
        breach_timestamp_pct=round(100.0 * breach_ts / denom_sla, 2),
        same_day_midnight_gap_count=int(row[6]),
        reviewed_sla_valid_orders=int(row[7]),
        missing_review_sla_valid_orders=int(row[8]),
        total_items=int(row[9]),
        non_null_weight_items=int(row[10]),
        zero_freight_items=int(row[11]),
        products_at_30kg_cap=int(row[12]),
        max_catalog_weight_g=float(row[13]),
        min_purchase_date=str(row[14] or ""),
        max_purchase_date=str(row[15] or ""),
        order_status_counts=status_tuple,
    )


def _fetch_raw_timings(conn: psycopg.Connection) -> pd.DataFrame:
    """Pull Theme A continuous lifecycle timings for skewness and distribution charts."""
    query = """
        SELECT
            EXTRACT(EPOCH FROM (order_approved_at - order_purchase_timestamp)) / 3600.0
                AS approval_delay_hours,
            EXTRACT(EPOCH FROM (order_delivered_carrier_date - order_approved_at)) / 86400.0
                AS seller_handoff_days,
            EXTRACT(
                EPOCH FROM (order_delivered_customer_date - order_delivered_carrier_date)
            ) / 86400.0 AS carrier_transit_days,
            EXTRACT(
                EPOCH FROM (order_delivered_customer_date - order_purchase_timestamp)
            ) / 86400.0 AS total_delivery_days,
            EXTRACT(
                EPOCH FROM (order_estimated_delivery_date - order_purchase_timestamp)
            ) / 86400.0 AS promised_lead_days,
            EXTRACT(
                EPOCH FROM (order_delivered_customer_date - order_estimated_delivery_date)
            ) / 86400.0 AS sla_delta_days
        FROM clean_oltp.orders
        WHERE order_status = 'delivered'
          AND is_sla_valid = TRUE
    """
    return _query_to_dataframe(conn, query)


def _fetch_raw_weight_freight(conn: psycopg.Connection) -> pd.DataFrame:
    """Pull line-item (product_weight_g, freight_value) pairs for correlation and scatter charts."""
    query = """
        SELECT
            p.product_weight_g::double precision AS product_weight_g,
            oi.freight_value::double precision AS freight_value
        FROM clean_oltp.order_items oi
        JOIN clean_oltp.products p
          ON p.product_id = oi.product_id
        WHERE p.product_weight_g IS NOT NULL
    """
    return _query_to_dataframe(conn, query)


def compute_weight_freight_correlations(df: pd.DataFrame) -> WeightFreightCorrelations:
    """Compute exact Pearson r, Spearman rho, and log10-weight Pearson r using pandas/numpy."""
    clean = df[["product_weight_g", "freight_value"]].dropna()
    n_pairs = len(clean)
    if (
        n_pairs < 2
        or clean["product_weight_g"].nunique() < 2
        or clean["freight_value"].nunique() < 2
    ):
        return WeightFreightCorrelations(
            n_pairs=n_pairs,
            pearson_r=float("nan"),
            spearman_rho=float("nan"),
            log10_weight_pearson_r=float("nan"),
        )

    weights = clean["product_weight_g"].astype(float)
    freight = clean["freight_value"].astype(float)
    pearson_r = float(weights.corr(freight, method="pearson"))
    # Spearman rho is exact Pearson r on average-tied ranks (avoids requiring scipy)
    spearman_rho = float(
        weights.rank(method="average").corr(freight.rank(method="average"), method="pearson")
    )
    log_weights = pd.Series(np.log10(weights.to_numpy()), index=weights.index)
    log_pearson_r = float(log_weights.corr(freight, method="pearson"))

    return WeightFreightCorrelations(
        n_pairs=n_pairs,
        pearson_r=round(pearson_r, 4),
        spearman_rho=round(spearman_rho, 4),
        log10_weight_pearson_r=round(log_pearson_r, 4),
    )


def load_stage1_eda_bundle(conn: psycopg.Connection) -> Stage1EdaBundle:
    """Run all 5 Stage 1 EDA SQL queries and attach pandas/numpy skewness & correlations."""
    kpi = _fetch_kpi_summary(conn)
    theme_a_stats = _run_sql_file_df(conn, SQL_THEME_A_STATS)
    extreme_outliers = _run_sql_file_df(conn, SQL_EXTREME_OUTLIERS)
    sla_vs_reviews = _run_sql_file_df(conn, SQL_SLA_VS_REVIEWS)
    weight_vs_freight_bins = _run_sql_file_df(conn, SQL_WEIGHT_VS_FREIGHT)
    lane_transit_sla = _run_sql_file_df(conn, SQL_LANE_TRANSIT_SLA)

    raw_timings = _fetch_raw_timings(conn)
    raw_weight_freight = _fetch_raw_weight_freight(conn)

    # Attach pandas sample skewness directly onto the Theme A summary scorecard
    skew_values: list[float] = []
    for attr_name in theme_a_stats["attribute_name"]:
        series = raw_timings[attr_name].dropna().astype(float)
        skew_val = float(series.skew()) if len(series) >= 3 else float("nan")
        skew_values.append(round(skew_val, 2) if np.isfinite(skew_val) else float("nan"))
    theme_a_stats = theme_a_stats.copy()
    theme_a_stats["skewness"] = skew_values

    corr = compute_weight_freight_correlations(raw_weight_freight)

    return Stage1EdaBundle(
        kpi=kpi,
        theme_a_stats=theme_a_stats,
        extreme_outliers=extreme_outliers,
        sla_vs_reviews=sla_vs_reviews,
        weight_vs_freight_bins=weight_vs_freight_bins,
        lane_transit_sla=lane_transit_sla,
        raw_timings=raw_timings,
        raw_weight_freight=raw_weight_freight,
        weight_freight_corr=corr,
    )
