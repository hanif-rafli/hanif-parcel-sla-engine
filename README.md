# hanif-parcel-sla-engine

End-to-end PostgreSQL dimensional Data Warehouse, SQL OLAP analytical library, BI layer (`v1`), and Conformal Delivery SLA Risk & Intervention Decision Engine (`v2`) built on the Olist Brazilian E-Commerce dataset (9 normalized OLTP tables), Open-Meteo historical weather, and Brazilian holiday calendars. Dimensional modeling, pre-DW data-quality auditing, and OLAP patterns follow **David Taniar & Wenny Rahayu's *Data Warehousing and Analytics* (Springer, 2021)**.

## Architecture & Build Stages

- **Stage 1 (Complete):** OLTP Audit & Pre-DW Dirty Data Cleaning (`raw_oltp` -> `dq` audit/quarantine -> `clean_oltp`)
- **Stage 2 (Next):** Core Star Schema & Grain (`dim_date`, `dim_product`, `dim_geography`, `dim_seller`, `dim_customer`, `dim_payment_junk`, `fact_order_items`)
- **Stage 3:** Bridge Tables (multi-payment / multi-seller) & SCD Type 2 (`dim_product_price_scd2`)
- **Stage 4:** Multi-Fact Granularity (`Level-0` vs `Level-1`), Weather/Holiday Horizontal Stacking, Active Incremental Replay
- **Stage 5 (`v1` Ship Gate):** SQL OLAP Suite (`ROLLUP`, `CUBE`, `GROUPING()`, window functions) + BI Dashboard
- **Stages 6–8 (`v2`):** Extended Fact Table, Conformal SLA Decision Engine, SHAP, FastAPI, MLflow, Drift Monitoring

## Local Quickstart (Stage 1)

1. Copy `.env.example` to `.env` (adjust `POSTGRES_PORT` or `OLIST_DATA_DIR` if needed).
2. Extract the 9 Olist Kaggle CSVs (`olistbr/brazilian-ecommerce`) into `data/raw/archive/`.
3. Start PostgreSQL 16:
   ```powershell
   docker compose up -d
   ```
4. Create a virtual environment and install dependencies (include `eda` extra to regenerate the PDF report):
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -e ".[dev,eda]"
   ```
5. Run the Stage 1 pipeline (`raw_oltp` -> Taniar & Rahayu Ch. 20.1 audit -> `dq.quarantine` -> `clean_oltp`):
   ```powershell
   python -m parcel_sla.stage1_ingest
   python -m parcel_sla.stage1_audit
   python -m parcel_sla.stage1_dq
   python -m parcel_sla.stage1_clean
   ```
6. Regenerate the Stage 1 Attribute-Level EDA PDF report ([docs/reports/stage1_attribute_eda.pdf](docs/reports/stage1_attribute_eda.pdf), grounded in Taniar & Rahayu §20.2.3–§20.2.5):
   ```powershell
   python -m parcel_sla.stage1_eda_report
   ```
7. Run verification tests and linter (CI deterministic suite or full local dataset suite):
   ```powershell
   pytest -v -m "not local_olist"   # Deterministic unit + isolated PostgreSQL pipeline & hygiene suite
   pytest -v                        # Full suite including 1.55M-row local Olist reconciliation
   ruff check src tests
   ```

## For Later

- **Databricks Lakehouse Migration (Post-`v1` / Post-`v2` Bonus Track):** Once the core PostgreSQL Data Warehouse and ML decision engine are settled, add a `databricks/` migration track on **Databricks Free Edition** porting the Medallion layers (`raw_oltp` -> **Bronze**, `clean_oltp` + `dq.quarantine` -> **Silver**, `dw` Star Schema + SCD Type 2 via Delta `MERGE` + OLAP queries -> **Gold**) into Unity Catalog Delta tables, saved Databricks SQL queries, and a multi-task **Lakeflow Job** (exported as a Databricks Asset Bundle YAML) — documenting concrete PostgreSQL-to-Spark SQL dialect and architecture trade-offs.
