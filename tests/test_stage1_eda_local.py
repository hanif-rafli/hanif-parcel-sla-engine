"""Full local Olist reconciliation tests for the Stage 1 Attribute EDA pipeline and PDF."""

from __future__ import annotations

import pytest

from parcel_sla.config import load_settings
from parcel_sla.db import get_connection
from parcel_sla.stage1_eda_data import load_stage1_eda_bundle
from parcel_sla.stage1_eda_report import DEFAULT_OUTPUT_PDF

pytestmark = pytest.mark.local_olist


def test_local_olist_eda_exact_reconciliation() -> None:
    """Verify exact KPI, lane, review, and correlation invariants on live 1.55M-row Olist DB."""
    settings = load_settings()
    with get_connection(settings) as conn:
        bundle = load_stage1_eda_bundle(conn)

    kpi = bundle.kpi
    assert kpi.total_orders == 99_441
    assert kpi.delivered_orders == 96_478
    assert kpi.delivered_sla_valid == 95_082
    assert kpi.breach_calendar_count == 6_509
    assert kpi.breach_timestamp_count == 7_792
    assert kpi.same_day_midnight_gap_count == 1_283
    assert kpi.products_at_30kg_cap == 143

    # 3-bucket lane totals reconcile 100% to delivered SLA-valid orders
    lane_map = dict(
        zip(
            bundle.lane_transit_sla["lane_type"],
            bundle.lane_transit_sla["order_count"],
            strict=True,
        )
    )
    assert lane_map == {"Same-State": 34_060, "Interstate": 60_782, "Mixed-Lane": 240}
    assert sum(lane_map.values()) == kpi.delivered_sla_valid

    # Review lateness buckets reconcile 100% and prove the post-breach 1-star cliff
    assert int(bundle.sla_vs_reviews["order_count"].sum()) == kpi.delivered_sla_valid
    assert int(bundle.sla_vs_reviews["reviewed_orders"].sum()) == 94_443
    rev_idx = bundle.sla_vs_reviews.set_index("bucket_order")
    assert float(rev_idx.loc[3, "pct_1_star"]) < 12.0  # 0d Promised Day behaves close to on-time
    assert float(rev_idx.loc[6, "pct_1_star"]) > 60.0  # >7d Late triggers severe 1-star spike

    # Weight vs. freight correlations across all non-null weight line items
    assert bundle.weight_freight_corr.n_pairs == 112_624
    assert bundle.weight_freight_corr.pearson_r > 0.5
    assert bundle.weight_freight_corr.spearman_rho > 0.4


def test_committed_stage1_eda_pdf_exists_and_is_valid() -> None:
    """Confirm docs/reports/stage1_attribute_eda.pdf is generated and non-empty."""
    assert DEFAULT_OUTPUT_PDF.is_file(), f"Missing generated PDF at {DEFAULT_OUTPUT_PDF}"
    data = DEFAULT_OUTPUT_PDF.read_bytes()
    assert data[:5] == b"%PDF-"
    assert len(data) > 100_000
