"""Tests for Stage 1 Step 4a: `dq.quarantine` and `dq.audit_summary` reconciliation."""

from __future__ import annotations

import pytest

from parcel_sla.config import load_settings
from parcel_sla.db import get_connection
from parcel_sla.stage1_audit import run_dirty_data_audit
from parcel_sla.stage1_dq import build_dq_quarantine, fetch_audit_summary

pytestmark = pytest.mark.local_olist

VALID_ACTIONS = {
    "quarantined_from_sla",
    "dropped_invalid_coord",
    "standardized",
    "flagged_keep_for_finance",
}


def test_dq_audit_summary_reconciles_100_percent_with_audit_sql() -> None:
    """Every triggered rule in 02_audit_dirty_data.sql must match dq.audit_summary exactly."""
    settings = load_settings()
    with get_connection(settings) as conn:
        triggered_audit = {
            f.rule_code: f.defect_count
            for f in run_dirty_data_audit(conn)
            if f.defect_count > 0
        }
        dq_summary = {row.rule_code: row.total_affected_rows for row in fetch_audit_summary(conn)}

    assert dq_summary == triggered_audit


def test_dq_audit_summary_matches_quarantine_aggregates() -> None:
    settings = load_settings()
    with get_connection(settings) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT
                rule_code,
                COUNT(*)::bigint AS entries,
                SUM(affected_rows)::bigint AS affected
            FROM dq.quarantine
            GROUP BY rule_code
            """
        )
        from_quarantine = {r[0]: (int(r[1]), int(r[2])) for r in cur.fetchall()}

        cur.execute(
            """
            SELECT rule_code, quarantine_entries, total_affected_rows
            FROM dq.audit_summary
            """
        )
        from_summary = {r[0]: (int(r[1]), int(r[2])) for r in cur.fetchall()}

    assert from_summary == from_quarantine


def test_dq_quarantine_evidence_and_governance_actions_are_valid() -> None:
    settings = load_settings()
    with get_connection(settings) as conn, conn.cursor() as cur:
        cur.execute("SELECT DISTINCT action_taken FROM dq.quarantine")
        actions = {r[0] for r in cur.fetchall()}
        assert actions <= VALID_ACTIONS
        assert len(actions) == len(VALID_ACTIONS)

        cur.execute(
            """
            SELECT COUNT(*)
            FROM dq.quarantine
            WHERE btrim(record_key) = ''
               OR jsonb_typeof(detail_json) <> 'object'
               OR detail_json = '{}'::jsonb
            """
        )
        invalid_rows = cur.fetchone()[0]
        assert invalid_rows == 0


def test_build_dq_quarantine_is_idempotent() -> None:
    """Re-running 03_build_dq_quarantine.sql must produce identical counts (no duplication)."""
    settings = load_settings()
    with get_connection(settings) as conn:
        before = fetch_audit_summary(conn)
        after = build_dq_quarantine(conn)

    assert after == before
