-- =============================================================================
-- Stage 1 Attribute EDA (Query 01): Theme A Delivery SLA & Lifecycle Statistics
-- =============================================================================
-- Methodology grounding:
--   David Taniar & Wenny Rahayu (2021), *Data Warehousing and Analytics*,
--   Ch. 20.2.3.1 "Basic Statistics" & Ch. 20.2.3.3 "Value Distribution: Boxplots"
--   (Book pp. 559-567).
--
-- How to run:
--   Run directly in your VS Code PostgreSQL extension against `parcel_sla_dw`,
--   or via `python -m parcel_sla.stage1_eda_report`.
--
-- Population scope:
--   Delivered orders passing Stage 1 timestamp monotonicity invariants
--   (`order_status = 'delivered' AND is_sla_valid = TRUE` -> 95,082 orders on
--   full Olist). Quarantined orders (`is_sla_valid = FALSE`) remain logged in
--   `dq.quarantine` so corrupted negative intervals never skew timing statistics.
--
-- Attributes profiled (6 continuous lifecycle timing metrics):
--   1. approval_delay_hours : order_approved_at - order_purchase_timestamp (hours)
--   2. seller_handoff_days  : order_delivered_carrier_date - order_approved_at (days)
--   3. carrier_transit_days : order_delivered_customer_date - order_delivered_carrier_date (days)
--   4. total_delivery_days  : order_delivered_customer_date - order_purchase_timestamp (days)
--   5. promised_lead_days   : order_estimated_delivery_date - order_purchase_timestamp (days)
--   6. sla_delta_days       : order_delivered_customer_date - order_estimated_delivery_date (days)
--      Note: Negative = arrived before promised midnight; [0, 1) = arrived on
--      promised calendar day; >= 1 = at least one calendar day late.
-- =============================================================================

WITH sla_orders AS (
    SELECT
        EXTRACT(EPOCH FROM (order_approved_at - order_purchase_timestamp)) / 3600.0
            AS approval_delay_hours,
        EXTRACT(EPOCH FROM (order_delivered_carrier_date - order_approved_at)) / 86400.0
            AS seller_handoff_days,
        EXTRACT(EPOCH FROM (order_delivered_customer_date - order_delivered_carrier_date)) / 86400.0
            AS carrier_transit_days,
        EXTRACT(EPOCH FROM (order_delivered_customer_date - order_purchase_timestamp)) / 86400.0
            AS total_delivery_days,
        EXTRACT(EPOCH FROM (order_estimated_delivery_date - order_purchase_timestamp)) / 86400.0
            AS promised_lead_days,
        EXTRACT(EPOCH FROM (order_delivered_customer_date - order_estimated_delivery_date)) / 86400.0
            AS sla_delta_days
    FROM clean_oltp.orders
    WHERE order_status = 'delivered'
      AND is_sla_valid = TRUE
),
-- Unpivot the 6 attributes into long (attribute_name, unit, val) rows so one
-- unified aggregation computes identical Taniar & Rahayu §20.2.3 metrics across all 6.
unpivoted AS (
    SELECT
        v.attr_order,
        v.attribute_name,
        v.unit,
        v.val::double precision AS val
    FROM sla_orders o
    CROSS JOIN LATERAL (
        VALUES
            (1, 'approval_delay_hours', 'hours', o.approval_delay_hours),
            (2, 'seller_handoff_days',  'days',  o.seller_handoff_days),
            (3, 'carrier_transit_days', 'days',  o.carrier_transit_days),
            (4, 'total_delivery_days',  'days',  o.total_delivery_days),
            (5, 'promised_lead_days',   'days',  o.promised_lead_days),
            (6, 'sla_delta_days',       'days',  o.sla_delta_days)
    ) AS v(attr_order, attribute_name, unit, val)
),
-- Step 1: Compute basic statistics, quartiles (Q1/Q2/Q3), tail percentiles (P90/P95/P99),
-- and Tukey 1.5 x IQR boxplot fences per attribute (Book pp. 565-567).
summary_stats AS (
    SELECT
        attr_order,
        attribute_name,
        unit,
        COUNT(*)::bigint AS total_rows,
        COUNT(val)::bigint AS non_null_count,
        COUNT(*) FILTER (WHERE val IS NULL)::bigint AS null_count,
        COUNT(*) FILTER (WHERE val = 0)::bigint AS zero_count,
        MIN(val) AS min_val,
        percentile_cont(0.25) WITHIN GROUP (ORDER BY val) AS q1,
        percentile_cont(0.50) WITHIN GROUP (ORDER BY val) AS median_val,
        AVG(val) AS mean_val,
        percentile_cont(0.75) WITHIN GROUP (ORDER BY val) AS q3,
        percentile_cont(0.90) WITHIN GROUP (ORDER BY val) AS p90,
        percentile_cont(0.95) WITHIN GROUP (ORDER BY val) AS p95,
        percentile_cont(0.99) WITHIN GROUP (ORDER BY val) AS p99,
        MAX(val) AS max_val,
        STDDEV_SAMP(val) AS stddev_val
    FROM unpivoted
    GROUP BY attr_order, attribute_name, unit
),
fenced AS (
    SELECT
        s.*,
        (s.q3 - s.q1) AS iqr,
        s.q1 - 1.5 * (s.q3 - s.q1) AS lower_fence,
        s.q3 + 1.5 * (s.q3 - s.q1) AS upper_fence
    FROM summary_stats s
),
-- Step 2: Count exact low and high outliers strictly outside [lower_fence, upper_fence].
outlier_counts AS (
    SELECT
        u.attribute_name,
        COUNT(*) FILTER (WHERE u.val < f.lower_fence)::bigint AS low_outlier_count,
        COUNT(*) FILTER (WHERE u.val > f.upper_fence)::bigint AS high_outlier_count
    FROM unpivoted u
    JOIN fenced f ON f.attribute_name = u.attribute_name
    WHERE u.val IS NOT NULL
    GROUP BY u.attribute_name
)
SELECT
    f.attr_order,
    f.attribute_name,
    f.unit,
    f.total_rows,
    f.non_null_count,
    f.null_count,
    f.zero_count,
    ROUND(f.min_val::numeric, 2) AS min_val,
    ROUND(f.q1::numeric, 2) AS q1,
    ROUND(f.median_val::numeric, 2) AS median_val,
    ROUND(f.mean_val::numeric, 2) AS mean_val,
    ROUND(f.q3::numeric, 2) AS q3,
    ROUND(f.p90::numeric, 2) AS p90,
    ROUND(f.p95::numeric, 2) AS p95,
    ROUND(f.p99::numeric, 2) AS p99,
    ROUND(f.max_val::numeric, 2) AS max_val,
    ROUND(COALESCE(f.stddev_val, 0)::numeric, 2) AS stddev_val,
    ROUND(f.iqr::numeric, 2) AS iqr,
    ROUND(f.lower_fence::numeric, 2) AS lower_fence,
    ROUND(f.upper_fence::numeric, 2) AS upper_fence,
    COALESCE(o.low_outlier_count, 0)::bigint AS low_outlier_count,
    COALESCE(o.high_outlier_count, 0)::bigint AS high_outlier_count,
    ROUND(
        100.0 * COALESCE(o.high_outlier_count, 0) / NULLIF(f.non_null_count, 0),
        2
    ) AS high_outlier_pct
FROM fenced f
LEFT JOIN outlier_counts o ON o.attribute_name = f.attribute_name
ORDER BY f.attr_order;
