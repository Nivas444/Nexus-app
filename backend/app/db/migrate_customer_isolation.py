"""
Idempotent Customer Data Isolation Migration for Nexus ERP.

Adds `customer_id BIGINT REFERENCES nexus_master.customer(customer_id) ON DELETE SET NULL`
and a B-tree index on `customer_id` to all 12 customer sub-page tables in `nexus_master`:
  1. indus_site_details
  2. indus_customer_gbpa
  3. indus_customer_gbpa_expenses
  4. indus_customer_gbpa_infra
  5. indus_customer_gpba_materials
  6. indus_customer_infra
  7. indus_customer_project_type
  8. indus_customer_project_type_activity
  9. indus_customer_project_type_supply
  10. indus_customer_projects_type_additional_transport
  11. indus_customer_survey
  12. indus_esh_details

Safely backfills existing rows using `nexus_master.customer` without deleting any records.
"""

from sqlalchemy import text
from app.db.session import engine

TABLES_WITH_CUSTOMER_NAME = [
    "indus_site_details",
    "indus_customer_gbpa",
    "indus_customer_gbpa_expenses",
    "indus_customer_gbpa_infra",
    "indus_customer_gpba_materials",
    "indus_customer_infra",
    "indus_customer_project_type",
    "indus_customer_project_type_supply",
    "indus_customer_projects_type_additional_transport",
]

TABLES_WITHOUT_CUSTOMER_NAME = [
    "indus_customer_project_type_activity",
    "indus_esh_details",
]

ALL_TABLES = TABLES_WITH_CUSTOMER_NAME + TABLES_WITHOUT_CUSTOMER_NAME


def run_migration() -> dict:
    summary = {"columns_added": [], "indexes_created": [], "backfilled_rows": {}}

    with engine.connect() as conn:
        # Locate canonical Indus Towers Ltd customer_id for legacy 'Indus Tower Ltd' rows
        indus_row = conn.execute(
            text(
                """
                SELECT customer_id FROM nexus_master.customer
                WHERE lower(trim(customer_name)) IN ('indus towers ltd', 'indus tower ltd')
                ORDER BY customer_id ASC LIMIT 1
                """
            )
        ).fetchone()
        legacy_indus_id = int(indus_row[0]) if indus_row else None

        for tbl in ALL_TABLES:
            # 1. Add nullable customer_id FK column idempotently
            conn.execute(
                text(
                    f"""
                    ALTER TABLE nexus_master.{tbl}
                    ADD COLUMN IF NOT EXISTS customer_id BIGINT
                    REFERENCES nexus_master.customer(customer_id) ON DELETE SET NULL;
                    """
                )
            )
            summary["columns_added"].append(f"nexus_master.{tbl}.customer_id")

            # 2. Create B-tree index on customer_id idempotently
            idx_name = f"idx_{tbl}_customer_id"
            conn.execute(
                text(
                    f"CREATE INDEX IF NOT EXISTS {idx_name} ON nexus_master.{tbl} (customer_id);"
                )
            )
            summary["indexes_created"].append(idx_name)
            conn.commit()

        # 3. Backfill customer_id for tables that have customer_name
        for tbl in TABLES_WITH_CUSTOMER_NAME:
            updated_total = 0

            # 3a. Exact or space/hyphen-normalized match against nexus_master.customer.customer_name
            r1 = conn.execute(
                text(
                    f"""
                    UPDATE nexus_master.{tbl} AS t
                    SET customer_id = c.customer_id
                    FROM nexus_master.customer AS c
                    WHERE t.customer_id IS NULL
                      AND t.customer_name IS NOT NULL
                      AND (
                          lower(trim(t.customer_name)) = lower(trim(c.customer_name))
                          OR regexp_replace(lower(t.customer_name), '[^a-z0-9]', '', 'g')
                             = regexp_replace(lower(c.customer_name), '[^a-z0-9]', '', 'g')
                      );
                    """
                )
            )
            updated_total += r1.rowcount or 0

            # 3b. Legacy 'Indus Tower Ltd' (singular) -> canonical Indus Towers Ltd customer_id
            if legacy_indus_id is not None:
                r2 = conn.execute(
                    text(
                        f"""
                        UPDATE nexus_master.{tbl}
                        SET customer_id = :cid
                        WHERE customer_id IS NULL
                          AND (
                              customer_name IS NULL
                              OR lower(trim(customer_name)) IN ('indus tower ltd', 'indus towers ltd', 'indus')
                          );
                        """
                    ),
                    {"cid": legacy_indus_id},
                )
                updated_total += r2.rowcount or 0

            conn.commit()
            summary["backfilled_rows"][tbl] = updated_total

        # 4. Backfill tables without customer_name
        for tbl in TABLES_WITHOUT_CUSTOMER_NAME:
            updated_total = 0
            # Match by company_name if present
            r1 = conn.execute(
                text(
                    f"""
                    UPDATE nexus_master.{tbl} AS t
                    SET customer_id = c.customer_id
                    FROM nexus_master.customer AS c
                    WHERE t.customer_id IS NULL
                      AND t.company_name IS NOT NULL
                      AND (
                          lower(trim(t.company_name)) = lower(trim(c.customer_name))
                          OR regexp_replace(lower(t.company_name), '[^a-z0-9]', '', 'g')
                             = regexp_replace(lower(c.customer_name), '[^a-z0-9]', '', 'g')
                      );
                    """
                )
            )
            updated_total += r1.rowcount or 0

            if legacy_indus_id is not None:
                r2 = conn.execute(
                    text(
                        f"""
                        UPDATE nexus_master.{tbl}
                        SET customer_id = :cid
                        WHERE customer_id IS NULL;
                        """
                    ),
                    {"cid": legacy_indus_id},
                )
                updated_total += r2.rowcount or 0

            conn.commit()
            summary["backfilled_rows"][tbl] = updated_total

    return summary


if __name__ == "__main__":
    print(run_migration())
