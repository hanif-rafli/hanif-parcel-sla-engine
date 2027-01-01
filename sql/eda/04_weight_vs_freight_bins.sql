-- =============================================================================
-- Stage 1 Attribute EDA (Query 04): Product Weight vs. Freight Value Brackets
-- =============================================================================
-- Methodology grounding:
--   David Taniar & Wenny Rahayu (2021), *Data Warehousing and Analytics*,
--   Ch. 20.2.5 "Explore Multiple Attributes" (Book pp. 569-572).
--
-- Analytical question:
--   How strongly does parcel weight drive shipping freight across line items,
--   and how wide is the interquartile freight spread (Q1 -> Q3) inside each
--   weight bracket (driven by origin-to-destination lane distance)?
--
-- Note:
--   Operates at line-item grain (`clean_oltp.order_items` joined to `products`)
--   excluding the few items whose product weight is SQL NULL (including the 4
--   sentinel 0g products standardized to NULL in Stage 1).
-- =============================================================================

WITH binned AS (
    SELECT
        p.product_weight_g,
        oi.price,
        oi.freight_value,
        (oi.freight_value / oi.price) AS freight_to_price_ratio,
        CASE
            WHEN p.product_weight_g <= 250   THEN 1
            WHEN p.product_weight_g <= 500   THEN 2
            WHEN p.product_weight_g <= 1000  THEN 3
            WHEN p.product_weight_g <= 2000  THEN 4
            WHEN p.product_weight_g <= 5000  THEN 5
            WHEN p.product_weight_g <= 10000 THEN 6
            WHEN p.product_weight_g <= 20000 THEN 7
            ELSE 8
        END AS bin_order,
        CASE
            WHEN p.product_weight_g <= 250   THEN '<= 250 g'
            WHEN p.product_weight_g <= 500   THEN '251-500 g'
            WHEN p.product_weight_g <= 1000  THEN '501 g-1 kg'
            WHEN p.product_weight_g <= 2000  THEN '1-2 kg'
            WHEN p.product_weight_g <= 5000  THEN '2-5 kg'
            WHEN p.product_weight_g <= 10000 THEN '5-10 kg'
            WHEN p.product_weight_g <= 20000 THEN '10-20 kg'
            ELSE '> 20 kg'
        END AS weight_bracket
    FROM clean_oltp.order_items oi
    JOIN clean_oltp.products p
      ON p.product_id = oi.product_id
    WHERE p.product_weight_g IS NOT NULL
)
SELECT
    bin_order,
    weight_bracket,
    COUNT(*)::bigint AS item_count,
    ROUND((percentile_cont(0.50) WITHIN GROUP (ORDER BY product_weight_g))::numeric, 1)
        AS median_weight_g,
    ROUND((percentile_cont(0.25) WITHIN GROUP (ORDER BY freight_value))::numeric, 2)
        AS q1_freight,
    ROUND((percentile_cont(0.50) WITHIN GROUP (ORDER BY freight_value))::numeric, 2)
        AS median_freight,
    ROUND(AVG(freight_value)::numeric, 2)
        AS mean_freight,
    ROUND((percentile_cont(0.75) WITHIN GROUP (ORDER BY freight_value))::numeric, 2)
        AS q3_freight,
    ROUND((percentile_cont(0.50) WITHIN GROUP (ORDER BY freight_to_price_ratio))::numeric, 3)
        AS median_freight_to_price_ratio
FROM binned
GROUP BY bin_order, weight_bracket
ORDER BY bin_order;
