-- =============================================================================
-- Stage 1 (Step 3): Systematic Pre-Data-Warehousing Dirty Data Audit (`raw_oltp`)
-- =============================================================================
-- Textbook grounding:
--   David Taniar & Wenny Rahayu (2021), *Data Warehousing and Analytics*,
--   Chapter 20.1 "Pre-Data Warehousing: Exploring Dirty Data" (Book pp. 541-552,
--   Table 20.1 Dirty Data Matrix).
--
-- How to run:
--   - Directly inside your IDE PostgreSQL extension (returns one tidy scorecard
--     table with 46 rows, one per data-quality rule), OR
--   - Via CLI: `python -m parcel_sla.stage1_audit`
--
-- Query architecture:
--   1. Helper CTEs (`typed_orders`, `order_item_totals`, `order_payment_totals`)
--      safely parse TEXT columns once so downstream checks stay readable and fast.
--   2. `audit_results` stacks 46 independent checks with `UNION ALL`, grouped into
--      the 5 Ch. 20.1 error classes:
--        Class 1: Duplication Problems       (§20.1.1, Table 20.1 Cell B)
--        Class 2: Relationship / RI Problems (§20.1.2, Table 20.1 Cell H)
--        Class 3: Inconsistent Values        (§20.1.3, Table 20.1 Cells J & K)
--        Class 4: Incorrect Values           (§20.1.4, Table 20.1 Cell M)
--        Class 5: Null Value Problems        (§20.1.5, Table 20.1 Cells Q & S)
--   3. The final SELECT sorts by error class and highest defect count first so the
--      biggest real defects jump straight to the top.
-- =============================================================================

WITH
-- -----------------------------------------------------------------------------
-- Helper CTE 1: `typed_orders`
-- Safely casts raw TEXT timestamp strings into PostgreSQL `timestamp` values
-- ONLY when the string matches strict `YYYY-MM-DD HH:MM:SS` format.
-- Why regex-guard instead of calling `::timestamp` directly?
--   If even one corrupted string existed (e.g., 'N/A' or '2018-99-99'), a bare
--   cast would crash the entire query. Guarding with `CASE WHEN ... ~ ...`
--   returns NULL for bad strings so rule `TYPE_BAD_ORDER_TIMESTAMPS` can count
--   them explicitly while valid rows continue into timestamp-ordering checks.
-- -----------------------------------------------------------------------------
typed_orders AS (
    SELECT
        order_id,
        customer_id,
        order_status,
        CASE WHEN order_purchase_timestamp ~ '^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$'
             THEN order_purchase_timestamp::timestamp END AS purchase_ts,
        CASE WHEN order_approved_at ~ '^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$'
             THEN order_approved_at::timestamp END AS approved_ts,
        CASE WHEN order_delivered_carrier_date ~ '^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$'
             THEN order_delivered_carrier_date::timestamp END AS carrier_ts,
        CASE WHEN order_delivered_customer_date ~ '^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$'
             THEN order_delivered_customer_date::timestamp END AS customer_ts,
        CASE WHEN order_estimated_delivery_date ~ '^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$'
             THEN order_estimated_delivery_date::timestamp END AS estimated_ts,
        order_purchase_timestamp,
        order_approved_at,
        order_delivered_carrier_date,
        order_delivered_customer_date,
        order_estimated_delivery_date
    FROM raw_oltp.orders
),

-- -----------------------------------------------------------------------------
-- Helper CTE 2: `order_item_totals`
-- Rolls up `raw_oltp.order_items` from line-item grain to order grain, summing
-- `price + freight_value` per `order_id`. Used in Class 3 (`INC_PAYMENT_VS_ITEMS_DIFF`)
-- to check whether total customer payments reconcile with total order item charges.
-- -----------------------------------------------------------------------------
order_item_totals AS (
    SELECT
        order_id,
        SUM(price::numeric + freight_value::numeric) AS items_total
    FROM raw_oltp.order_items
    WHERE price ~ '^-?\d+(\.\d+)?$'
      AND freight_value ~ '^-?\d+(\.\d+)?$'
    GROUP BY order_id
),

-- -----------------------------------------------------------------------------
-- Helper CTE 3: `order_payment_totals`
-- Rolls up `raw_oltp.order_payments` (which can have multiple payment rows per
-- order, e.g., credit card + voucher) to total `payment_value` per `order_id`.
-- Paired with `order_item_totals` to detect cross-table ledger mismatches.
-- -----------------------------------------------------------------------------
order_payment_totals AS (
    SELECT
        order_id,
        SUM(payment_value::numeric) AS payments_total
    FROM raw_oltp.order_payments
    WHERE payment_value ~ '^-?\d+(\.\d+)?$'
    GROUP BY order_id
),

audit_results AS (
    -- =========================================================================
    -- CLASS 1: DUPLICATION PROBLEMS (§20.1.1, Table 20.1 Cell B - Between Records)
    -- =========================================================================
    -- Because raw CSV exports carry no PRIMARY KEY constraints, we explicitly
    -- verify uniqueness using `GROUP BY <key> HAVING COUNT(*) > 1` (textbook
    -- pattern on Book p. 543). Any hidden duplicate key in a dimension or parent
    -- table causes fan-out (double-counted revenue and inflated order counts)
    -- once joined into a Star Schema.
    -- =========================================================================

    -- Check 1.1: Does `raw_oltp.orders` have any duplicate `order_id` values?
    -- `order_id` must be 1:1 with orders (grain of our future `fact_orders`).
    SELECT
        1 AS class_order,
        '1. Duplication' AS error_class,
        '20.1.1 (Cell B)' AS textbook_ref,
        'DUP_ORDERS_PK' AS rule_code,
        'raw_oltp.orders' AS table_name,
        (SELECT COUNT(*) FROM (SELECT order_id FROM raw_oltp.orders GROUP BY 1 HAVING COUNT(*) > 1) s)::bigint AS defect_count,
        'Duplicate order_id primary keys' AS description

    -- Check 1.2: Does `raw_oltp.customers` have any duplicate `customer_id` values?
    -- Note: In Olist, `customer_id` is per-order (unique PK), while `customer_unique_id`
    -- identifies a returning person across multiple orders.
    UNION ALL
    SELECT 1, '1. Duplication', '20.1.1 (Cell B)', 'DUP_CUSTOMERS_PK', 'raw_oltp.customers',
        (SELECT COUNT(*) FROM (SELECT customer_id FROM raw_oltp.customers GROUP BY 1 HAVING COUNT(*) > 1) s)::bigint,
        'Duplicate customer_id primary keys'

    -- Check 1.3: Does `raw_oltp.order_items` have duplicate `(order_id, order_item_id)` pairs?
    -- That composite key defines the atomic grain of our future `fact_order_items`.
    UNION ALL
    SELECT 1, '1. Duplication', '20.1.1 (Cell B)', 'DUP_ORDER_ITEMS_PK', 'raw_oltp.order_items',
        (SELECT COUNT(*) FROM (SELECT order_id, order_item_id FROM raw_oltp.order_items GROUP BY 1, 2 HAVING COUNT(*) > 1) s)::bigint,
        'Duplicate (order_id, order_item_id) composite keys'

    -- Check 1.4: Does `raw_oltp.order_payments` have duplicate `(order_id, payment_sequential)`?
    -- Each split payment on an order should have a unique sequence number (1, 2, 3...).
    UNION ALL
    SELECT 1, '1. Duplication', '20.1.1 (Cell B)', 'DUP_PAYMENTS_PK', 'raw_oltp.order_payments',
        (SELECT COUNT(*) FROM (SELECT order_id, payment_sequential FROM raw_oltp.order_payments GROUP BY 1, 2 HAVING COUNT(*) > 1) s)::bigint,
        'Duplicate (order_id, payment_sequential) composite keys'

    -- Check 1.5: Does `raw_oltp.products` have any duplicate `product_id` values?
    -- Required to be unique before building `dim_product`.
    UNION ALL
    SELECT 1, '1. Duplication', '20.1.1 (Cell B)', 'DUP_PRODUCTS_PK', 'raw_oltp.products',
        (SELECT COUNT(*) FROM (SELECT product_id FROM raw_oltp.products GROUP BY 1 HAVING COUNT(*) > 1) s)::bigint,
        'Duplicate product_id primary keys'

    -- Check 1.6: Does `raw_oltp.sellers` have any duplicate `seller_id` values?
    -- Required to be unique before building `dim_seller`.
    UNION ALL
    SELECT 1, '1. Duplication', '20.1.1 (Cell B)', 'DUP_SELLERS_PK', 'raw_oltp.sellers',
        (SELECT COUNT(*) FROM (SELECT seller_id FROM raw_oltp.sellers GROUP BY 1 HAVING COUNT(*) > 1) s)::bigint,
        'Duplicate seller_id primary keys'

    -- Check 1.7: Does `raw_oltp.order_reviews` reuse the same `review_id` across >1 row?
    -- In Olist, a single multi-order customer survey can produce identical `review_id`s
    -- linked to different `order_id`s — so `review_id` alone is NOT a safe primary key!
    UNION ALL
    SELECT 1, '1. Duplication', '20.1.1 (Cell B)', 'DUP_REVIEWS_ID', 'raw_oltp.order_reviews',
        (SELECT COUNT(*) FROM (SELECT review_id FROM raw_oltp.order_reviews GROUP BY 1 HAVING COUNT(*) > 1) s)::bigint,
        'review_id shared across multiple rows/orders'

    -- Check 1.8: How many `order_id`s appear more than once in `raw_oltp.order_reviews`?
    -- If an order has 2+ reviews and we join `orders LEFT JOIN order_reviews` without
    -- deduplicating to 1 review per order first, `fact_orders` rows will silently multiply!
    UNION ALL
    SELECT 1, '1. Duplication', '20.1.1 (Cell B)', 'DUP_REVIEWS_ORDER_ID', 'raw_oltp.order_reviews',
        (SELECT COUNT(*) FROM (SELECT order_id FROM raw_oltp.order_reviews GROUP BY 1 HAVING COUNT(*) > 1) s)::bigint,
        'Orders with >1 review record (many-to-one fan-out if joined naively)'

    -- Check 1.9: How many rows in `raw_oltp.geolocation` are 100% byte-for-byte duplicates
    -- across all 5 columns? Computed as `total_rows - distinct_full_rows`.
    UNION ALL
    SELECT 1, '1. Duplication', '20.1.1 (Cell B)', 'DUP_GEO_EXACT_ROWS', 'raw_oltp.geolocation',
        (SELECT COUNT(*) - COUNT(DISTINCT (geolocation_zip_code_prefix, geolocation_lat, geolocation_lng, geolocation_city, geolocation_state))
         FROM raw_oltp.geolocation)::bigint,
        'Exact duplicate rows in geolocation'

    -- Check 1.10: How many surplus rows share the same `geolocation_zip_code_prefix`?
    -- Computed as `total_rows - distinct_zip_prefixes`. Because customers/sellers only
    -- carry a 5-digit zip prefix, joining directly to raw `geolocation` explodes every
    -- customer/seller row by dozens of coordinates until we aggregate to 1 centroid per zip.
    UNION ALL
    SELECT 1, '1. Duplication', '20.1.1 (Cell B)', 'DUP_GEO_ZIP_EXTRA_ROWS', 'raw_oltp.geolocation',
        (SELECT COUNT(*) - COUNT(DISTINCT geolocation_zip_code_prefix) FROM raw_oltp.geolocation)::bigint,
        'Extra rows per zip_code_prefix (fan-out trap on zip joins)'

    -- =========================================================================
    -- CLASS 2: RELATIONSHIP / RI PROBLEMS (§20.1.2, Table 20.1 Cell H - Between Tables)
    -- =========================================================================
    -- Without enforced FOREIGN KEY constraints, child tables can contain orphan
    -- keys that point nowhere in parent tables. Each check uses a SQL anti-join
    -- (`LEFT JOIN parent ON child.fk = parent.pk WHERE parent.pk IS NULL`), which
    -- is safer and faster in PostgreSQL than `NOT IN` (since `NOT IN` breaks on NULLs).
    -- =========================================================================

    -- Check 2.1: Orphan `orders.customer_id` — orders whose customer does not exist
    -- in `raw_oltp.customers`. Would break `fact_orders -> dim_customer`.
    UNION ALL
    SELECT 2, '2. Relationship (RI)', '20.1.2 (Cell H)', 'RI_ORDERS_MISSING_CUSTOMER', 'raw_oltp.orders',
        (SELECT COUNT(*) FROM raw_oltp.orders o
         LEFT JOIN raw_oltp.customers c ON c.customer_id = o.customer_id
         WHERE c.customer_id IS NULL)::bigint,
        'orders.customer_id missing in customers'

    -- Check 2.2: Orphan `order_items.order_id` — line items pointing to a non-existent
    -- order header in `raw_oltp.orders`.
    UNION ALL
    SELECT 2, '2. Relationship (RI)', '20.1.2 (Cell H)', 'RI_ITEMS_MISSING_ORDER', 'raw_oltp.order_items',
        (SELECT COUNT(*) FROM raw_oltp.order_items oi
         LEFT JOIN raw_oltp.orders o ON o.order_id = oi.order_id
         WHERE o.order_id IS NULL)::bigint,
        'order_items.order_id missing in orders'

    -- Check 2.3: Orphan `order_items.product_id` — line items referencing a `product_id`
    -- absent from `raw_oltp.products`. Would create orphan FKs in `fact_order_items`.
    UNION ALL
    SELECT 2, '2. Relationship (RI)', '20.1.2 (Cell H)', 'RI_ITEMS_MISSING_PRODUCT', 'raw_oltp.order_items',
        (SELECT COUNT(*) FROM raw_oltp.order_items oi
         LEFT JOIN raw_oltp.products p ON p.product_id = oi.product_id
         WHERE p.product_id IS NULL)::bigint,
        'order_items.product_id missing in products'

    -- Check 2.4: Orphan `order_items.seller_id` — line items referencing a `seller_id`
    -- absent from `raw_oltp.sellers`.
    UNION ALL
    SELECT 2, '2. Relationship (RI)', '20.1.2 (Cell H)', 'RI_ITEMS_MISSING_SELLER', 'raw_oltp.order_items',
        (SELECT COUNT(*) FROM raw_oltp.order_items oi
         LEFT JOIN raw_oltp.sellers s ON s.seller_id = oi.seller_id
         WHERE s.seller_id IS NULL)::bigint,
        'order_items.seller_id missing in sellers'

    -- Check 2.5: Reverse cardinality check — order headers in `raw_oltp.orders` that
    -- have ZERO matching line items in `raw_oltp.order_items` (typically unavailable or
    -- canceled orders). Explains why `COUNT(DISTINCT order_id)` differs between
    -- `fact_orders` and `fact_order_items` in Stage 4!
    UNION ALL
    SELECT 2, '2. Relationship (RI)', '20.1.2 (Cell H)', 'RI_ORDERS_WITHOUT_ITEMS', 'raw_oltp.orders',
        (SELECT COUNT(*) FROM raw_oltp.orders o
         LEFT JOIN (SELECT DISTINCT order_id FROM raw_oltp.order_items) oi ON oi.order_id = o.order_id
         WHERE oi.order_id IS NULL)::bigint,
        'Orders with zero line items in order_items'

    -- Check 2.6: Reverse cardinality check — order headers in `raw_oltp.orders` that
    -- have ZERO rows in `raw_oltp.order_payments`. Important to know before building
    -- our Stage 3 payment Bridge Table (`INNER JOIN` would silently drop this order!).
    UNION ALL
    SELECT 2, '2. Relationship (RI)', '20.1.2 (Cell H)', 'RI_ORDERS_WITHOUT_PAYMENTS', 'raw_oltp.orders',
        (SELECT COUNT(*) FROM raw_oltp.orders o
         LEFT JOIN (SELECT DISTINCT order_id FROM raw_oltp.order_payments) op ON op.order_id = o.order_id
         WHERE op.order_id IS NULL)::bigint,
        'Orders with zero payment records in order_payments'

    -- Check 2.7: Unmapped lookup keys — products that have a non-null Portuguese
    -- `product_category_name` which is missing from `raw_oltp.product_category_translation`.
    -- Without an explicit fallback mapping, an INNER JOIN drops these products or a
    -- LEFT JOIN leaves their English category NULL.
    UNION ALL
    SELECT 2, '2. Relationship (RI)', '20.1.2 (Cell H)', 'RI_PRODUCTS_UNMAPPED_CAT', 'raw_oltp.products',
        (SELECT COUNT(*) FROM raw_oltp.products p
         LEFT JOIN raw_oltp.product_category_translation t
           ON t.product_category_name = p.product_category_name
         WHERE p.product_category_name IS NOT NULL
           AND t.product_category_name IS NULL)::bigint,
        'Products with non-null Portuguese category missing English translation'

    -- Check 2.8: Unmatched customer zip codes — customers whose 5-digit zip prefix
    -- does not appear in `raw_oltp.geolocation`. Means `dim_geography` must be seeded
    -- from customers + sellers as well as geolocation (with NULL lat/lng fallback),
    -- never INNER JOINed solely to geolocation.
    UNION ALL
    SELECT 2, '2. Relationship (RI)', '20.1.2 (Cell H)', 'RI_CUSTOMERS_ZIP_NO_GEO', 'raw_oltp.customers',
        (SELECT COUNT(*) FROM raw_oltp.customers c
         LEFT JOIN (SELECT DISTINCT geolocation_zip_code_prefix FROM raw_oltp.geolocation) g
           ON g.geolocation_zip_code_prefix = c.customer_zip_code_prefix
         WHERE g.geolocation_zip_code_prefix IS NULL)::bigint,
        'Customer zip prefixes missing from geolocation reference table'

    -- Check 2.9: Unmatched seller zip codes — sellers whose 5-digit zip prefix does
    -- not appear in `raw_oltp.geolocation` (same `dim_geography` coverage check).
    UNION ALL
    SELECT 2, '2. Relationship (RI)', '20.1.2 (Cell H)', 'RI_SELLERS_ZIP_NO_GEO', 'raw_oltp.sellers',
        (SELECT COUNT(*) FROM raw_oltp.sellers s
         LEFT JOIN (SELECT DISTINCT geolocation_zip_code_prefix FROM raw_oltp.geolocation) g
           ON g.geolocation_zip_code_prefix = s.seller_zip_code_prefix
         WHERE g.geolocation_zip_code_prefix IS NULL)::bigint,
        'Seller zip prefixes missing from geolocation reference table'

    -- =========================================================================
    -- CLASS 3: INCONSISTENT VALUES (§20.1.3, Table 20.1 Cells J & K)
    -- =========================================================================
    -- Two flavors:
    --   - Cell K (Between Attributes): Two columns in the same record/order contradict
    --     each other (textbook example: `heartrate_min > heartrate_max`, Book p. 550).
    --     In logistics, an order's lifecycle MUST flow monotonically:
    --     purchase_ts <= approved_ts <= carrier_ts <= customer_ts.
    --   - Cell J (Between Records): Different spelling, accents, or coding conventions
    --     for the same real-world entity (e.g., `são paulo` vs `sao paulo`, or one zip
    --     mapped to two states). Splits `GROUP BY city` counts across duplicate labels!
    -- =========================================================================

    -- Check 3.1 (Cell K): Customer delivery timestamp earlier than carrier handoff!
    -- Produces negative carrier transit durations (`customer_ts - carrier_ts < 0`).
    UNION ALL
    SELECT 3, '3. Inconsistent', '20.1.3.2 (Cell K)', 'INC_DELIVERED_BEFORE_CARRIER', 'raw_oltp.orders',
        (SELECT COUNT(*) FROM typed_orders
         WHERE customer_ts IS NOT NULL AND carrier_ts IS NOT NULL
           AND customer_ts < carrier_ts)::bigint,
        'order_delivered_customer_date < order_delivered_carrier_date'

    -- Check 3.2 (Cell K): Carrier handoff recorded BEFORE payment approval!
    -- Produces negative seller handling time (`carrier_ts - approved_ts < 0`).
    UNION ALL
    SELECT 3, '3. Inconsistent', '20.1.3.2 (Cell K)', 'INC_CARRIER_BEFORE_APPROVED', 'raw_oltp.orders',
        (SELECT COUNT(*) FROM typed_orders
         WHERE carrier_ts IS NOT NULL AND approved_ts IS NOT NULL
           AND carrier_ts < approved_ts)::bigint,
        'order_delivered_carrier_date < order_approved_at'

    -- Check 3.3 (Cell K): Carrier handoff recorded BEFORE the customer even placed
    -- the order (`carrier_ts < purchase_ts`)! Physically impossible clock/ETL glitch.
    UNION ALL
    SELECT 3, '3. Inconsistent', '20.1.3.2 (Cell K)', 'INC_CARRIER_BEFORE_PURCHASE', 'raw_oltp.orders',
        (SELECT COUNT(*) FROM typed_orders
         WHERE carrier_ts IS NOT NULL AND purchase_ts IS NOT NULL
           AND carrier_ts < purchase_ts)::bigint,
        'order_delivered_carrier_date < order_purchase_timestamp'

    -- Check 3.4 (Cell K): Payment approved BEFORE order purchase timestamp.
    UNION ALL
    SELECT 3, '3. Inconsistent', '20.1.3.2 (Cell K)', 'INC_APPROVED_BEFORE_PURCHASE', 'raw_oltp.orders',
        (SELECT COUNT(*) FROM typed_orders
         WHERE approved_ts IS NOT NULL AND purchase_ts IS NOT NULL
           AND approved_ts < purchase_ts)::bigint,
        'order_approved_at < order_purchase_timestamp'

    -- Check 3.5 (Cell K): Customer delivery recorded BEFORE order purchase timestamp.
    UNION ALL
    SELECT 3, '3. Inconsistent', '20.1.3.2 (Cell K)', 'INC_DELIVERED_BEFORE_PURCHASE', 'raw_oltp.orders',
        (SELECT COUNT(*) FROM typed_orders
         WHERE customer_ts IS NOT NULL AND purchase_ts IS NOT NULL
           AND customer_ts < purchase_ts)::bigint,
        'order_delivered_customer_date < order_purchase_timestamp'

    -- Check 3.6 (Cell K — cross-table ledger consistency): Orders where the sum of all
    -- payment installments (`SUM(payment_value)`) disagrees with total line-item charges
    -- (`SUM(price + freight_value)`) by more than 0.05 BRL (beyond rounding noise).
    -- Flags potential vouchers, discounts, or partial refunds that finance must trace.
    UNION ALL
    SELECT 3, '3. Inconsistent', '20.1.3.2 (Cell K)', 'INC_PAYMENT_VS_ITEMS_DIFF', 'raw_oltp.order_payments',
        (SELECT COUNT(*) FROM order_item_totals i
         JOIN order_payment_totals p ON p.order_id = i.order_id
         WHERE ABS(p.payments_total - i.items_total) > 0.05)::bigint,
        'Orders where SUM(payment_value) differs from SUM(price + freight) by > 0.05'

    -- Check 3.7 (Cell J): Geolocation city names containing non-ASCII diacritics or
    -- punctuation (`[^a-z0-9 '-]`), e.g., `são paulo` vs `sao paulo`. Without ASCII
    -- normalization, OLAP rollups by city fragment one city into two separate bars.
    UNION ALL
    SELECT 3, '3. Inconsistent', '20.1.3.1 (Cell J)', 'INC_GEO_CITY_NON_ASCII', 'raw_oltp.geolocation',
        (SELECT COUNT(*) FROM raw_oltp.geolocation
         WHERE geolocation_city ~ '[^a-z0-9 ''-]')::bigint,
        'Geolocation city names with diacritics/symbols (e.g. sao paulo vs accented)'

    -- Check 3.8 (Cell J): Zip prefixes associated with MORE than one Brazilian state
    -- (`HAVING COUNT(DISTINCT geolocation_state) > 1`), e.g., `04011` mapped to both
    -- `AC` and `SP`. Must be resolved (e.g., modal state) to maintain a strict
    -- `zip -> city -> state` hierarchy in Stage 2 (`dim_geography`).
    UNION ALL
    SELECT 3, '3. Inconsistent', '20.1.3.1 (Cell J)', 'INC_GEO_ZIP_MULTI_STATE', 'raw_oltp.geolocation',
        (SELECT COUNT(*) FROM (
            SELECT geolocation_zip_code_prefix
            FROM raw_oltp.geolocation
            GROUP BY 1
            HAVING COUNT(DISTINCT geolocation_state) > 1
         ) s)::bigint,
        'Zip prefixes mapped to >1 Brazilian state in geolocation'

    -- Check 3.9 (Cell J): Seller city names containing non-standard punctuation,
    -- slashes, commas, email addresses, or pure digits (e.g., `sao paulo / sao paulo`,
    -- `vendas@creditparts.com.br`).
    UNION ALL
    SELECT 3, '3. Inconsistent', '20.1.3.1 (Cell J)', 'INC_SELLER_CITY_MESSY', 'raw_oltp.sellers',
        (SELECT COUNT(*) FROM raw_oltp.sellers
         WHERE seller_city ~ '[^a-z ''-]' OR seller_city ~ '[/,@]' OR seller_city ~ '^\d+$')::bigint,
        'Seller cities with slashes, digits, commas, or non-standard coding'

    -- =========================================================================
    -- CLASS 4: INCORRECT VALUES (§20.1.4, Table 20.1 Cell M - Attribute Level)
    -- =========================================================================
    -- Single-attribute violations: invalid data types (strings that fail casting),
    -- malformed formats, out-of-domain numeric ranges, or impossible physical values.
    -- =========================================================================

    -- Check 4.1 (Data type validity): Any non-null order timestamp string that failed
    -- our strict `YYYY-MM-DD HH:MM:SS` regex in `typed_orders`.
    UNION ALL
    SELECT 4, '4. Incorrect', '20.1.4.1 (Cell M)', 'TYPE_BAD_ORDER_TIMESTAMPS', 'raw_oltp.orders',
        (SELECT COUNT(*) FROM typed_orders
         WHERE (order_purchase_timestamp IS NOT NULL AND purchase_ts IS NULL)
            OR (order_approved_at IS NOT NULL AND approved_ts IS NULL)
            OR (order_delivered_carrier_date IS NOT NULL AND carrier_ts IS NULL)
            OR (order_delivered_customer_date IS NOT NULL AND customer_ts IS NULL)
            OR (order_estimated_delivery_date IS NOT NULL AND estimated_ts IS NULL))::bigint,
        'Malformed non-null timestamp strings in orders'

    -- Check 4.2 (Format validity): Any geolocation zip prefix that is not exactly
    -- 5 numeric digits (`^\d{5}$`) — catches truncated leading zeros or text garbage.
    UNION ALL
    SELECT 4, '4. Incorrect', '20.1.4.1 (Cell M)', 'TYPE_BAD_ZIP_FORMAT', 'raw_oltp.geolocation',
        (SELECT COUNT(*) FROM raw_oltp.geolocation
         WHERE geolocation_zip_code_prefix !~ '^\d{5}$')::bigint,
        'Zip prefixes not matching exact 5-digit pattern'

    -- Check 4.3 (Domain range — geographic bounds): Coordinates falling outside
    -- Brazil's bounding box (lat -34..6, lng -75..-34). Catches geocoder mistakes
    -- where Brazilian town names matched cities in Portugal, Italy, or the Atlantic;
    -- left uncleaned, these corrupt zip centroids and Haversine lane distances.
    UNION ALL
    SELECT 4, '4. Incorrect', '20.1.4.1 (Cell M)', 'RANGE_GEO_OUTSIDE_BRAZIL', 'raw_oltp.geolocation',
        (SELECT COUNT(*) FROM raw_oltp.geolocation
         WHERE geolocation_lat::double precision NOT BETWEEN -34.0 AND 6.0
            OR geolocation_lng::double precision NOT BETWEEN -75.0 AND -34.0)::bigint,
        'Geolocation coordinates outside Brazil bounding box'

    -- Check 4.4 (Domain range — sentinel zero weight): Physical e-commerce products
    -- recorded with `product_weight_g <= 0`. Acts as a sentinel zero masking NULL,
    -- which drags down `AVG(product_weight_g)` if not converted to NULL (§20.1.5.1).
    UNION ALL
    SELECT 4, '4. Incorrect', '20.1.4.1 (Cell M)', 'RANGE_PRODUCT_WEIGHT_ZERO', 'raw_oltp.products',
        (SELECT COUNT(*) FROM raw_oltp.products
         WHERE product_weight_g IS NOT NULL AND product_weight_g::numeric <= 0)::bigint,
        'Products with product_weight_g <= 0 (physically impossible / sentinel 0)'

    -- Check 4.5 (Domain range — physical dimensions): Products with length, height,
    -- or width <= 0 cm. Would produce zero/negative volumetric weight (`L*W*H / 5000`).
    UNION ALL
    SELECT 4, '4. Incorrect', '20.1.4.1 (Cell M)', 'RANGE_PRODUCT_DIMS_NONPOS', 'raw_oltp.products',
        (SELECT COUNT(*) FROM raw_oltp.products
         WHERE (product_length_cm IS NOT NULL AND product_length_cm::numeric <= 0)
            OR (product_height_cm IS NOT NULL AND product_height_cm::numeric <= 0)
            OR (product_width_cm IS NOT NULL AND product_width_cm::numeric <= 0))::bigint,
        'Products with non-positive length, height, or width'

    -- Check 4.6 (Domain range — item price): Line items with non-positive price (<= 0).
    UNION ALL
    SELECT 4, '4. Incorrect', '20.1.4.1 (Cell M)', 'RANGE_ITEM_PRICE_NONPOS', 'raw_oltp.order_items',
        (SELECT COUNT(*) FROM raw_oltp.order_items
         WHERE price::numeric <= 0)::bigint,
        'Order items with price <= 0'

    -- Check 4.7 (Domain range — freight): Line items with negative shipping freight (< 0).
    -- Note: `freight_value = 0` is valid (free shipping), so we only flag `< 0`.
    UNION ALL
    SELECT 4, '4. Incorrect', '20.1.4.1 (Cell M)', 'RANGE_ITEM_FREIGHT_NEG', 'raw_oltp.order_items',
        (SELECT COUNT(*) FROM raw_oltp.order_items
         WHERE freight_value::numeric < 0)::bigint,
        'Order items with negative freight_value'

    -- Check 4.8 (Domain range — payment amount): Payment rows with `payment_value <= 0`
    -- (often paired with `not_defined` or canceled voucher entries).
    UNION ALL
    SELECT 4, '4. Incorrect', '20.1.4.1 (Cell M)', 'RANGE_PAYMENT_VALUE_ZERO', 'raw_oltp.order_payments',
        (SELECT COUNT(*) FROM raw_oltp.order_payments
         WHERE payment_value::numeric <= 0)::bigint,
        'Payments with payment_value <= 0'

    -- Check 4.9 (Domain range — installments): Payment rows with `payment_installments <= 0`.
    -- Any completed payment requires at least 1 installment; 0 breaks installment-tier
    -- bucketing in Stage 2's `dim_payment_junk`.
    UNION ALL
    SELECT 4, '4. Incorrect', '20.1.4.1 (Cell M)', 'RANGE_PAYMENT_INST_ZERO', 'raw_oltp.order_payments',
        (SELECT COUNT(*) FROM raw_oltp.order_payments
         WHERE payment_installments::integer <= 0)::bigint,
        'Payments with payment_installments <= 0'

    -- Check 4.10 (Invalid category/enum): Payment rows labeled `not_defined`.
    UNION ALL
    SELECT 4, '4. Incorrect', '20.1.4.1 (Cell M)', 'RANGE_PAYMENT_NOT_DEFINED', 'raw_oltp.order_payments',
        (SELECT COUNT(*) FROM raw_oltp.order_payments
         WHERE payment_type = 'not_defined')::bigint,
        'Payments with payment_type = ''not_defined'''

    -- Check 4.11 (Invalid enum/range): Review scores outside the valid 1-to-5 star scale.
    UNION ALL
    SELECT 4, '4. Incorrect', '20.1.4.1 (Cell M)', 'RANGE_REVIEW_SCORE_INVALID', 'raw_oltp.order_reviews',
        (SELECT COUNT(*) FROM raw_oltp.order_reviews
         WHERE review_score NOT IN ('1', '2', '3', '4', '5'))::bigint,
        'Reviews with review_score outside 1..5'

    -- =========================================================================
    -- CLASS 5: NULL VALUE PROBLEMS (§20.1.5, Table 20.1 Cells Q & S)
    -- =========================================================================
    -- Two flavors:
    --   - Cell S (Between Attributes — Conditional Nulls): Whether a column is NULL
    --     or NOT NULL contradicts another column's value (e.g., `order_status =
    --     'delivered'` MUST have a delivery date, while `'canceled'` should not).
    --   - Cell Q (Attribute Level — Missing Required Attributes & Sentinels): NULLs
    --     in analytical columns or blank strings (`''` / `'   '`) masquerading as
    --     non-null values.
    -- =========================================================================

    -- Check 5.1 (Cell S): Orders marked `delivered` whose `order_delivered_customer_date`
    -- is NULL. Cannot compute actual delivery duration or SLA breach (`actual > estimated`)!
    UNION ALL
    SELECT 5, '5. Null Values', '20.1.5.3 (Cell S)', 'NULL_DELIVERED_NO_CUST_TS', 'raw_oltp.orders',
        (SELECT COUNT(*) FROM raw_oltp.orders
         WHERE order_status = 'delivered' AND order_delivered_customer_date IS NULL)::bigint,
        'Delivered orders missing order_delivered_customer_date'

    -- Check 5.2 (Cell S): Orders marked `delivered` whose `order_delivered_carrier_date`
    -- is NULL. Cannot split total lead time into seller-handling vs. carrier-transit legs.
    UNION ALL
    SELECT 5, '5. Null Values', '20.1.5.3 (Cell S)', 'NULL_DELIVERED_NO_CARRIER', 'raw_oltp.orders',
        (SELECT COUNT(*) FROM raw_oltp.orders
         WHERE order_status = 'delivered' AND order_delivered_carrier_date IS NULL)::bigint,
        'Delivered orders missing order_delivered_carrier_date'

    -- Check 5.3 (Cell S): Orders marked `delivered` whose `order_approved_at` is NULL.
    -- Cannot measure payment-approval delay or post-approval dispatch SLA.
    UNION ALL
    SELECT 5, '5. Null Values', '20.1.5.3 (Cell S)', 'NULL_DELIVERED_NO_APPROVED', 'raw_oltp.orders',
        (SELECT COUNT(*) FROM raw_oltp.orders
         WHERE order_status = 'delivered' AND order_approved_at IS NULL)::bigint,
        'Delivered orders missing order_approved_at'

    -- Check 5.4 (Cell S): Converse status/timestamp conflict — orders NOT marked
    -- `delivered` (specifically `canceled`) that STILL have a customer delivery date!
    UNION ALL
    SELECT 5, '5. Null Values', '20.1.5.3 (Cell S)', 'NULL_NON_DELIVERED_HAS_TS', 'raw_oltp.orders',
        (SELECT COUNT(*) FROM raw_oltp.orders
         WHERE order_status <> 'delivered' AND order_delivered_customer_date IS NOT NULL)::bigint,
        'Non-delivered orders (e.g. canceled) that still have a customer delivery timestamp'

    -- Check 5.5 (Cell Q): Products missing `product_category_name` (NULL or whitespace).
    -- Needs an explicit `'unknown'` member in `dim_product` so revenue doesn't vanish
    -- under category `GROUP BY` or `ROLLUP` queries.
    UNION ALL
    SELECT 5, '5. Null Values', '20.1.5.1 (Cell Q)', 'NULL_PRODUCT_CATEGORY', 'raw_oltp.products',
        (SELECT COUNT(*) FROM raw_oltp.products
         WHERE product_category_name IS NULL OR btrim(product_category_name) = '')::bigint,
        'Products missing product_category_name'

    -- Check 5.6 (Cell Q): Products missing physical weight or any box dimension
    -- (`length`, `height`, `width`). Must stay NULL (never imputed to 0) in `clean_oltp`.
    UNION ALL
    SELECT 5, '5. Null Values', '20.1.5.1 (Cell Q)', 'NULL_PRODUCT_WEIGHT_DIMS', 'raw_oltp.products',
        (SELECT COUNT(*) FROM raw_oltp.products
         WHERE product_weight_g IS NULL
            OR product_length_cm IS NULL
            OR product_height_cm IS NULL
            OR product_width_cm IS NULL)::bigint,
        'Products missing physical weight or dimensions'

    -- Check 5.7 (Cell Q — empty-string sentinel): Review titles or messages stored as
    -- blank/whitespace strings (`''` or `'   '`) instead of SQL `NULL`. Left uncleaned,
    -- `COUNT(review_comment_message)` overcounts blank comments as real customer feedback.
    UNION ALL
    SELECT 5, '5. Null Values', '20.1.5.1 (Cell Q)', 'NULL_EMPTY_STR_IN_REVIEWS', 'raw_oltp.order_reviews',
        (SELECT COUNT(*) FROM raw_oltp.order_reviews
         WHERE (review_comment_title IS NOT NULL AND btrim(review_comment_title) = '')
            OR (review_comment_message IS NOT NULL AND btrim(review_comment_message) = ''))::bigint,
        'Review comments stored as blank/whitespace strings instead of NULL'
)
-- Final scorecard ordered by Ch. 20.1 class (1 -> 5), then largest defect counts first
SELECT
    error_class,
    textbook_ref,
    rule_code,
    table_name,
    defect_count,
    description
FROM audit_results
ORDER BY class_order, defect_count DESC, rule_code;
