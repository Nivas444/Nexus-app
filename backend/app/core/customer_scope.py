"""
Centralized Customer Data Isolation Helper for Nexus ERP.

Single source of truth for:
- Validating `customer_id` against `nexus_master.customer` (rejects forged/non-existent IDs).
- Resolving canonical `(customer_id, customer_name)` without falling back to another customer.
- Applying strict `customer_id` SQL filters on all 5 customer sub-pages (Site, GBPA, Infra, Projects, ESH).
- Enforcing record ownership on GET/{id}, PUT/{id}, DELETE/{id} (HTTP 403 on cross-customer access).
"""

from __future__ import annotations

import re
from typing import Optional, Tuple

from fastapi import HTTPException, status
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.models.customer import Customer


def _normalize_name(val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (val or "").strip().lower())


def resolve_customer_scope(
    db: Session,
    *,
    customer_id: Optional[int] = None,
    customer_name: Optional[str] = None,
    require_customer: bool = False,
) -> Tuple[Optional[int], Optional[str]]:
    """
    Validate and resolve `(customer_id, canonical_customer_name)`.

    - If `customer_id` is provided: MUST exist in `nexus_master.customer` (else HTTP 404).
    - If only `customer_name` is provided: attempts to match an existing customer in
      `nexus_master.customer`; if matched, returns `(cust.customer_id, cust.customer_name)`.
      NEVER falls back to 'Indus Tower Ltd' or any other customer.
    - If `require_customer=True` and neither resolves to a valid customer, raises HTTP 400.
    """
    if customer_id is not None:
        cust = db.query(Customer).filter(Customer.customer_id == int(customer_id)).first()
        if not cust:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Customer with ID {customer_id} not found.",
            )
        return int(cust.customer_id), (cust.customer_name or cust.legal_name or "").strip()

    if customer_name and str(customer_name).strip():
        clean = str(customer_name).strip()
        if clean.lower() not in ("undefined", "null", "none"):
            if clean.isdigit():
                cust = db.query(Customer).filter(Customer.customer_id == int(clean)).first()
                if cust:
                    return int(cust.customer_id), (cust.customer_name or cust.legal_name or "").strip()
            cust = (
                db.query(Customer)
                .filter(
                    or_(
                        func.lower(func.trim(Customer.customer_name)) == clean.lower(),
                        func.lower(func.trim(Customer.customer_code)) == clean.lower(),
                    )
                )
                .first()
            )
            if not cust:
                # Space/hyphen normalized fallback (e.g., 'Indus-PDY' -> 'Indus - PDY', 'Indus Tower Ltd' -> 'Indus Towers Ltd')
                norm_target = _normalize_name(clean)
                all_custs = db.query(Customer.customer_id, Customer.customer_name).all()
                for cid, cname in all_custs:
                    if not cname:
                        continue
                    norm_c = _normalize_name(cname)
                    if norm_c == norm_target or (
                        norm_target == "industowerltd" and norm_c == "industowersltd"
                    ):
                        return int(cid), cname.strip()
            else:
                return int(cust.customer_id), (cust.customer_name or "").strip()
            return None, clean

    if require_customer:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A valid customer_id is required for this operation.",
        )
    return None, None


def apply_customer_filter(
    query,
    model,
    db: Session,
    *,
    customer_id: Optional[int] = None,
    customer_name: Optional[str] = None,
    name_attr: str = "customer_name",
):
    """
    Apply strict customer isolation filter to a SQLAlchemy query.
    - When `customer_id` is resolved, filters strictly by `model.customer_id == resolved_id`.
    - Never returns records belonging to another customer.
    """
    resolved_id, resolved_name = resolve_customer_scope(
        db,
        customer_id=customer_id,
        customer_name=customer_name,
        require_customer=False,
    )
    if resolved_id is not None and hasattr(model, "customer_id"):
        return query.filter(model.customer_id == resolved_id)
    if resolved_name and hasattr(model, name_attr):
        col = getattr(model, name_attr)
        return query.filter(func.lower(func.trim(col)) == resolved_name.strip().lower())
    return query


def verify_customer_ownership(
    record,
    expected_customer_id: Optional[int],
    resource_label: str = "record",
) -> None:
    """
    Prevent cross-customer read/update/delete by verifying `record.customer_id == expected_customer_id`
    whenever `expected_customer_id` is supplied. Raises HTTP 403 Forbidden on mismatch.
    """
    if expected_customer_id is None or record is None:
        return
    rec_cid = getattr(record, "customer_id", None)
    if rec_cid is None or int(rec_cid) != int(expected_customer_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Access forbidden: this {resource_label} does not belong to customer ID {expected_customer_id}.",
        )
