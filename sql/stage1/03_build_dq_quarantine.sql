-- =============================================================================
-- Stage 1 (Step 4a): Audit & Quarantine Schema (`dq`)
-- =============================================================================
-- Textbook grounding:
--   David Taniar & Wenny Rahayu (2021), *Data Warehousing and Analytics*,
--   Ch. 20.1 "Pre-Data Warehousing: Exploring Dirty Data" (Book pp. 541-552).
--
-- Purpose:
--   Instead of silently deleting dirty records from `raw_oltp` (which breaks
--   finance reconciliation and erases traceability), every triggered data-quality
--   rule from `02_audit_dirty_data.sql` is explicitly logged here with:
--     - the exact offending entity (`table_name`, `record_key`),
--     - its Taniar & Rahayu (2021) Ch. 20.1 classification (`error_class`, `textbook_ref`, `rule_code`),
--     - the explicit governance disposition (`action_taken`), and
--     - machine-readable evidence (`detail_json`) so any defect can be inspected
--       directly in PostgreSQL without re-joining raw tables.
--
-- Governance dispositions (`action_taken`):
--   - 'quarantined_from_sla'     : Keep order for finance totals, but set
--                                  `is_sla_valid = FALSE` in `clean_oltp.orders`
--                                  so broken timestamps never corrupt SLA math.
--   - 'dropped_invalid_coord'    : Exclude out-of-Brazil lat/lng before computing
--                                  zip-prefix centroids in `clean_oltp.geolocation_zip`.
--   - 'standardized'             : Repaired, normalized, mapped, deduplicated, or
--                                  converted from sentinel zero/blank to SQL NULL.
--   - 'flagged_keep_for_finance' : Retained in `clean_oltp` for completeness and
--                                  ledger traceability with an explicit audit trail.
--
-- Bulk-grain note:
--   High-volume reference-table normalization rules on `raw_oltp.geolocation`
--   (981k extra zip rows, 261k exact dupes, 73k accented city rows) are logged as
--   1 bulk audit row each with `affected_rows = <exact count>` so `dq.quarantine`
--   stays compact (~5k rows) and immediately browsable while `dq.audit_summary`
--   reconciles 100% identically with `02_audit_dirty_data.sql`.
-- =============================================================================

CREATE SCHEMA IF NOT EXISTS dq;

-- -----------------------------------------------------------------------------
-- Table 1: `dq.quarantine` — Granular defect ledger with JSONB evidence
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dq.quarantine (
    quarantine_id BIGSERIAL PRIMARY KEY,
    table_name TEXT NOT NULL,
    record_key TEXT NOT NULL,
    error_class TEXT NOT NULL,
    textbook_ref TEXT NOT NULL,
    rule_code TEXT NOT NULL,
    action_taken TEXT NOT NULL CHECK (
        action_taken IN (
            'quarantined_from_sla',
            'dropped_invalid_coord',
            'standardized',
            'flagged_keep_for_finance'
        )
    ),
    affected_rows BIGINT NOT NULL DEFAULT 1 CHECK (affected_rows > 0),
    detail_json JSONB NOT NULL,
    detected_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_dq_quarantine_rule_code
    ON dq.quarantine (rule_code);

CREATE INDEX IF NOT EXISTS idx_dq_quarantine_table_record
    ON dq.quarantine (table_name, record_key);

CREATE INDEX IF NOT EXISTS idx_dq_quarantine_action
    ON dq.quarantine (action_taken);

-- -----------------------------------------------------------------------------
-- Table 2: `dq.audit_summary` — Rollup scorecard per rule for reporting & BI
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dq.audit_summary (
    error_class TEXT NOT NULL,
    textbook_ref TEXT NOT NULL,
    rule_code TEXT PRIMARY KEY,
    table_name TEXT NOT NULL,
    action_taken TEXT NOT NULL,
    quarantine_entries BIGINT NOT NULL,
    total_affected_rows BIGINT NOT NULL,
    last_run_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Make re-runs 100% idempotent (clear previous snapshot before repopulating)
TRUNCATE TABLE dq.quarantine RESTART IDENTITY;
TRUNCATE TABLE dq.audit_summary;

-- =============================================================================
-- POPULATE CLASS 1: DUPLICATION PROBLEMS (§20.1.1, Cell B)
-- =============================================================================

-- 1.1 Bulk reference-table rule: extra rows sharing a 5-digit geolocation zip prefix
INSERT INTO dq.quarantine (
    table_name, record_key, error_class, textbook_ref, rule_code,
    action_taken, affected_rows, detail_json
)
SELECT
    'raw_oltp.geolocation',
    'BULK:raw_oltp.geolocation:zip_fanout',
    '1. Duplication',
    '20.1.1 (Cell B)',
    'DUP_GEO_ZIP_EXTRA_ROWS',
    'standardized',
    COUNT(*) - COUNT(DISTINCT geolocation_zip_code_prefix),
    jsonb_build_object(
        'total_raw_rows', COUNT(*),
        'distinct_zip_prefixes', COUNT(DISTINCT geolocation_zip_code_prefix),
        'resolution', 'Collapsed to 1 median lat/lng centroid per zip prefix in clean_oltp.geolocation_zip'
    )
FROM raw_oltp.geolocation
HAVING COUNT(*) - COUNT(DISTINCT geolocation_zip_code_prefix) > 0;

-- 1.2 Bulk reference-table rule: 100% exact duplicate geolocation rows
INSERT INTO dq.quarantine (
    table_name, record_key, error_class, textbook_ref, rule_code,
    action_taken, affected_rows, detail_json
)
SELECT
    'raw_oltp.geolocation',
    'BULK:raw_oltp.geolocation:exact_dupes',
    '1. Duplication',
    '20.1.1 (Cell B)',
    'DUP_GEO_EXACT_ROWS',
    'standardized',
    COUNT(*) - COUNT(DISTINCT (
        geolocation_zip_code_prefix, geolocation_lat, geolocation_lng,
        geolocation_city, geolocation_state
    )),
    jsonb_build_object(
        'total_raw_rows', COUNT(*),
        'distinct_full_rows', COUNT(DISTINCT (
            geolocation_zip_code_prefix, geolocation_lat, geolocation_lng,
            geolocation_city, geolocation_state
        )),
        'resolution', 'Deduplicated prior to zip-prefix centroid aggregation'
    )
FROM raw_oltp.geolocation
HAVING COUNT(*) - COUNT(DISTINCT (
    geolocation_zip_code_prefix, geolocation_lat, geolocation_lng,
    geolocation_city, geolocation_state
)) > 0;

-- 1.3 Row-level: `review_id` reused across multiple rows/orders (cannot be solo PK)
INSERT INTO dq.quarantine (
    table_name, record_key, error_class, textbook_ref, rule_code,
    action_taken, affected_rows, detail_json
)
SELECT
    'raw_oltp.order_reviews',
    review_id,
    '1. Duplication',
    '20.1.1 (Cell B)',
    'DUP_REVIEWS_ID',
    'standardized',
    1,
    jsonb_build_object(
        'row_count', COUNT(*),
        'distinct_orders', COUNT(DISTINCT order_id),
        'order_ids', jsonb_agg(order_id ORDER BY order_id)
    )
FROM raw_oltp.order_reviews
GROUP BY review_id
HAVING COUNT(*) > 1;

-- 1.4 Row-level: orders having >1 review record (fan-out trap on order joins)
INSERT INTO dq.quarantine (
    table_name, record_key, error_class, textbook_ref, rule_code,
    action_taken, affected_rows, detail_json
)
SELECT
    'raw_oltp.order_reviews',
    order_id,
    '1. Duplication',
    '20.1.1 (Cell B)',
    'DUP_REVIEWS_ORDER_ID',
    'standardized',
    1,
    jsonb_build_object(
        'review_count', COUNT(*),
        'review_ids', jsonb_agg(review_id ORDER BY review_creation_date, review_id),
        'scores', jsonb_agg(review_score ORDER BY review_creation_date, review_id),
        'resolution', 'Keep latest review per order_id in clean_oltp.order_reviews_latest'
    )
FROM raw_oltp.order_reviews
GROUP BY order_id
HAVING COUNT(*) > 1;

-- =============================================================================
-- POPULATE CLASS 2: RELATIONSHIP / RI PROBLEMS (§20.1.2, Cell H)
-- =============================================================================

-- 2.1 Orders with zero line items in `raw_oltp.order_items`
INSERT INTO dq.quarantine (
    table_name, record_key, error_class, textbook_ref, rule_code,
    action_taken, affected_rows, detail_json
)
SELECT
    'raw_oltp.orders',
    o.order_id,
    '2. Relationship (RI)',
    '20.1.2 (Cell H)',
    'RI_ORDERS_WITHOUT_ITEMS',
    'flagged_keep_for_finance',
    1,
    jsonb_build_object(
        'order_status', o.order_status,
        'order_purchase_timestamp', o.order_purchase_timestamp
    )
FROM raw_oltp.orders o
LEFT JOIN (SELECT DISTINCT order_id FROM raw_oltp.order_items) oi
  ON oi.order_id = o.order_id
WHERE oi.order_id IS NULL;

-- 2.2 Orders with zero payment records in `raw_oltp.order_payments`
INSERT INTO dq.quarantine (
    table_name, record_key, error_class, textbook_ref, rule_code,
    action_taken, affected_rows, detail_json
)
SELECT
    'raw_oltp.orders',
    o.order_id,
    '2. Relationship (RI)',
    '20.1.2 (Cell H)',
    'RI_ORDERS_WITHOUT_PAYMENTS',
    'flagged_keep_for_finance',
    1,
    jsonb_build_object(
        'order_status', o.order_status,
        'order_purchase_timestamp', o.order_purchase_timestamp
    )
FROM raw_oltp.orders o
LEFT JOIN (SELECT DISTINCT order_id FROM raw_oltp.order_payments) op
  ON op.order_id = o.order_id
WHERE op.order_id IS NULL;

-- 2.3 Products whose non-null Portuguese category lacks an English translation
INSERT INTO dq.quarantine (
    table_name, record_key, error_class, textbook_ref, rule_code,
    action_taken, affected_rows, detail_json
)
SELECT
    'raw_oltp.products',
    p.product_id,
    '2. Relationship (RI)',
    '20.1.2 (Cell H)',
    'RI_PRODUCTS_UNMAPPED_CAT',
    'standardized',
    1,
    jsonb_build_object(
        'product_category_name', p.product_category_name,
        'mapped_english', CASE p.product_category_name
            WHEN 'pc_gamer' THEN 'pc_gamer'
            WHEN 'portateis_cozinha_e_preparadores_de_alimentos' THEN 'small_kitchen_appliances'
            ELSE p.product_category_name
        END
    )
FROM raw_oltp.products p
LEFT JOIN raw_oltp.product_category_translation t
  ON t.product_category_name = p.product_category_name
WHERE p.product_category_name IS NOT NULL
  AND t.product_category_name IS NULL;

-- 2.4 Customers whose 5-digit zip prefix is absent from `raw_oltp.geolocation`
INSERT INTO dq.quarantine (
    table_name, record_key, error_class, textbook_ref, rule_code,
    action_taken, affected_rows, detail_json
)
SELECT
    'raw_oltp.customers',
    c.customer_id,
    '2. Relationship (RI)',
    '20.1.2 (Cell H)',
    'RI_CUSTOMERS_ZIP_NO_GEO',
    'flagged_keep_for_finance',
    1,
    jsonb_build_object(
        'customer_zip_code_prefix', c.customer_zip_code_prefix,
        'customer_city', c.customer_city,
        'customer_state', c.customer_state
    )
FROM raw_oltp.customers c
LEFT JOIN (SELECT DISTINCT geolocation_zip_code_prefix FROM raw_oltp.geolocation) g
  ON g.geolocation_zip_code_prefix = c.customer_zip_code_prefix
WHERE g.geolocation_zip_code_prefix IS NULL;

-- 2.5 Sellers whose 5-digit zip prefix is absent from `raw_oltp.geolocation`
INSERT INTO dq.quarantine (
    table_name, record_key, error_class, textbook_ref, rule_code,
    action_taken, affected_rows, detail_json
)
SELECT
    'raw_oltp.sellers',
    s.seller_id,
    '2. Relationship (RI)',
    '20.1.2 (Cell H)',
    'RI_SELLERS_ZIP_NO_GEO',
    'flagged_keep_for_finance',
    1,
    jsonb_build_object(
        'seller_zip_code_prefix', s.seller_zip_code_prefix,
        'seller_city', s.seller_city,
        'seller_state', s.seller_state
    )
FROM raw_oltp.sellers s
LEFT JOIN (SELECT DISTINCT geolocation_zip_code_prefix FROM raw_oltp.geolocation) g
  ON g.geolocation_zip_code_prefix = s.seller_zip_code_prefix
WHERE g.geolocation_zip_code_prefix IS NULL;

-- =============================================================================
-- POPULATE CLASS 3: INCONSISTENT VALUES (§20.1.3, Cells J & K)
-- =============================================================================

-- 3.1 Delivered customer timestamp earlier than carrier handoff (negative transit time)
INSERT INTO dq.quarantine (
    table_name, record_key, error_class, textbook_ref, rule_code,
    action_taken, affected_rows, detail_json
)
SELECT
    'raw_oltp.orders',
    order_id,
    '3. Inconsistent',
    '20.1.3.2 (Cell K)',
    'INC_DELIVERED_BEFORE_CARRIER',
    'quarantined_from_sla',
    1,
    jsonb_build_object(
        'order_status', order_status,
        'carrier_ts', order_delivered_carrier_date,
        'customer_ts', order_delivered_customer_date,
        'transit_hours', ROUND(
            EXTRACT(EPOCH FROM (order_delivered_customer_date::timestamp - order_delivered_carrier_date::timestamp)) / 3600.0,
            2
        )
    )
FROM raw_oltp.orders
WHERE order_delivered_customer_date IS NOT NULL
  AND order_delivered_carrier_date IS NOT NULL
  AND order_delivered_customer_date::timestamp < order_delivered_carrier_date::timestamp;

-- 3.2 Carrier handoff recorded before payment approval (negative seller handling time)
INSERT INTO dq.quarantine (
    table_name, record_key, error_class, textbook_ref, rule_code,
    action_taken, affected_rows, detail_json
)
SELECT
    'raw_oltp.orders',
    order_id,
    '3. Inconsistent',
    '20.1.3.2 (Cell K)',
    'INC_CARRIER_BEFORE_APPROVED',
    'quarantined_from_sla',
    1,
    jsonb_build_object(
        'order_status', order_status,
        'approved_ts', order_approved_at,
        'carrier_ts', order_delivered_carrier_date,
        'handoff_hours', ROUND(
            EXTRACT(EPOCH FROM (order_delivered_carrier_date::timestamp - order_approved_at::timestamp)) / 3600.0,
            2
        )
    )
FROM raw_oltp.orders
WHERE order_delivered_carrier_date IS NOT NULL
  AND order_approved_at IS NOT NULL
  AND order_delivered_carrier_date::timestamp < order_approved_at::timestamp;

-- 3.3 Carrier handoff recorded before order purchase timestamp
INSERT INTO dq.quarantine (
    table_name, record_key, error_class, textbook_ref, rule_code,
    action_taken, affected_rows, detail_json
)
SELECT
    'raw_oltp.orders',
    order_id,
    '3. Inconsistent',
    '20.1.3.2 (Cell K)',
    'INC_CARRIER_BEFORE_PURCHASE',
    'quarantined_from_sla',
    1,
    jsonb_build_object(
        'order_status', order_status,
        'purchase_ts', order_purchase_timestamp,
        'carrier_ts', order_delivered_carrier_date,
        'delta_hours', ROUND(
            EXTRACT(EPOCH FROM (order_delivered_carrier_date::timestamp - order_purchase_timestamp::timestamp)) / 3600.0,
            2
        )
    )
FROM raw_oltp.orders
WHERE order_delivered_carrier_date IS NOT NULL
  AND order_purchase_timestamp IS NOT NULL
  AND order_delivered_carrier_date::timestamp < order_purchase_timestamp::timestamp;

-- 3.4 Cross-table ledger mismatch: SUM(payment_value) vs SUM(price + freight_value) > 0.05
INSERT INTO dq.quarantine (
    table_name, record_key, error_class, textbook_ref, rule_code,
    action_taken, affected_rows, detail_json
)
WITH item_totals AS (
    SELECT order_id, SUM(price::numeric + freight_value::numeric) AS items_total
    FROM raw_oltp.order_items
    GROUP BY order_id
),
payment_totals AS (
    SELECT order_id, SUM(payment_value::numeric) AS payments_total
    FROM raw_oltp.order_payments
    GROUP BY order_id
)
SELECT
    'raw_oltp.order_payments',
    i.order_id,
    '3. Inconsistent',
    '20.1.3.2 (Cell K)',
    'INC_PAYMENT_VS_ITEMS_DIFF',
    'flagged_keep_for_finance',
    1,
    jsonb_build_object(
        'items_total', ROUND(i.items_total, 2),
        'payments_total', ROUND(p.payments_total, 2),
        'diff_brl', ROUND(p.payments_total - i.items_total, 2)
    )
FROM item_totals i
JOIN payment_totals p ON p.order_id = i.order_id
WHERE ABS(p.payments_total - i.items_total) > 0.05;

-- 3.5 Bulk reference-table rule: geolocation cities with accented/non-ASCII spelling
INSERT INTO dq.quarantine (
    table_name, record_key, error_class, textbook_ref, rule_code,
    action_taken, affected_rows, detail_json
)
SELECT
    'raw_oltp.geolocation',
    'BULK:raw_oltp.geolocation:non_ascii_city',
    '3. Inconsistent',
    '20.1.3.1 (Cell J)',
    'INC_GEO_CITY_NON_ASCII',
    'standardized',
    COUNT(*),
    jsonb_build_object(
        'distinct_raw_city_variants', COUNT(DISTINCT geolocation_city),
        'resolution', 'Transliterated Portuguese diacritics to lowercase ASCII in clean_oltp'
    )
FROM raw_oltp.geolocation
WHERE geolocation_city ~ '[^a-z0-9 ''-]'
HAVING COUNT(*) > 0;

-- 3.6 Zip prefixes mapped to >1 Brazilian state in `raw_oltp.geolocation`
INSERT INTO dq.quarantine (
    table_name, record_key, error_class, textbook_ref, rule_code,
    action_taken, affected_rows, detail_json
)
SELECT
    'raw_oltp.geolocation',
    geolocation_zip_code_prefix,
    '3. Inconsistent',
    '20.1.3.1 (Cell J)',
    'INC_GEO_ZIP_MULTI_STATE',
    'standardized',
    1,
    jsonb_build_object(
        'states_seen', jsonb_agg(DISTINCT geolocation_state ORDER BY geolocation_state),
        'row_count', COUNT(*),
        'resolution', 'Resolved via modal (most frequent) Brazilian state per zip prefix'
    )
FROM raw_oltp.geolocation
GROUP BY geolocation_zip_code_prefix
HAVING COUNT(DISTINCT geolocation_state) > 1;

-- 3.7 Messy seller city strings (slashes, commas, emails, digits, non-ASCII)
INSERT INTO dq.quarantine (
    table_name, record_key, error_class, textbook_ref, rule_code,
    action_taken, affected_rows, detail_json
)
SELECT
    'raw_oltp.sellers',
    seller_id,
    '3. Inconsistent',
    '20.1.3.1 (Cell J)',
    'INC_SELLER_CITY_MESSY',
    'standardized',
    1,
    jsonb_build_object(
        'raw_seller_city', seller_city,
        'seller_state', seller_state,
        'seller_zip_code_prefix', seller_zip_code_prefix
    )
FROM raw_oltp.sellers
WHERE seller_city ~ '[^a-z ''-]' OR seller_city ~ '[/,@]' OR seller_city ~ '^\d+$';

-- =============================================================================
-- POPULATE CLASS 4: INCORRECT VALUES (§20.1.4, Cell M)
-- =============================================================================

-- 4.1 Geolocation coordinates outside Brazil's bounding box (Portugal/Italy/Atlantic)
INSERT INTO dq.quarantine (
    table_name, record_key, error_class, textbook_ref, rule_code,
    action_taken, affected_rows, detail_json
)
SELECT
    'raw_oltp.geolocation',
    geolocation_zip_code_prefix || '|row#' || ROW_NUMBER() OVER (
        ORDER BY geolocation_zip_code_prefix, geolocation_lat, geolocation_lng
    ),
    '4. Incorrect',
    '20.1.4.1 (Cell M)',
    'RANGE_GEO_OUTSIDE_BRAZIL',
    'dropped_invalid_coord',
    1,
    jsonb_build_object(
        'zip_prefix', geolocation_zip_code_prefix,
        'lat', geolocation_lat::double precision,
        'lng', geolocation_lng::double precision,
        'city', geolocation_city,
        'state', geolocation_state
    )
FROM raw_oltp.geolocation
WHERE geolocation_lat::double precision NOT BETWEEN -34.0 AND 6.0
   OR geolocation_lng::double precision NOT BETWEEN -75.0 AND -34.0;

-- 4.2 Products with `product_weight_g <= 0` (sentinel 0 masking missing weight)
INSERT INTO dq.quarantine (
    table_name, record_key, error_class, textbook_ref, rule_code,
    action_taken, affected_rows, detail_json
)
SELECT
    'raw_oltp.products',
    product_id,
    '4. Incorrect',
    '20.1.4.1 (Cell M)',
    'RANGE_PRODUCT_WEIGHT_ZERO',
    'standardized',
    1,
    jsonb_build_object(
        'raw_product_weight_g', product_weight_g,
        'product_category_name', product_category_name,
        'resolution', 'Converted <= 0 sentinel to SQL NULL in clean_oltp.products'
    )
FROM raw_oltp.products
WHERE product_weight_g IS NOT NULL
  AND product_weight_g::numeric <= 0;

-- 4.3 Payments with `payment_value <= 0`
INSERT INTO dq.quarantine (
    table_name, record_key, error_class, textbook_ref, rule_code,
    action_taken, affected_rows, detail_json
)
SELECT
    'raw_oltp.order_payments',
    order_id || '#' || payment_sequential,
    '4. Incorrect',
    '20.1.4.1 (Cell M)',
    'RANGE_PAYMENT_VALUE_ZERO',
    'flagged_keep_for_finance',
    1,
    jsonb_build_object(
        'order_id', order_id,
        'payment_sequential', payment_sequential,
        'payment_type', payment_type,
        'payment_installments', payment_installments,
        'payment_value', payment_value
    )
FROM raw_oltp.order_payments
WHERE payment_value::numeric <= 0;

-- 4.4 Payments with `payment_type = 'not_defined'`
INSERT INTO dq.quarantine (
    table_name, record_key, error_class, textbook_ref, rule_code,
    action_taken, affected_rows, detail_json
)
SELECT
    'raw_oltp.order_payments',
    order_id || '#' || payment_sequential,
    '4. Incorrect',
    '20.1.4.1 (Cell M)',
    'RANGE_PAYMENT_NOT_DEFINED',
    'flagged_keep_for_finance',
    1,
    jsonb_build_object(
        'order_id', order_id,
        'payment_sequential', payment_sequential,
        'payment_type', payment_type,
        'payment_value', payment_value
    )
FROM raw_oltp.order_payments
WHERE payment_type = 'not_defined';

-- 4.5 Payments with `payment_installments <= 0`
INSERT INTO dq.quarantine (
    table_name, record_key, error_class, textbook_ref, rule_code,
    action_taken, affected_rows, detail_json
)
SELECT
    'raw_oltp.order_payments',
    order_id || '#' || payment_sequential,
    '4. Incorrect',
    '20.1.4.1 (Cell M)',
    'RANGE_PAYMENT_INST_ZERO',
    'standardized',
    1,
    jsonb_build_object(
        'order_id', order_id,
        'payment_sequential', payment_sequential,
        'payment_type', payment_type,
        'raw_payment_installments', payment_installments,
        'payment_value', payment_value,
        'resolution', 'Converted <= 0 installments to SQL NULL in clean_oltp.order_payments'
    )
FROM raw_oltp.order_payments
WHERE payment_installments::integer <= 0;

-- =============================================================================
-- POPULATE CLASS 5: NULL VALUE PROBLEMS (§20.1.5, Cells Q & S)
-- =============================================================================

-- 5.1 Delivered orders missing `order_delivered_customer_date`
INSERT INTO dq.quarantine (
    table_name, record_key, error_class, textbook_ref, rule_code,
    action_taken, affected_rows, detail_json
)
SELECT
    'raw_oltp.orders',
    order_id,
    '5. Null Values',
    '20.1.5.3 (Cell S)',
    'NULL_DELIVERED_NO_CUST_TS',
    'quarantined_from_sla',
    1,
    jsonb_build_object(
        'order_status', order_status,
        'purchase_ts', order_purchase_timestamp,
        'carrier_ts', order_delivered_carrier_date,
        'estimated_ts', order_estimated_delivery_date
    )
FROM raw_oltp.orders
WHERE order_status = 'delivered'
  AND order_delivered_customer_date IS NULL;

-- 5.2 Delivered orders missing `order_delivered_carrier_date`
INSERT INTO dq.quarantine (
    table_name, record_key, error_class, textbook_ref, rule_code,
    action_taken, affected_rows, detail_json
)
SELECT
    'raw_oltp.orders',
    order_id,
    '5. Null Values',
    '20.1.5.3 (Cell S)',
    'NULL_DELIVERED_NO_CARRIER',
    'quarantined_from_sla',
    1,
    jsonb_build_object(
        'order_status', order_status,
        'purchase_ts', order_purchase_timestamp,
        'customer_ts', order_delivered_customer_date
    )
FROM raw_oltp.orders
WHERE order_status = 'delivered'
  AND order_delivered_carrier_date IS NULL;

-- 5.3 Delivered orders missing `order_approved_at`
INSERT INTO dq.quarantine (
    table_name, record_key, error_class, textbook_ref, rule_code,
    action_taken, affected_rows, detail_json
)
SELECT
    'raw_oltp.orders',
    order_id,
    '5. Null Values',
    '20.1.5.3 (Cell S)',
    'NULL_DELIVERED_NO_APPROVED',
    'quarantined_from_sla',
    1,
    jsonb_build_object(
        'order_status', order_status,
        'purchase_ts', order_purchase_timestamp,
        'carrier_ts', order_delivered_carrier_date,
        'customer_ts', order_delivered_customer_date
    )
FROM raw_oltp.orders
WHERE order_status = 'delivered'
  AND order_approved_at IS NULL;

-- 5.4 Non-delivered orders (e.g. `canceled`) that still have a customer delivery date
INSERT INTO dq.quarantine (
    table_name, record_key, error_class, textbook_ref, rule_code,
    action_taken, affected_rows, detail_json
)
SELECT
    'raw_oltp.orders',
    order_id,
    '5. Null Values',
    '20.1.5.3 (Cell S)',
    'NULL_NON_DELIVERED_HAS_TS',
    'quarantined_from_sla',
    1,
    jsonb_build_object(
        'order_status', order_status,
        'purchase_ts', order_purchase_timestamp,
        'customer_ts', order_delivered_customer_date
    )
FROM raw_oltp.orders
WHERE order_status <> 'delivered'
  AND order_delivered_customer_date IS NOT NULL;

-- 5.5 Products missing `product_category_name`
INSERT INTO dq.quarantine (
    table_name, record_key, error_class, textbook_ref, rule_code,
    action_taken, affected_rows, detail_json
)
SELECT
    'raw_oltp.products',
    product_id,
    '5. Null Values',
    '20.1.5.1 (Cell Q)',
    'NULL_PRODUCT_CATEGORY',
    'standardized',
    1,
    jsonb_build_object(
        'raw_product_category_name', product_category_name,
        'resolution', 'Assigned explicit ''unknown'' category in clean_oltp.products'
    )
FROM raw_oltp.products
WHERE product_category_name IS NULL
   OR btrim(product_category_name) = '';

-- 5.6 Products missing physical weight or box dimensions
INSERT INTO dq.quarantine (
    table_name, record_key, error_class, textbook_ref, rule_code,
    action_taken, affected_rows, detail_json
)
SELECT
    'raw_oltp.products',
    product_id,
    '5. Null Values',
    '20.1.5.1 (Cell Q)',
    'NULL_PRODUCT_WEIGHT_DIMS',
    'flagged_keep_for_finance',
    1,
    jsonb_build_object(
        'product_weight_g', product_weight_g,
        'product_length_cm', product_length_cm,
        'product_height_cm', product_height_cm,
        'product_width_cm', product_width_cm,
        'resolution', 'Preserved as true SQL NULL (never imputed to 0)'
    )
FROM raw_oltp.products
WHERE product_weight_g IS NULL
   OR product_length_cm IS NULL
   OR product_height_cm IS NULL
   OR product_width_cm IS NULL;

-- 5.7 Review comments stored as blank/whitespace strings instead of SQL NULL
INSERT INTO dq.quarantine (
    table_name, record_key, error_class, textbook_ref, rule_code,
    action_taken, affected_rows, detail_json
)
SELECT
    'raw_oltp.order_reviews',
    review_id || '|' || order_id,
    '5. Null Values',
    '20.1.5.1 (Cell Q)',
    'NULL_EMPTY_STR_IN_REVIEWS',
    'standardized',
    1,
    jsonb_build_object(
        'review_id', review_id,
        'order_id', order_id,
        'title_is_blank', (review_comment_title IS NOT NULL AND btrim(review_comment_title) = ''),
        'message_is_blank', (review_comment_message IS NOT NULL AND btrim(review_comment_message) = ''),
        'resolution', 'Standardized via NULLIF(btrim(...), '''') in clean_oltp.order_reviews'
    )
FROM raw_oltp.order_reviews
WHERE (review_comment_title IS NOT NULL AND btrim(review_comment_title) = '')
   OR (review_comment_message IS NOT NULL AND btrim(review_comment_message) = '');

-- =============================================================================
-- MATERIALIZE `dq.audit_summary` FROM `dq.quarantine`
-- =============================================================================
INSERT INTO dq.audit_summary (
    error_class,
    textbook_ref,
    rule_code,
    table_name,
    action_taken,
    quarantine_entries,
    total_affected_rows,
    last_run_at
)
SELECT
    error_class,
    textbook_ref,
    rule_code,
    table_name,
    action_taken,
    COUNT(*)::bigint AS quarantine_entries,
    SUM(affected_rows)::bigint AS total_affected_rows,
    MAX(detected_at) AS last_run_at
FROM dq.quarantine
GROUP BY error_class, textbook_ref, rule_code, table_name, action_taken;
