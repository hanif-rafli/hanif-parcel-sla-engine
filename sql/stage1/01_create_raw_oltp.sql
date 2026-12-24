-- Stage 1 (Step 2): Unconstrained raw OLTP landing tables for the 9 Olist CSVs.
-- Textbook grounding: Taniar & Rahayu (2021), Ch. 20.1 (Book pp. 541-552).
--
-- Design rationale:
--   1. No PRIMARY KEY, FOREIGN KEY, NOT NULL, or CHECK constraints yet.
--      Exported operational data arrives without RDBMS guarantees; keeping raw_oltp
--      unconstrained lets us inspect real defects in 02_audit_dirty_data.sql rather
--      than crashing blindly on load.
--   2. All columns stay TEXT so leading-zero zip prefixes ("01037"), raw numeric/date
--      parsing anomalies, and sentinel empty strings remain observable for auditing.
--   3. Original source column spellings (including Olist's `product_name_lenght` and
--      `product_description_lenght`) are preserved verbatim here and normalized in
--      clean_oltp during Step 4.

CREATE SCHEMA IF NOT EXISTS raw_oltp;

CREATE TABLE IF NOT EXISTS raw_oltp.customers (
    customer_id TEXT,
    customer_unique_id TEXT,
    customer_zip_code_prefix TEXT,
    customer_city TEXT,
    customer_state TEXT
);

CREATE TABLE IF NOT EXISTS raw_oltp.geolocation (
    geolocation_zip_code_prefix TEXT,
    geolocation_lat TEXT,
    geolocation_lng TEXT,
    geolocation_city TEXT,
    geolocation_state TEXT
);

CREATE TABLE IF NOT EXISTS raw_oltp.order_items (
    order_id TEXT,
    order_item_id TEXT,
    product_id TEXT,
    seller_id TEXT,
    shipping_limit_date TEXT,
    price TEXT,
    freight_value TEXT
);

CREATE TABLE IF NOT EXISTS raw_oltp.order_payments (
    order_id TEXT,
    payment_sequential TEXT,
    payment_type TEXT,
    payment_installments TEXT,
    payment_value TEXT
);

CREATE TABLE IF NOT EXISTS raw_oltp.order_reviews (
    review_id TEXT,
    order_id TEXT,
    review_score TEXT,
    review_comment_title TEXT,
    review_comment_message TEXT,
    review_creation_date TEXT,
    review_answer_timestamp TEXT
);

CREATE TABLE IF NOT EXISTS raw_oltp.orders (
    order_id TEXT,
    customer_id TEXT,
    order_status TEXT,
    order_purchase_timestamp TEXT,
    order_approved_at TEXT,
    order_delivered_carrier_date TEXT,
    order_delivered_customer_date TEXT,
    order_estimated_delivery_date TEXT
);

CREATE TABLE IF NOT EXISTS raw_oltp.products (
    product_id TEXT,
    product_category_name TEXT,
    product_name_lenght TEXT,
    product_description_lenght TEXT,
    product_photos_qty TEXT,
    product_weight_g TEXT,
    product_length_cm TEXT,
    product_height_cm TEXT,
    product_width_cm TEXT
);

CREATE TABLE IF NOT EXISTS raw_oltp.sellers (
    seller_id TEXT,
    seller_zip_code_prefix TEXT,
    seller_city TEXT,
    seller_state TEXT
);

CREATE TABLE IF NOT EXISTS raw_oltp.product_category_translation (
    product_category_name TEXT,
    product_category_name_english TEXT
);
