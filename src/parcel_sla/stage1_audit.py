"""Stage 1 (Step 3): Run the Taniar & Rahayu (2021) Ch. 20.1 dirty data audit on `raw_oltp`."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import psycopg

from parcel_sla.config import REPO_ROOT, Settings, load_settings
from parcel_sla.db import get_connection

AUDIT_SQL_PATH = REPO_ROOT / "sql" / "stage1" / "02_audit_dirty_data.sql"


@dataclass(frozen=True)
class AuditFinding:
    """Single rule result from Taniar & Rahayu's Data Warehousing and Analytics Ch. 20.1."""

    error_class: str
    textbook_ref: str
    rule_code: str
    table_name: str
    defect_count: int
    description: str


def run_dirty_data_audit(
    conn: psycopg.Connection,
    sql_path: Path = AUDIT_SQL_PATH,
) -> list[AuditFinding]:
    """Execute `02_audit_dirty_data.sql` and return structured findings."""
    if not sql_path.exists():
        raise FileNotFoundError(f"Audit SQL file not found: {sql_path}")
    query = sql_path.read_text(encoding="utf-8")
    with conn.cursor() as cur:
        cur.execute(query)
        rows = cur.fetchall()
    return [
        AuditFinding(
            error_class=str(row[0]),
            textbook_ref=str(row[1]),
            rule_code=str(row[2]),
            table_name=str(row[3]),
            defect_count=int(row[4]),
            description=str(row[5]),
        )
        for row in rows
    ]


def print_audit_report(findings: list[AuditFinding]) -> None:
    """Print the Ch. 20.1 dirty data scorecard to stdout."""
    header = (
        f"{'Error Class':20s} {'Ref':17s} {'Rule Code':28s} "
        f"{'Table':24s} {'Count':>10s}"
    )
    print(header)
    print("-" * len(header))
    triggered = 0
    for f in findings:
        if f.defect_count > 0:
            triggered += 1
        print(
            f"{f.error_class:20s} {f.textbook_ref:17s} {f.rule_code:28s} "
            f"{f.table_name:24s} {f.defect_count:>10,d}"
        )
    print("-" * len(header))
    print(f"Rules evaluated: {len(findings)} | Rules with defects > 0: {triggered}")


def main(settings: Settings | None = None) -> None:
    cfg = settings if settings is not None else load_settings()
    with get_connection(cfg) as conn:
        findings = run_dirty_data_audit(conn)
    print_audit_report(findings)


if __name__ == "__main__":
    main()
