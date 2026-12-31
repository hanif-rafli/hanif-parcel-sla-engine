-- =============================================================================
-- Stage 1 Attribute EDA (Query 05): Same-State vs. Interstate vs. Mixed-Lane
-- =============================================================================
-- Methodology grounding:
--   David Taniar & Wenny Rahayu (2021), *Data Warehousing and Analytics*,
--   Ch. 20.2.5 "Explore Multiple Attributes" (Book pp. 569-572).
--
-- Grain & Reconciliation:
--   Aggregates multi-item/multi-seller orders strictly to ORDER GRAIN first so
--   multi-item orders are never double-counted. Classifies all delivered
--   SLA-valid orders into 3 mutually exclusive buckets:
--     1. Same-State  : every seller on the order sits in the customer's state
--     2. Interstate  : every seller on the order sits outside the customer's state
--     3. Mixed-Lane  : multi-seller order with both same-state & interstate items
--   Sum of `order_count` across all 3 rows reconciles 100% to delivered
--   `is_sla_valid = TRUE` orders with items (95,082 on full Olist).
--
-- Dual SLA Breach Reporting:
--   Reports both `breach_calendar_pct` (`delivered::date > estimated::date`) and
--   `breach_timestamp_pct` (`delivered_ts > estimated_ts`) side-by-side.
-- =============================================================================

WITH order_lanes AS (
    SELECT
        o.order_id,
        EXTRACT(EPOCH FROM (o.order_delivered_customer_date - o.order_delivered_carrier_date)) / 86400.0
            AS carrier_transit_days,
        EXTRACT(EPOCH FROM (o.order_delivered_customer_date - o.order_purchase_timestamp)) / 86400.0
            AS total_delivery_days,
        (o.order_delivered_customer_date::date > o.order_estimated_delivery_date::date)
            AS is_breach_calendar,
        (o.order_delivered_customer_date > o.order_estimated_delivery_date)
            AS is_breach_timestamp,
        BOOL_OR(s.seller_state = c.customer_state) AS has_same_state,
        BOOL_OR(s.seller_state <> c.customer_state) AS has_interstate
    FROM clean_oltp.orders o
    JOIN clean_oltp.customers c ON c.customer_id = o.customer_id
    JOIN clean_oltp.order_items oi ON oi.order_id = o.order_id
    JOIN clean_oltp.sellers s ON s.seller_id = oi.seller_id
    WHERE o.order_status = 'delivered'
      AND o.is_sla_valid = TRUE
    GROUP BY
        o.order_id,
        o.order_delivered_customer_date,
        o.order_delivered_carrier_date,
        o.order_purchase_timestamp,
        o.order_estimated_delivery_date
),
classified AS (
    SELECT
        *,
        CASE
            WHEN has_same_state AND NOT has_interstate THEN 1
            WHEN NOT has_same_state AND has_interstate THEN 2
            ELSE 3
        END AS lane_order,
        CASE
            WHEN has_same_state AND NOT has_interstate THEN 'Same-State'
            WHEN NOT has_same_state AND has_interstate THEN 'Interstate'
            ELSE 'Mixed-Lane'
        END AS lane_type
    FROM order_lanes
),
totals AS (
    SELECT COUNT(*)::numeric AS grand_total FROM classified
)
SELECT
    c.lane_order,
    c.lane_type,
    COUNT(*)::bigint AS order_count,
    ROUND(100.0 * COUNT(*) / NULLIF(MAX(t.grand_total), 0), 2) AS order_share_pct,
    ROUND((percentile_cont(0.50) WITHIN GROUP (ORDER BY c.carrier_transit_days))::numeric, 2)
        AS median_carrier_days,
    ROUND(AVG(c.carrier_transit_days)::numeric, 2)
        AS mean_carrier_days,
    ROUND((percentile_cont(0.90) WITHIN GROUP (ORDER BY c.carrier_transit_days))::numeric, 2)
        AS p90_carrier_days,
    ROUND((percentile_cont(0.50) WITHIN GROUP (ORDER BY c.total_delivery_days))::numeric, 2)
        AS median_total_days,
    ROUND(
        100.0 * COUNT(*) FILTER (WHERE c.is_breach_calendar) / NULLIF(COUNT(*), 0),
        2
    ) AS breach_calendar_pct,
    ROUND(
        100.0 * COUNT(*) FILTER (WHERE c.is_breach_timestamp) / NULLIF(COUNT(*), 0),
        2
    ) AS breach_timestamp_pct
FROM classified c
CROSS JOIN totals t
GROUP BY c.lane_order, c.lane_type
ORDER BY c.lane_order;
