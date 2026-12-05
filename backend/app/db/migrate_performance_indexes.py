"""
Idempotent Performance Index & Real-Time Event Table Migration for Nexus ERP.

Adds targeted B-tree indexes strictly aligned with actual query patterns observed
in the performance audit, and ensures `nexus_admin.realtime_events` exists.
Safe to run repeatedly (`CREATE INDEX IF NOT EXISTS`).
"""

import logging
from sqlalchemy import text

from app.db.session import engine
from app.models.realtime import RealtimeEvent

logger = logging.getLogger("nexus.migrate.perf")

INDEX_DDLS = [
    # Purchase Request queries (order by id, filter by status / pr_no)
    "CREATE INDEX IF NOT EXISTS idx_purchase_request_pr_no ON nexus_purchase.purchase_request (pr_no);",
    "CREATE INDEX IF NOT EXISTS idx_purchase_request_status ON nexus_purchase.purchase_request (status);",
    # Purchase RFQ / PO queries (batch lookup by pr_no + vendor, rfq_id, status)
    "CREATE INDEX IF NOT EXISTS idx_purchase_pr_vendor ON nexus_purchase.purchase (pr_no, supply_vendor_name);",
    "CREATE INDEX IF NOT EXISTS idx_purchase_rfq_id ON nexus_purchase.purchase (rfq_id);",
    # Accounts Bank ordering (voucher_date DESC NULLS LAST, bank_id DESC)
    "CREATE INDEX IF NOT EXISTS idx_accounts_bank_voucher_date ON nexus_accounts.bank (voucher_date DESC NULLS LAST, bank_id DESC);",
    # Commercial / Project lookup patterns
    "CREATE INDEX IF NOT EXISTS idx_telecom_project_po_site ON nexus_project.telecom_project (po_no, site_id);",
    # Master GBPA lookup patterns
    "CREATE INDEX IF NOT EXISTS idx_indus_gbpa_item_code ON nexus_master.indus_customer_gbpa (item_code);",
]


def run_migration() -> dict:
    created = []
    skipped = []

    # 1. Ensure realtime_events table + indexes exist in nexus_admin
    RealtimeEvent.__table__.create(bind=engine, checkfirst=True)
    created.append("nexus_admin.realtime_events")

    # 2. Apply targeted performance indexes safely (skip if table/column differs)
    with engine.connect() as conn:
        for ddl in INDEX_DDLS:
            try:
                conn.execute(text(ddl))
                conn.commit()
                created.append(ddl.split("EXISTS ")[1].split(" ON ")[0].strip())
            except Exception as exc:
                conn.rollback()
                skipped.append((ddl, str(exc).splitlines()[0]))

    return {"created_or_verified": created, "skipped": skipped}


if __name__ == "__main__":
    result = run_migration()
    print("Migration result:", result)
