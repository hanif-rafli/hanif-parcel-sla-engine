-- =============================================================================
-- Stage 1 Attribute EDA (Query 03): SLA Lateness vs. Customer Review Scores
-- =============================================================================
-- Methodology grounding:
--   David Taniar & Wenny Rahayu (2021), *Data Warehousing and Analytics*,
--   Ch. 20.2.5 "Explore Multiple Attributes" (Book pp. 569-572).
--
-- Analytical question:
--   How steeply do 1-star reviews spike once delivery slips past the promised
--   estimated date — and do same-day deliveries (`0d (Promised Day)`, where
--   `delivered::date = estimated::date` but timestamp > 00:00:00) behave like
--   on-time deliveries or late deliveries?
--
-- Join discipline:
--   Uses `clean_oltp.order_reviews_latest` (1 row per order_id) via LEFT JOIN
--   so multi-review orders never cause fan-out and unreviewed orders remain
--   counted accurately in `order_count`.
-- =============================================================================

WITH bucketed AS (
    SELECT
        o.order_id,
        (o.order_delivered_customer_date::date - o.order_estimated_delivery_date::date) AS cal_delta_days,
        CASE
            WHEN (o.order_delivered_customer_date::date - o.order_estimated_delivery_date::date) <= -7
                THEN 1
            WHEN (o.order_delivered_customer_date::date - o.order_estimated_delivery_date::date) BETWEEN -6 AND -1
                THEN 2
            WHEN (o.order_delivered_customer_date::date - o.order_estimated_delivery_date::date) = 0
                THEN 3
            WHEN (o.order_delivered_customer_date::date - o.order_estimated_delivery_date::date) BETWEEN 1 AND 3
                THEN 4
            WHEN (o.order_delivered_customer_date::date - o.order_estimated_delivery_date::date) BETWEEN 4 AND 7
                THEN 5
            ELSE 6
        END AS bucket_order,
        CASE
            WHEN (o.order_delivered_customer_date::date - o.order_estimated_delivery_date::date) <= -7
                THEN '<= -7d (Very Early)'
            WHEN (o.order_delivered_customer_date::date - o.order_estimated_delivery_date::date) BETWEEN -6 AND -1
                THEN '-6d to -1d (Early)'
            WHEN (o.order_delivered_customer_date::date - o.order_estimated_delivery_date::date) = 0
                THEN '0d (Promised Day)'
            WHEN (o.order_delivered_customer_date::date - o.order_estimated_delivery_date::date) BETWEEN 1 AND 3
                THEN '1-3d Late'
            WHEN (o.order_delivered_customer_date::date - o.order_estimated_delivery_date::date) BETWEEN 4 AND 7
                THEN '4-7d Late'
            ELSE '> 7d Late'
        END AS lateness_bucket,
        r.review_score,
        (r.review_comment_title IS NOT NULL OR r.review_comment_message IS NOT NULL) AS has_comment
    FROM clean_oltp.orders o
    LEFT JOIN clean_oltp.order_reviews_latest r
      ON r.order_id = o.order_id
    WHERE o.order_status = 'delivered'
      AND o.is_sla_valid = TRUE
)
SELECT
    bucket_order,
    lateness_bucket,
    COUNT(*)::bigint AS order_count,
    COUNT(review_score)::bigint AS reviewed_orders,
    ROUND(AVG(review_score)::numeric, 2) AS mean_review_score,
    ROUND(
        (percentile_cont(0.5) WITHIN GROUP (ORDER BY review_score))::numeric,
        2
    ) AS median_review_score,
    ROUND(
        100.0 * COUNT(*) FILTER (WHERE review_score = 1) / NULLIF(COUNT(review_score), 0),
        2
    ) AS pct_1_star,
    ROUND(
        100.0 * COUNT(*) FILTER (WHERE review_score = 5) / NULLIF(COUNT(review_score), 0),
        2
    ) AS pct_5_star,
    ROUND(
        100.0 * COUNT(*) FILTER (WHERE has_comment) / NULLIF(COUNT(review_score), 0),
        2
    ) AS pct_with_comment
FROM bucketed
GROUP BY bucket_order, lateness_bucket
ORDER BY bucket_order;
