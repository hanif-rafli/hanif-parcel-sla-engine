-- =============================================================================
-- Stage 1 Attribute EDA (Query 02): Extreme Outlier Spotlights (Top-5 Records)
-- =============================================================================
-- Methodology grounding:
--   David Taniar & Wenny Rahayu (2021), *Data Warehousing and Analytics*,
--   Ch. 20.2.4 "Search Records" (Book pp. 567-569).
--
-- Purpose:
--   Once quartiles and boxplots highlight heavy right tails, inspect concrete
--   extreme records to distinguish genuine heavy/long-haul shipments from data
--   anomalies. Returns five Top-5 spotlight tables stacked cleanly:
--     1. slowest_deliveries          : Top 5 delivered SLA-valid orders by total_delivery_days
--     2. heaviest_orders             : Top 5 shipped orders by SUM(product_weight_g)
--     3. heaviest_products           : Top 5 catalog products by product_weight_g
--                                      (note: 143 products tie at Brazil's 30 kg postal cap)
--     4. highest_item_prices         : Top 5 single line items by price (BRL)
--     5. worst_freight_to_price_ratio: Top 5 line items where freight dominates item price
-- =============================================================================

WITH
-- 1. Top 5 slowest delivered SLA-valid orders (order grain)
order_seller_states AS (
    SELECT
        oi.order_id,
        STRING_AGG(DISTINCT s.seller_state, '/' ORDER BY s.seller_state) AS seller_states
    FROM clean_oltp.order_items oi
    JOIN clean_oltp.sellers s ON s.seller_id = oi.seller_id
    GROUP BY oi.order_id
),
slowest_deliveries AS (
    SELECT
        1 AS spotlight_order,
        'slowest_deliveries' AS spotlight_key,
        ROW_NUMBER() OVER (
            ORDER BY
                EXTRACT(EPOCH FROM (o.order_delivered_customer_date - o.order_purchase_timestamp)) DESC,
                o.order_id ASC
        )::integer AS rank_num,
        o.order_id AS entity_id,
        ROUND(
            (EXTRACT(EPOCH FROM (o.order_delivered_customer_date - o.order_purchase_timestamp)) / 86400.0)::numeric,
            2
        ) AS primary_metric,
        'days' AS metric_unit,
        format(
            'Lane %s -> %s | Carrier %sd | Est %sd | Review %s | Purchased %s',
            COALESCE(oss.seller_states, '?'),
            c.customer_state,
            ROUND(
                (EXTRACT(EPOCH FROM (o.order_delivered_customer_date - o.order_delivered_carrier_date)) / 86400.0)::numeric,
                1
            ),
            ROUND(
                (EXTRACT(EPOCH FROM (o.order_estimated_delivery_date - o.order_purchase_timestamp)) / 86400.0)::numeric,
                1
            ),
            COALESCE(r.review_score::text || '/5', 'none'),
            to_char(o.order_purchase_timestamp, 'YYYY-MM-DD')
        ) AS secondary_context
    FROM clean_oltp.orders o
    JOIN clean_oltp.customers c ON c.customer_id = o.customer_id
    LEFT JOIN order_seller_states oss ON oss.order_id = o.order_id
    LEFT JOIN clean_oltp.order_reviews_latest r ON r.order_id = o.order_id
    WHERE o.order_status = 'delivered'
      AND o.is_sla_valid = TRUE
    ORDER BY primary_metric DESC, o.order_id ASC
    LIMIT 5
),

-- 2. Top 5 heaviest shipped orders by total order weight (SUM of item weights)
order_weights AS (
    SELECT
        oi.order_id,
        COUNT(*) AS item_count,
        SUM(p.product_weight_g) AS total_weight_g,
        SUM(oi.freight_value) AS total_freight_brl,
        SUM(oi.price) AS total_price_brl
    FROM clean_oltp.order_items oi
    JOIN clean_oltp.products p ON p.product_id = oi.product_id
    WHERE p.product_weight_g IS NOT NULL
    GROUP BY oi.order_id
),
heaviest_orders AS (
    SELECT
        2 AS spotlight_order,
        'heaviest_orders' AS spotlight_key,
        ROW_NUMBER() OVER (
            ORDER BY ow.total_weight_g DESC, ow.total_freight_brl DESC, ow.order_id ASC
        )::integer AS rank_num,
        ow.order_id AS entity_id,
        ROUND((ow.total_weight_g / 1000.0)::numeric, 2) AS primary_metric,
        'kg' AS metric_unit,
        format(
            '%s items | Freight R$ %s | Items R$ %s | %s -> %s | Status: %s',
            ow.item_count,
            ROUND(ow.total_freight_brl, 2),
            ROUND(ow.total_price_brl, 2),
            COALESCE(oss.seller_states, '?'),
            c.customer_state,
            o.order_status
        ) AS secondary_context
    FROM order_weights ow
    JOIN clean_oltp.orders o ON o.order_id = ow.order_id
    JOIN clean_oltp.customers c ON c.customer_id = o.customer_id
    LEFT JOIN order_seller_states oss ON oss.order_id = ow.order_id
    ORDER BY ow.total_weight_g DESC, ow.total_freight_brl DESC, ow.order_id ASC
    LIMIT 5
),

-- 3. Top 5 heaviest catalog products (deterministic tie-break on product_id)
heaviest_products AS (
    SELECT
        3 AS spotlight_order,
        'heaviest_products' AS spotlight_key,
        ROW_NUMBER() OVER (
            ORDER BY p.product_weight_g DESC, p.product_id ASC
        )::integer AS rank_num,
        p.product_id AS entity_id,
        ROUND((p.product_weight_g / 1000.0)::numeric, 2) AS primary_metric,
        'kg' AS metric_unit,
        format(
            'Category: %s | Box %sx%sx%s cm | Vol. %s kg',
            p.product_category_name_english,
            COALESCE(ROUND(p.product_length_cm)::text, '?'),
            COALESCE(ROUND(p.product_height_cm)::text, '?'),
            COALESCE(ROUND(p.product_width_cm)::text, '?'),
            ROUND(
                COALESCE((p.product_length_cm * p.product_height_cm * p.product_width_cm) / 5000.0, 0)::numeric,
                1
            )
        ) AS secondary_context
    FROM clean_oltp.products p
    WHERE p.product_weight_g IS NOT NULL
    ORDER BY p.product_weight_g DESC, p.product_id ASC
    LIMIT 5
),

-- 4. Top 5 highest single-item prices (line-item grain)
highest_item_prices AS (
    SELECT
        4 AS spotlight_order,
        'highest_item_prices' AS spotlight_key,
        ROW_NUMBER() OVER (
            ORDER BY oi.price DESC, oi.freight_value DESC, oi.order_id ASC, oi.order_item_id ASC
        )::integer AS rank_num,
        oi.order_id || ' #' || oi.order_item_id AS entity_id,
        ROUND(oi.price, 2) AS primary_metric,
        'BRL' AS metric_unit,
        format(
            'Freight R$ %s | %s | Lane %s -> %s | Status: %s',
            ROUND(oi.freight_value, 2),
            p.product_category_name_english,
            s.seller_state,
            c.customer_state,
            o.order_status
        ) AS secondary_context
    FROM clean_oltp.order_items oi
    JOIN clean_oltp.products p ON p.product_id = oi.product_id
    JOIN clean_oltp.sellers s ON s.seller_id = oi.seller_id
    JOIN clean_oltp.orders o ON o.order_id = oi.order_id
    JOIN clean_oltp.customers c ON c.customer_id = o.customer_id
    ORDER BY oi.price DESC, oi.freight_value DESC, oi.order_id ASC, oi.order_item_id ASC
    LIMIT 5
),

-- 5. Top 5 worst freight_to_price_ratio line items (shipping exceeds item price by >20x)
worst_freight_to_price_ratio AS (
    SELECT
        5 AS spotlight_order,
        'worst_freight_to_price_ratio' AS spotlight_key,
        ROW_NUMBER() OVER (
            ORDER BY (oi.freight_value / oi.price) DESC, oi.freight_value DESC, oi.order_id ASC, oi.order_item_id ASC
        )::integer AS rank_num,
        oi.order_id || ' #' || oi.order_item_id AS entity_id,
        ROUND((oi.freight_value / oi.price)::numeric, 2) AS primary_metric,
        'x price' AS metric_unit,
        format(
            'Price R$ %s | Freight R$ %s | Weight %s g | %s -> %s (%s)',
            ROUND(oi.price, 2),
            ROUND(oi.freight_value, 2),
            COALESCE(ROUND(p.product_weight_g)::text, 'NULL'),
            s.seller_state,
            c.customer_state,
            p.product_category_name_english
        ) AS secondary_context
    FROM clean_oltp.order_items oi
    JOIN clean_oltp.products p ON p.product_id = oi.product_id
    JOIN clean_oltp.sellers s ON s.seller_id = oi.seller_id
    JOIN clean_oltp.orders o ON o.order_id = oi.order_id
    JOIN clean_oltp.customers c ON c.customer_id = o.customer_id
    ORDER BY (oi.freight_value / oi.price) DESC, oi.freight_value DESC, oi.order_id ASC, oi.order_item_id ASC
    LIMIT 5
)
SELECT * FROM slowest_deliveries
UNION ALL SELECT * FROM heaviest_orders
UNION ALL SELECT * FROM heaviest_products
UNION ALL SELECT * FROM highest_item_prices
UNION ALL SELECT * FROM worst_freight_to_price_ratio
ORDER BY spotlight_order, rank_num;
