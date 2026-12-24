"""Stage 1 (Step 4a): Build and populate `dq.quarantine` and `dq.audit_summary`."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import psycopg

from parcel_sla.config import REPO_ROOT, Settings, load_settings
from parcel_sla.db import execute_sql_file, get_connection

DQ_QUARANTINE_SQL_PATH = REPO_ROOT / "sql" / "stage1" / "03_build_dq_quarantine.sql"


@dataclass(frozen=True)
class AuditSummaryRow:
    """One aggregated row from `dq.audit_summary`."""

    error_class: str
    textbook_ref: str
    rule_code: str
    table_name: str
    action_taken: str
    quarantine_entries: int
    total_affected_rows: int


def build_dq_quarantine(
    conn: psycopg.Connection,
    sql_path: Path = DQ_QUARANTINE_SQL_PATH,
) -> list[AuditSummaryRow]:
    """Execute `03_build_dq_quarantine.sql` atomically and return `dq.audit_summary`."""
    execute_sql_file(conn, sql_path)
    conn.commit()
    return fetch_audit_summary(conn)


def fetch_audit_summary(conn: psycopg.Connection) -> list[AuditSummaryRow]:
    """Read the current `dq.audit_summary` ordered by error class and affected rows."""
    query = """
        SELECT
            error_class,
            textbook_ref,
            rule_code,
            table_name,
            action_taken,
            quarantine_entries,
            total_affected_rows
        FROM dq.audit_summary
        ORDER BY error_class, total_affected_rows DESC, rule_code
    """
    with conn.cursor() as cur:
        cur.execute(query)
        rows = cur.fetchall()
    return [
        AuditSummaryRow(
            error_class=str(r[0]),
            textbook_ref=str(r[1]),
            rule_code=str(r[2]),
            table_name=str(r[3]),
            action_taken=str(r[4]),
            quarantine_entries=int(r[5]),
            total_affected_rows=int(r[6]),
        )
        for r in rows
    ]


def print_dq_summary(rows: list[AuditSummaryRow]) -> None:
    """Print the materialized `dq.audit_summary` table to stdout."""
    header = (
        f"{'Error Class':20s} {'Rule Code':28s} {'Action Taken':25s} "
        f"{'Entries':>8s} {'Affected':>10s}"
    )
    print(header)
    print("-" * len(header))
    total_entries = 0
    total_affected = 0
    for r in rows:
        total_entries += r.quarantine_entries
        total_affected += r.total_affected_rows
        print(
            f"{r.error_class:20s} {r.rule_code:28s} {r.action_taken:25s} "
            f"{r.quarantine_entries:>8,d} {r.total_affected_rows:>10,d}"
        )
    print("-" * len(header))
    print(
        f"{'TOTAL (' + str(len(rows)) + ' rules)':20s} {'':28s} {'':25s} "
        f"{total_entries:>8,d} {total_affected:>10,d}"
    )


def main(settings: Settings | None = None) -> None:
    cfg = settings if settings is not None else load_settings()
    with get_connection(cfg) as conn:
        summary = build_dq_quarantine(conn)
    print_dq_summary(summary)


if __name__ == "__main__":
    main()
