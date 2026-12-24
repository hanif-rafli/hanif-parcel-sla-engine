-- =============================================================================
-- Stage 1 (Step 4b): Typed & Cleaned Operational Staging Schema (`clean_oltp`)
-- =============================================================================
-- Textbook grounding:
--   David Taniar & Wenny Rahayu (2021), *Data Warehousing and Analytics*,
--   Ch. 20.1 "Pre-Data Warehousing: Exploring Dirty Data" (Book pp. 541-552).
--
-- Purpose:
--   Transform the unconstrained TEXT tables in `raw_oltp` into strongly typed,
--   referentially enforced staging tables in `clean_oltp` — applying every
--   cleaning rule recorded in `dq.quarantine` without silently dropping orders
--   or revenue rows:
--     1. Real PK, FK, NOT NULL, and CHECK constraints restored at the DB layer.
--     2. `clean_oltp.geolocation_zip` deduplicated to 1 median Brazil centroid
--        per 5-digit zip prefix (excluding the 42 out-of-Brazil coordinates).
--     3. Portuguese city diacritics, slashes, commas, and bad seller city entries
--        (e.g., `vendas@creditparts.com.br`, `04482255`) standardized cleanly.
--     4. `clean_oltp.products` repairs Olist's column typos (`product_name_length`,
--        `product_description_length`), maps the 2 missing Portuguese categories,
--        maps NULL categories to `'unknown'`, and converts `weight <= 0` to NULL.
--     5. `clean_oltp.orders` retains ALL 99,441 orders for finance reconciliation
--        while tagging the 1,411 SLA-corrupted orders with `is_sla_valid = FALSE`
--        and enforcing monotonic timestamps via a table-level CHECK constraint.
--     6. `clean_oltp.order_reviews_latest` resolves the 547 multi-review orders
--        to 1 latest review per `order_id` so Stage 2-4 joins never fan out.
--
-- Prerequisites:
--   Run `01_create_raw_oltp.sql` (plus CSV load) and `03_build_dq_quarantine.sql`
--   before executing this script.
-- =============================================================================

CREATE EXTENSION IF NOT EXISTS unaccent;
CREATE SCHEMA IF NOT EXISTS clean_oltp;

-- -----------------------------------------------------------------------------
-- Helper Function: `clean_oltp.normalize_city(raw_city TEXT)`
-- Standardizes Brazilian city strings across geolocation, customers, and sellers:
--   1. Rejects pure-digit zip codes (`04482255`) and email addresses (`@`) as NULL
--      so callers can fall back cleanly to the canonical zip-prefix city.
--   2. Strips redundant state/country suffixes after `/`, `\`, `,`, or `(`
--      (e.g., `sao paulo / sao paulo`, `novo hamburgo, rio grande do sul, brasil`,
--      `arraial d'ajuda (porto seguro)`).
--   3. Normalizes acute accent `´` to apostrophe `'`, strips Portuguese diacritics
--      via `unaccent()`, lowercases, and collapses repeated whitespace.
--   4. Expands known Brazilian shorthand codes (`sp`, `sbc`).
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION clean_oltp.normalize_city(raw_city TEXT)
RETURNS TEXT
LANGUAGE SQL
IMMUTABLE
AS $$
    SELECT
        CASE cleaned
            WHEN '' THEN NULL
            WHEN 'sp' THEN 'sao paulo'
            WHEN 'sbc' THEN 'sao bernardo do campo'
            ELSE cleaned
        END
    FROM (
        SELECT
            CASE
                WHEN raw_city IS NULL THEN NULL
                WHEN btrim(raw_city) ~ '^\d+$' OR raw_city LIKE '%@%' THEN NULL
                ELSE btrim(
                    regexp_replace(
                        lower(
                            unaccent(
                                replace(
                                    regexp_replace(raw_city, '\s*[/\\,(].*$', ''),
                                    '´',
                                    ''''
                                )
                            )
                        ),
                        '\s+',
                        ' ',
                        'g'
                    )
                )
            END AS cleaned
    ) s;
$$;

-- =============================================================================
-- DDL: STRONGLY TYPED, CONSTRAINED `clean_oltp` TABLES
-- =============================================================================

-- 1. Deduplicated Brazil geolocation centroids (1 row per valid 5-digit zip prefix)
CREATE TABLE IF NOT EXISTS clean_oltp.geolocation_zip (
    zip_code_prefix CHAR(5) PRIMARY KEY CHECK (zip_code_prefix ~ '^\d{5}$'),
    centroid_lat DOUBLE PRECISION NOT NULL CHECK (centroid_lat BETWEEN -34.0 AND 6.0),
    centroid_lng DOUBLE PRECISION NOT NULL CHECK (centroid_lng BETWEEN -75.0 AND -34.0),
    city TEXT NOT NULL,
    state CHAR(2) NOT NULL CHECK (state ~ '^[A-Z]{2}$'),
    raw_point_count INTEGER NOT NULL CHECK (raw_point_count > 0)
);

-- 2. Customers (1:1 with raw_oltp.customers, 5-digit TEXT zip preserved)
CREATE TABLE IF NOT EXISTS clean_oltp.customers (
    customer_id TEXT PRIMARY KEY,
    customer_unique_id TEXT NOT NULL,
    customer_zip_code_prefix CHAR(5) NOT NULL CHECK (customer_zip_code_prefix ~ '^\d{5}$'),
    customer_city TEXT NOT NULL,
    customer_state CHAR(2) NOT NULL CHECK (customer_state ~ '^[A-Z]{2}$')
);

-- 3. Sellers (1:1 with raw_oltp.sellers, messy city entries normalized/repaired)
CREATE TABLE IF NOT EXISTS clean_oltp.sellers (
    seller_id TEXT PRIMARY KEY,
    seller_zip_code_prefix CHAR(5) NOT NULL CHECK (seller_zip_code_prefix ~ '^\d{5}$'),
    seller_city TEXT NOT NULL,
    seller_state CHAR(2) NOT NULL CHECK (seller_state ~ '^[A-Z]{2}$')
);

-- 4. Portuguese -> English category translation (71 raw + 2 explicit fallback mappings)
CREATE TABLE IF NOT EXISTS clean_oltp.product_category_translation (
    product_category_name TEXT PRIMARY KEY,
    product_category_name_english TEXT NOT NULL,
    is_manual_mapping BOOLEAN NOT NULL DEFAULT FALSE
);

-- 5. Products (1:1 with raw_oltp.products, typos fixed, 0g sentinel -> NULL)
CREATE TABLE IF NOT EXISTS clean_oltp.products (
    product_id TEXT PRIMARY KEY,
    product_category_name TEXT NOT NULL,
    product_category_name_english TEXT NOT NULL,
    product_name_length INTEGER CHECK (product_name_length IS NULL OR product_name_length >= 0),
    product_description_length INTEGER CHECK (product_description_length IS NULL OR product_description_length >= 0),
    product_photos_qty INTEGER CHECK (product_photos_qty IS NULL OR product_photos_qty >= 0),
    product_weight_g NUMERIC(10, 2) CHECK (product_weight_g IS NULL OR product_weight_g > 0),
    product_length_cm NUMERIC(10, 2) CHECK (product_length_cm IS NULL OR product_length_cm > 0),
    product_height_cm NUMERIC(10, 2) CHECK (product_height_cm IS NULL OR product_height_cm > 0),
    product_width_cm NUMERIC(10, 2) CHECK (product_width_cm IS NULL OR product_width_cm > 0)
);

-- 6. Orders (1:1 with raw_oltp.orders; DB-enforced SLA monotonicity for `is_sla_valid = TRUE`)
CREATE TABLE IF NOT EXISTS clean_oltp.orders (
    order_id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES clean_oltp.customers (customer_id),
    order_status TEXT NOT NULL,
    order_purchase_timestamp TIMESTAMP NOT NULL,
    order_approved_at TIMESTAMP,
    order_delivered_carrier_date TIMESTAMP,
    order_delivered_customer_date TIMESTAMP,
    order_estimated_delivery_date TIMESTAMP NOT NULL,
    is_sla_valid BOOLEAN NOT NULL,
    CONSTRAINT chk_orders_sla_valid_invariants CHECK (
        NOT is_sla_valid
        OR (
            (order_approved_at IS NULL OR order_approved_at >= order_purchase_timestamp)
            AND (
                order_delivered_carrier_date IS NULL
                OR (
                    order_delivered_carrier_date >= order_purchase_timestamp
                    AND (order_approved_at IS NULL OR order_delivered_carrier_date >= order_approved_at)
                )
            )
            AND (
                order_delivered_customer_date IS NULL
                OR (
                    order_delivered_customer_date >= order_purchase_timestamp
                    AND (
                        order_delivered_carrier_date IS NULL
                        OR order_delivered_customer_date >= order_delivered_carrier_date
                    )
                )
            )
            AND (
                order_status <> 'delivered'
                OR (
                    order_approved_at IS NOT NULL
                    AND order_delivered_carrier_date IS NOT NULL
                    AND order_delivered_customer_date IS NOT NULL
                )
            )
            AND (
                order_status = 'delivered'
                OR order_delivered_customer_date IS NULL
            )
        )
    )
);

-- 7. Order items (1:1 with raw_oltp.order_items; atomic line-item grain)
CREATE TABLE IF NOT EXISTS clean_oltp.order_items (
    order_id TEXT NOT NULL REFERENCES clean_oltp.orders (order_id),
    order_item_id INTEGER NOT NULL CHECK (order_item_id > 0),
    product_id TEXT NOT NULL REFERENCES clean_oltp.products (product_id),
    seller_id TEXT NOT NULL REFERENCES clean_oltp.sellers (seller_id),
    shipping_limit_date TIMESTAMP NOT NULL,
    price NUMERIC(12, 2) NOT NULL CHECK (price > 0),
    freight_value NUMERIC(12, 2) NOT NULL CHECK (freight_value >= 0),
    PRIMARY KEY (order_id, order_item_id)
);

-- 8. Order payments (1:1 with raw_oltp.order_payments; preserves split payments for Stage 3)
CREATE TABLE IF NOT EXISTS clean_oltp.order_payments (
    order_id TEXT NOT NULL REFERENCES clean_oltp.orders (order_id),
    payment_sequential INTEGER NOT NULL CHECK (payment_sequential > 0),
    payment_type TEXT NOT NULL,
    payment_installments INTEGER CHECK (payment_installments IS NULL OR payment_installments > 0),
    payment_value NUMERIC(12, 2) NOT NULL CHECK (payment_value >= 0),
    PRIMARY KEY (order_id, payment_sequential)
);

-- 9a. Full order reviews (1:1 with raw_oltp.order_reviews; blank comments -> NULL)
CREATE TABLE IF NOT EXISTS clean_oltp.order_reviews (
    review_id TEXT NOT NULL,
    order_id TEXT NOT NULL REFERENCES clean_oltp.orders (order_id),
    review_score SMALLINT NOT NULL CHECK (review_score BETWEEN 1 AND 5),
    review_comment_title TEXT,
    review_comment_message TEXT,
    review_creation_date TIMESTAMP NOT NULL,
    review_answer_timestamp TIMESTAMP NOT NULL,
    PRIMARY KEY (review_id, order_id)
);

-- 9b. Order-grain deduplicated reviews (1 latest review per order_id — safe for 1:1 joins)
CREATE TABLE IF NOT EXISTS clean_oltp.order_reviews_latest (
    order_id TEXT PRIMARY KEY REFERENCES clean_oltp.orders (order_id),
    review_id TEXT NOT NULL,
    review_score SMALLINT NOT NULL CHECK (review_score BETWEEN 1 AND 5),
    review_comment_title TEXT,
    review_comment_message TEXT,
    review_creation_date TIMESTAMP NOT NULL,
    review_answer_timestamp TIMESTAMP NOT NULL,
    raw_review_count INTEGER NOT NULL CHECK (raw_review_count > 0)
);

-- Helpful indexes on FK columns for fast downstream Star Schema ETL joins
CREATE INDEX IF NOT EXISTS idx_clean_orders_customer_id
    ON clean_oltp.orders (customer_id);
CREATE INDEX IF NOT EXISTS idx_clean_order_items_product_id
    ON clean_oltp.order_items (product_id);
CREATE INDEX IF NOT EXISTS idx_clean_order_items_seller_id
    ON clean_oltp.order_items (seller_id);

-- Make re-runs 100% idempotent (truncate child + parent tables together cleanly)
TRUNCATE TABLE
    clean_oltp.order_reviews_latest,
    clean_oltp.order_reviews,
    clean_oltp.order_payments,
    clean_oltp.order_items,
    clean_oltp.orders,
    clean_oltp.products,
    clean_oltp.product_category_translation,
    clean_oltp.sellers,
    clean_oltp.customers,
    clean_oltp.geolocation_zip;

-- =============================================================================
-- LOAD 1: `clean_oltp.geolocation_zip`
--   - Filters out the 42 out-of-Brazil coordinates (`dropped_invalid_coord`).
--   - Deduplicates exact duplicate rows first so repeated rows don't skew centroids.
--   - Computes robust median lat/lng (`percentile_cont(0.5)`) per 5-digit zip.
--   - Resolves the 8 multi-state zips and accented city spellings via modal
--     (most frequent) `(state, normalized_city)` per zip prefix.
-- =============================================================================
WITH valid_brazil_geo AS (
    SELECT
        geolocation_zip_code_prefix AS zip_code_prefix,
        geolocation_lat::double precision AS lat,
        geolocation_lng::double precision AS lng,
        COALESCE(clean_oltp.normalize_city(geolocation_city), 'unknown') AS norm_city,
        upper(btrim(geolocation_state)) AS state
    FROM raw_oltp.geolocation
    WHERE geolocation_lat::double precision BETWEEN -34.0 AND 6.0
      AND geolocation_lng::double precision BETWEEN -75.0 AND -34.0
),
dedup_points AS (
    SELECT DISTINCT zip_code_prefix, lat, lng, norm_city, state
    FROM valid_brazil_geo
),
zip_centroids AS (
    SELECT
        zip_code_prefix,
        percentile_cont(0.5) WITHIN GROUP (ORDER BY lat) AS centroid_lat,
        percentile_cont(0.5) WITHIN GROUP (ORDER BY lng) AS centroid_lng,
        COUNT(*)::integer AS raw_point_count
    FROM dedup_points
    GROUP BY zip_code_prefix
),
modal_state AS (
    SELECT DISTINCT ON (zip_code_prefix)
        zip_code_prefix,
        state
    FROM (
        SELECT zip_code_prefix, state, COUNT(*) AS cnt
        FROM valid_brazil_geo
        GROUP BY zip_code_prefix, state
    ) s
    ORDER BY zip_code_prefix, cnt DESC, state ASC
),
modal_city AS (
    SELECT DISTINCT ON (zip_code_prefix)
        zip_code_prefix,
        norm_city AS city
    FROM (
        SELECT zip_code_prefix, norm_city, COUNT(*) AS cnt
        FROM valid_brazil_geo
        GROUP BY zip_code_prefix, norm_city
    ) c
    ORDER BY zip_code_prefix, cnt DESC, norm_city ASC
)
INSERT INTO clean_oltp.geolocation_zip (
    zip_code_prefix, centroid_lat, centroid_lng, city, state, raw_point_count
)
SELECT
    z.zip_code_prefix,
    z.centroid_lat,
    z.centroid_lng,
    mc.city,
    ms.state,
    z.raw_point_count
FROM zip_centroids z
JOIN modal_state ms ON ms.zip_code_prefix = z.zip_code_prefix
JOIN modal_city mc ON mc.zip_code_prefix = z.zip_code_prefix;

-- =============================================================================
-- LOAD 2: `clean_oltp.customers`
-- =============================================================================
INSERT INTO clean_oltp.customers (
    customer_id,
    customer_unique_id,
    customer_zip_code_prefix,
    customer_city,
    customer_state
)
SELECT
    c.customer_id,
    c.customer_unique_id,
    c.customer_zip_code_prefix,
    COALESCE(clean_oltp.normalize_city(c.customer_city), g.city, 'unknown'),
    upper(btrim(c.customer_state))
FROM raw_oltp.customers c
LEFT JOIN clean_oltp.geolocation_zip g
  ON g.zip_code_prefix = c.customer_zip_code_prefix;

-- =============================================================================
-- LOAD 3: `clean_oltp.sellers`
--   - Cleans all 24 messy seller city strings (`sao paulo / sao paulo`, `sp / sp`,
--     `sbc/sp`, etc.) and repairs invalid entries (`04482255`,
--     `vendas@creditparts.com.br`) using `clean_oltp.geolocation_zip.city`.
-- =============================================================================
INSERT INTO clean_oltp.sellers (
    seller_id,
    seller_zip_code_prefix,
    seller_city,
    seller_state
)
SELECT
    s.seller_id,
    s.seller_zip_code_prefix,
    COALESCE(clean_oltp.normalize_city(s.seller_city), g.city, 'unknown'),
    upper(btrim(s.seller_state))
FROM raw_oltp.sellers s
LEFT JOIN clean_oltp.geolocation_zip g
  ON g.zip_code_prefix = s.seller_zip_code_prefix;

-- =============================================================================
-- LOAD 4: `clean_oltp.product_category_translation`
--   - Loads all 71 raw translations plus the 2 missing Portuguese categories
--     detected by `RI_PRODUCTS_UNMAPPED_CAT`, flagged with `is_manual_mapping`.
-- =============================================================================
INSERT INTO clean_oltp.product_category_translation (
    product_category_name,
    product_category_name_english,
    is_manual_mapping
)
SELECT
    btrim(product_category_name),
    btrim(product_category_name_english),
    FALSE
FROM raw_oltp.product_category_translation
UNION ALL
VALUES
    ('pc_gamer', 'pc_gamer', TRUE),
    ('portateis_cozinha_e_preparadores_de_alimentos', 'small_kitchen_appliances', TRUE);

-- =============================================================================
-- LOAD 5: `clean_oltp.products`
--   - Fixes Olist's raw column typos (`lenght` -> `length`).
--   - Maps NULL/blank categories to `'unknown'` and joins complete English labels.
--   - Standardizes physically impossible `product_weight_g <= 0` (4 products) to
--     SQL `NULL` so `AVG(product_weight_g)` is never skewed by sentinel zeros.
-- =============================================================================
INSERT INTO clean_oltp.products (
    product_id,
    product_category_name,
    product_category_name_english,
    product_name_length,
    product_description_length,
    product_photos_qty,
    product_weight_g,
    product_length_cm,
    product_height_cm,
    product_width_cm
)
SELECT
    p.product_id,
    COALESCE(NULLIF(btrim(p.product_category_name), ''), 'unknown') AS product_category_name,
    COALESCE(t.product_category_name_english, 'unknown') AS product_category_name_english,
    p.product_name_lenght::integer,
    p.product_description_lenght::integer,
    p.product_photos_qty::integer,
    NULLIF(p.product_weight_g::numeric, 0),
    NULLIF(p.product_length_cm::numeric, 0),
    NULLIF(p.product_height_cm::numeric, 0),
    NULLIF(p.product_width_cm::numeric, 0)
FROM raw_oltp.products p
LEFT JOIN clean_oltp.product_category_translation t
  ON t.product_category_name = btrim(p.product_category_name);

-- =============================================================================
-- LOAD 6: `clean_oltp.orders`
--   - Keeps all 99,441 orders for finance reconciliation.
--   - Sets `is_sla_valid = FALSE` for any order flagged `quarantined_from_sla`
--     in `dq.quarantine` (1,411 distinct orders); PostgreSQL's CHECK constraint
--     verifies at insert time that all remaining `is_sla_valid = TRUE` orders
--     satisfy strict timestamp monotonicity and status completeness.
-- =============================================================================
WITH sla_quarantined_orders AS (
    SELECT DISTINCT record_key AS order_id
    FROM dq.quarantine
    WHERE table_name = 'raw_oltp.orders'
      AND action_taken = 'quarantined_from_sla'
)
INSERT INTO clean_oltp.orders (
    order_id,
    customer_id,
    order_status,
    order_purchase_timestamp,
    order_approved_at,
    order_delivered_carrier_date,
    order_delivered_customer_date,
    order_estimated_delivery_date,
    is_sla_valid
)
SELECT
    o.order_id,
    o.customer_id,
    lower(btrim(o.order_status)),
    o.order_purchase_timestamp::timestamp,
    o.order_approved_at::timestamp,
    o.order_delivered_carrier_date::timestamp,
    o.order_delivered_customer_date::timestamp,
    o.order_estimated_delivery_date::timestamp,
    (q.order_id IS NULL) AS is_sla_valid
FROM raw_oltp.orders o
LEFT JOIN sla_quarantined_orders q
  ON q.order_id = o.order_id;

-- =============================================================================
-- LOAD 7: `clean_oltp.order_items`
-- =============================================================================
INSERT INTO clean_oltp.order_items (
    order_id,
    order_item_id,
    product_id,
    seller_id,
    shipping_limit_date,
    price,
    freight_value
)
SELECT
    order_id,
    order_item_id::integer,
    product_id,
    seller_id,
    shipping_limit_date::timestamp,
    price::numeric(12, 2),
    freight_value::numeric(12, 2)
FROM raw_oltp.order_items;

-- =============================================================================
-- LOAD 8: `clean_oltp.order_payments`
--   - Preserves all 103,886 split-payment rows (needed for Stage 3 Bridge Tables).
--   - Converts sentinel `payment_installments <= 0` (2 rows) to SQL `NULL`.
-- =============================================================================
INSERT INTO clean_oltp.order_payments (
    order_id,
    payment_sequential,
    payment_type,
    payment_installments,
    payment_value
)
SELECT
    order_id,
    payment_sequential::integer,
    lower(btrim(payment_type)),
    CASE WHEN payment_installments::integer <= 0 THEN NULL
         ELSE payment_installments::integer
    END,
    payment_value::numeric(12, 2)
FROM raw_oltp.order_payments;

-- =============================================================================
-- LOAD 9a: `clean_oltp.order_reviews` (full review history, blank strings -> NULL)
-- =============================================================================
INSERT INTO clean_oltp.order_reviews (
    review_id,
    order_id,
    review_score,
    review_comment_title,
    review_comment_message,
    review_creation_date,
    review_answer_timestamp
)
SELECT
    review_id,
    order_id,
    review_score::smallint,
    NULLIF(btrim(review_comment_title), ''),
    NULLIF(btrim(review_comment_message), ''),
    review_creation_date::timestamp,
    review_answer_timestamp::timestamp
FROM raw_oltp.order_reviews;

-- =============================================================================
-- LOAD 9b: `clean_oltp.order_reviews_latest` (1 latest review per `order_id`)
--   - Deterministic tie-breaking: latest `review_answer_timestamp`, then latest
--     `review_creation_date`, then `review_id` DESC.
--   - Eliminates the 547-order fan-out trap when joining reviews into `fact_orders`.
-- =============================================================================
WITH ranked_reviews AS (
    SELECT
        r.*,
        COUNT(*) OVER (PARTITION BY r.order_id)::integer AS raw_review_count,
        ROW_NUMBER() OVER (
            PARTITION BY r.order_id
            ORDER BY r.review_answer_timestamp DESC, r.review_creation_date DESC, r.review_id DESC
        ) AS rn
    FROM clean_oltp.order_reviews r
)
INSERT INTO clean_oltp.order_reviews_latest (
    order_id,
    review_id,
    review_score,
    review_comment_title,
    review_comment_message,
    review_creation_date,
    review_answer_timestamp,
    raw_review_count
)
SELECT
    order_id,
    review_id,
    review_score,
    review_comment_title,
    review_comment_message,
    review_creation_date,
    review_answer_timestamp,
    raw_review_count
FROM ranked_reviews
WHERE rn = 1;
