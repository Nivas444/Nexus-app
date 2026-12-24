import math
from decimal import Decimal
from typing import Optional, Dict, Any
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.customer_scope import resolve_customer_scope, verify_customer_ownership
from app.repositories.indus_gbpa_repository import IndusGbpaRepository
from app.models.indus_gbpa import IndusCustomerGbpa
from app.schemas.indus_gbpa import (
    IndusGbpaCreate,
    IndusGbpaUpdate,
    IndusGbpaResponse,
    IndusGbpaListResponse
)

def _parse_numeric(val: Any) -> Optional[Decimal]:
    if val is None:
        return None
    if isinstance(val, (int, float, Decimal)):
        return Decimal(str(val))
    if isinstance(val, str):
        cleaned = val.replace(",", "").replace("%", "").replace("₹", "").strip()
        if not cleaned:
            return None
        try:
            return Decimal(cleaned)
        except Exception:
            return None
    return None

def _parse_bool(val: Any) -> bool:
    if val is None:
        return False
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        cleaned = val.strip().lower()
        return cleaned in ("true", "1", "active", "yes", "t")
    return False

def _format_rate(val: Any) -> str:
    if val is None:
        return "0.00"
    try:
        return f"{float(val):.2f}"
    except Exception:
        return str(val)

def _format_gbpa_response(item: IndusCustomerGbpa) -> IndusGbpaResponse:
    rate_str = _format_rate(item.rate)
    budget_pct_str = f"{float(item.budget_percentage):.0f}" if item.budget_percentage is not None else ""
    budget_amt_str = _format_rate(item.budget_amount) if item.budget_amount is not None else ""
    ns_bool = bool(item.non_standard) if item.non_standard is not None else False

    return IndusGbpaResponse(
        item_id=item.item_id,
        id=item.item_id,
        company_name=item.company_name,
        customer_id=getattr(item, "customer_id", None),
        customer_name=item.customer_name,
        item_code=item.item_code,
        itemCode=item.item_code,
        item_name=item.item_name,
        itemName=item.item_name,
        productName=item.item_name,
        item_description=item.item_description,
        itemDescription=item.item_description,
        productDescription=item.item_description,
        item_type=item.item_type,
        itemType=item.item_type,
        productType=item.item_type,
        hsn_sac=item.hsn_sac,
        hsnSacType=item.hsn_sac,
        hsn_sac_code=item.hsn_sac_code,
        hsnSacCode=item.hsn_sac_code,
        uom=item.uom or "Pcs",
        rate=rate_str,
        activeRate=rate_str,
        gst_rate=item.gst_rate,
        budget_percentage=item.budget_percentage,
        budgetPercent=budget_pct_str,
        budget_amount=item.budget_amount,
        budgetAmount=budget_amt_str,
        status=item.status or "Active",
        non_standard=ns_bool,
        nonStandard=ns_bool,
        materials_enabled=True if item.materials_enabled is None else bool(item.materials_enabled),
        expenses_enabled=True if item.expenses_enabled is None else bool(item.expenses_enabled),
        infra_enabled=True if item.infra_enabled is None else bool(item.infra_enabled),
        infra_type=item.infra_type or "",
        created_at=item.created_at,
        updated_at=item.updated_at
    )

class IndusGbpaService:
    def __init__(self, db: Session):
        self.db = db
        self.repo = IndusGbpaRepository(db)

    def get_gbpa_list(
        self,
        page: int = 1,
        page_size: int = 100,
        search: Optional[str] = None,
        item_type: Optional[str] = None,
        status_filter: Optional[str] = None,
        sort_by: str = "item_id",
        sort_desc: bool = False,
        customer_id: Optional[int] = None,
        customer_name: Optional[str] = None
    ) -> IndusGbpaListResponse:
        skip = (page - 1) * page_size
        items, total = self.repo.list_items(
            skip=skip,
            limit=page_size,
            search=search,
            item_type=item_type,
            status_filter=status_filter,
            sort_by=sort_by,
            sort_desc=sort_desc,
            customer_id=customer_id,
            customer_name=customer_name if (customer_name and customer_name.strip()) else None
        )

        pages = math.ceil(total / page_size) if total > 0 else 1
        formatted_items = [_format_gbpa_response(item) for item in items]

        return IndusGbpaListResponse(
            items=formatted_items,
            total=total,
            page=page,
            page_size=page_size,
            pages=pages
        )

    def get_gbpa_by_id(self, item_id: int, customer_id: Optional[int] = None) -> IndusGbpaResponse:
        item = self.repo.get_by_id(item_id)
        if not item:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"GBPA Item with ID {item_id} not found."
            )
        verify_customer_ownership(item, customer_id, "GBPA item")
        return _format_gbpa_response(item)

    def create_gbpa(self, payload: IndusGbpaCreate) -> IndusGbpaResponse:
        resolved_cid, resolved_cname = resolve_customer_scope(
            self.db,
            customer_id=getattr(payload, "customer_id", None),
            customer_name=payload.customer_name,
        )
        target_customer = (resolved_cname or payload.customer_name or "").strip()
        # Check uniqueness of item_code if provided (scoped to customer)
        if payload.item_code and payload.item_code.strip():
            existing_code = self.repo.get_by_item_code(payload.item_code.strip(), customer_id=resolved_cid, customer_name=target_customer)
            if existing_code:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"GBPA Item Code '{payload.item_code.strip()}' already exists for {target_customer}."
                )

        # Check uniqueness of item_name if provided (scoped to customer)
        if payload.item_name and payload.item_name.strip():
            existing_name = self.repo.get_by_item_name(payload.item_name.strip(), customer_id=resolved_cid, customer_name=target_customer)
            if existing_name:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"GBPA Item Name '{payload.item_name.strip()}' already exists for {target_customer}."
                )

        item_dict = {
            "company_name": payload.company_name or "Nexus",
            "customer_id": resolved_cid,
            "customer_name": target_customer or None,
            "item_code": payload.item_code.strip() if payload.item_code else None,
            "item_name": payload.item_name.strip() if payload.item_name else None,
            "item_description": payload.item_description.strip() if payload.item_description else None,
            "item_type": payload.item_type.strip() if payload.item_type else "Capex",
            "hsn_sac": payload.hsn_sac.strip() if payload.hsn_sac else "HSN",
            "hsn_sac_code": payload.hsn_sac_code.strip() if payload.hsn_sac_code else None,
            "uom": payload.uom.strip() if payload.uom else "Pcs",
            "rate": _parse_numeric(payload.rate),
            "gst_rate": _parse_numeric(payload.gst_rate),
            "budget_percentage": _parse_numeric(payload.budget_percentage),
            "budget_amount": _parse_numeric(payload.budget_amount),
            "non_standard": _parse_bool(payload.non_standard if payload.non_standard is not None else payload.nonStandard),
            "materials_enabled": _parse_bool(payload.materials_enabled) if payload.materials_enabled is not None else True,
            "expenses_enabled": _parse_bool(payload.expenses_enabled) if payload.expenses_enabled is not None else True,
            "infra_enabled": _parse_bool(payload.infra_enabled) if payload.infra_enabled is not None else True,
            "infra_type": payload.infra_type.strip() if payload.infra_type else None,
            "status": payload.status.strip() if payload.status else "Active"
        }

        created = self.repo.create(item_dict)
        self._sync_gbpa_infra_to_project_db(
            item_name=created.item_name,
            item_code=created.item_code,
            item_description=created.item_description,
            uom=created.uom,
            infra_enabled=bool(created.infra_enabled),
            infra_type=created.infra_type,
        )
        return _format_gbpa_response(created)

    def update_gbpa(self, item_id: int, payload: IndusGbpaUpdate, customer_id: Optional[int] = None) -> IndusGbpaResponse:
        item = self.repo.get_by_id(item_id)
        if not item:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"GBPA Item with ID {item_id} not found."
            )
        verify_customer_ownership(item, customer_id or getattr(payload, "customer_id", None), "GBPA item")

        target_customer = (
            payload.customer_name.strip()
            if payload.customer_name and payload.customer_name.strip()
            else (item.customer_name or "Indus Tower Ltd").strip()
        )

        # Check uniqueness of item_code only if changed (scoped to customer)
        if payload.item_code and payload.item_code.strip():
            new_code = payload.item_code.strip()
            old_code = (item.item_code or "").strip()
            if new_code.lower() != old_code.lower():
                existing_code = self.repo.get_by_item_code(new_code, customer_name=target_customer)
                if existing_code and existing_code.item_id != item_id:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"GBPA Item Code '{new_code}' is already in use by another record."
                    )

        # Check uniqueness of item_name only if changed (scoped to customer)
        if payload.item_name and payload.item_name.strip():
            new_name = payload.item_name.strip()
            old_name = (item.item_name or "").strip()
            if new_name.lower() != old_name.lower():
                existing_name = self.repo.get_by_item_name(new_name, customer_name=target_customer)
                if existing_name and existing_name.item_id != item_id:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"GBPA Item Name '{new_name}' is already in use by another record."
                    )

        update_dict: Dict[str, Any] = {}
        if payload.company_name is not None:
            update_dict["company_name"] = payload.company_name.strip()
        if payload.customer_name is not None:
            update_dict["customer_name"] = payload.customer_name.strip()
        if payload.item_code is not None:
            update_dict["item_code"] = payload.item_code.strip() if payload.item_code else None
        if payload.item_name is not None:
            update_dict["item_name"] = payload.item_name.strip() if payload.item_name else None
        if payload.item_description is not None:
            update_dict["item_description"] = payload.item_description.strip() if payload.item_description else None
        if payload.item_type is not None:
            update_dict["item_type"] = payload.item_type.strip() if payload.item_type else None
        if payload.hsn_sac is not None:
            update_dict["hsn_sac"] = payload.hsn_sac.strip() if payload.hsn_sac else None
        if payload.hsn_sac_code is not None:
            update_dict["hsn_sac_code"] = payload.hsn_sac_code.strip() if payload.hsn_sac_code else None
        if payload.uom is not None:
            update_dict["uom"] = payload.uom.strip() if payload.uom else None
        if payload.rate is not None:
            update_dict["rate"] = _parse_numeric(payload.rate)
        if payload.gst_rate is not None:
            update_dict["gst_rate"] = _parse_numeric(payload.gst_rate)
        if payload.budget_percentage is not None:
            update_dict["budget_percentage"] = _parse_numeric(payload.budget_percentage)
        if payload.budget_amount is not None:
            update_dict["budget_amount"] = _parse_numeric(payload.budget_amount)
        if payload.status is not None:
            update_dict["status"] = payload.status.strip() if payload.status else "Active"
        if payload.non_standard is not None or payload.nonStandard is not None:
            ns_val = payload.non_standard if payload.non_standard is not None else payload.nonStandard
            update_dict["non_standard"] = _parse_bool(ns_val)
        if payload.materials_enabled is not None:
            update_dict["materials_enabled"] = _parse_bool(payload.materials_enabled)
        if payload.expenses_enabled is not None:
            update_dict["expenses_enabled"] = _parse_bool(payload.expenses_enabled)
        if payload.infra_enabled is not None:
            update_dict["infra_enabled"] = _parse_bool(payload.infra_enabled)
        old_item_name = (item.item_name or "").strip()
        if payload.infra_type is not None:
            update_dict["infra_type"] = payload.infra_type.strip() if payload.infra_type else None
        elif payload.infra_enabled is False:
            update_dict["infra_type"] = None

        updated = self.repo.update(item_id, update_dict)
        self._sync_gbpa_infra_to_project_db(
            item_name=updated.item_name,
            item_code=updated.item_code,
            item_description=updated.item_description,
            uom=updated.uom,
            infra_enabled=bool(updated.infra_enabled),
            infra_type=updated.infra_type,
            old_item_name=old_item_name,
        )
        return _format_gbpa_response(updated)

    def _sync_gbpa_infra_to_project_db(
        self,
        item_name: Optional[str],
        item_code: Optional[str],
        item_description: Optional[str],
        uom: Optional[str],
        infra_enabled: bool,
        infra_type: Optional[str],
        old_item_name: Optional[str] = None,
        customer_name: Optional[str] = None,
    ) -> None:
        """
        Propagates GBPA infra_type changes (STN / SRN / STN / SRN) to Project DB `indus_project_infra`
        so both Projects -> Infra (Doc Type column) and Project Login -> STN/SRN stay immediately in sync.
        """
        clean_name = str(item_name or "").strip()
        clean_old = str(old_item_name or "").strip()
        clean_code = str(item_code or "").strip()
        raw_type = str(infra_type or "").strip().upper()
        if raw_type in ("STN/SRN", "STN / SRN", "STN, SRN", "STN & SRN", "BOTH"):
            clean_type = "STN / SRN"
        elif raw_type in ("STN", "SRN"):
            clean_type = raw_type
        else:
            clean_type = None
        if not infra_enabled:
            clean_type = None
        if not clean_name and not clean_code:
            return

        # Resolve actual user-uploaded/typed infra_category from indus_customer_gbpa_infra (strip any ' - <suffix>' from item_name)
        resolved_cat = clean_name
        try:
            from app.models.indus_gbpa_infra import IndusCustomerGbpaInfra
            from sqlalchemy import func as _func
            gi_row = self.db.query(IndusCustomerGbpaInfra.infra_category).filter(
                _func.lower(_func.trim(IndusCustomerGbpaInfra.item_name)) == clean_name.lower()
            ).first()
            if gi_row and gi_row[0] and str(gi_row[0]).strip():
                resolved_cat = str(gi_row[0]).strip()
            elif " - " in resolved_cat:
                resolved_cat = resolved_cat.split(" - ", 1)[0].strip()
        except Exception:
            if " - " in resolved_cat:
                resolved_cat = resolved_cat.split(" - ", 1)[0].strip()

        try:
            from decimal import Decimal
            from sqlalchemy import func, or_
            from app.db.session import ProjectSessionLocal
            from app.models.commercial_project import IndusProjectInfra, TelecomIndusPo

            pdb = ProjectSessionLocal()
            try:
                # 1. Update document_type / infra_type on existing indus_project_infra rows for this item
                name_filters = []
                if resolved_cat:
                    name_filters.append(func.lower(func.trim(IndusProjectInfra.infra_category)) == resolved_cat.lower())
                if clean_name and clean_name.lower() != resolved_cat.lower():
                    name_filters.append(func.lower(func.trim(IndusProjectInfra.infra_category)) == clean_name.lower())
                if clean_old and clean_old.lower() not in (clean_name.lower(), resolved_cat.lower()):
                    name_filters.append(func.lower(func.trim(IndusProjectInfra.infra_category)) == clean_old.lower())

                existing_rows = []
                if name_filters:
                    existing_rows = pdb.query(IndusProjectInfra).filter(or_(*name_filters)).all()
                    for er in existing_rows:
                        er.document_type = clean_type
                        er.infra_type = clean_type
                        if resolved_cat and er.infra_category != resolved_cat:
                            er.infra_category = resolved_cat

                # 2. If infra_enabled & STN/SRN, ensure rows exist for matching PO lines (or standalone GBPA item)
                if infra_enabled and clean_type in ("STN", "SRN", "STN / SRN"):
                    matched_po_lines = []
                    if clean_code:
                        matched_po_lines = (
                            pdb.query(TelecomIndusPo)
                            .filter(func.lower(func.trim(TelecomIndusPo.item_code)) == clean_code.lower())
                            .all()
                        )

                    existing_keys = {
                        (
                            str(er.po_no or "").strip().lower(),
                            str(er.site_id or "").strip().lower(),
                            str(er.infra_category or "").strip().lower(),
                        )
                        for er in existing_rows
                    }

                    if matched_po_lines:
                        for pl in matched_po_lines:
                            k = (
                                str(pl.po_no or "").strip().lower(),
                                str(pl.site_id or "").strip().lower(),
                                resolved_cat.lower(),
                            )
                            if k not in existing_keys:
                                existing_keys.add(k)
                                pdb.add(
                                    IndusProjectInfra(
                                        company_name="Nexus",
                                        customer_name=pl.customer_name or customer_name or "Indus Tower Ltd",
                                        po_no=pl.po_no,
                                        site_id=pl.site_id,
                                        document_type=clean_type,
                                        infra_category=resolved_cat,
                                        infra_description=item_description or resolved_cat,
                                        infra_type=clean_type,
                                        uom=uom or pl.uom or "Nos",
                                        qty=Decimal(str(pl.po_qty or 0)),
                                        status="BOQ Request Pending",
                                    )
                                )
                    elif not existing_rows:
                        pdb.add(
                            IndusProjectInfra(
                                company_name="Nexus",
                                customer_name=customer_name or "Indus Tower Ltd",
                                po_no=None,
                                site_id=None,
                                document_type=clean_type,
                                infra_category=resolved_cat,
                                infra_description=item_description or resolved_cat,
                                infra_type=clean_type,
                                uom=uom or "Nos",
                                qty=Decimal("0"),
                                status="BOQ Request Pending",
                            )
                        )

                pdb.commit()
            finally:
                pdb.close()
        except Exception:
            pass

    def delete_gbpa(self, item_id: int, customer_id: Optional[int] = None) -> Dict[str, Any]:
        item = self.repo.get_by_id(item_id)
        if not item:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"GBPA Item with ID {item_id} not found."
            )
        verify_customer_ownership(item, customer_id, "GBPA item")
        self.repo.delete(item_id)
        return {"success": True, "message": f"GBPA Item {item_id} deleted successfully."}

    def process_bulk_upload(self, file_content: bytes, filename: str = "", default_customer_id: Optional[int] = None, default_customer_name: Optional[str] = None) -> Dict[str, Any]:
        """Parses Excel or CSV content and bulk-inserts records into indus_customer_gbpa."""
        import re
        from app.core.bulk_upload_utils import extract_bulk_upload_rows
        resolved_default_cid, resolved_default_cname = resolve_customer_scope(
            self.db,
            customer_id=default_customer_id,
            customer_name=default_customer_name,
        )
        if resolved_default_cname:
            default_customer_name = resolved_default_cname

        GBPA_TEMPLATE_HEADERS_WITH_GST = [
            "Item Code", "Item Name", "ItemType", "Item Description",
            "Uom", "Rate", "HSN / SAC", "HSN / SAC Code", "GST", "Budget (%)",
            "Non-standard", "Expenses", "Materials", "Infra", "STN", "SRN",
        ]
        GBPA_TEMPLATE_HEADERS_WITH_STN_SRN = [
            "Item Code", "Item Name", "ItemType", "Item Description",
            "Uom", "Rate", "HSN / SAC", "HSN / SAC Code", "Budget (%)",
            "Non-standard", "Expenses", "Materials", "Infra", "STN", "SRN",
        ]
        GBPA_TEMPLATE_HEADERS_LEGACY = [
            "Item Code", "Item Name", "ItemType", "Item Description",
            "Uom", "Rate", "HSN / SAC", "HSN / SAC Code", "Budget (%)",
            "Non-standard", "Expenses", "Materials", "Infra",
        ]

        raw_headers, rows_dict_list = extract_bulk_upload_rows(
            file_content=file_content,
            filename=filename,
            template_label="GBPA",
            expected_header_sets=[
                GBPA_TEMPLATE_HEADERS_WITH_GST,
                GBPA_TEMPLATE_HEADERS_WITH_STN_SRN,
                GBPA_TEMPLATE_HEADERS_LEGACY,
            ],
        )

        def norm(h: str) -> str:
            return re.sub(r'[^a-zA-Z0-9]', '', str(h)).lower()

        from app.core.customer_scope import apply_customer_filter
        existing_q = self.db.query(IndusCustomerGbpa.item_code)
        if resolved_default_cid is not None or (resolved_default_cname or default_customer_name):
            existing_q = apply_customer_filter(
                existing_q,
                IndusCustomerGbpa,
                self.db,
                customer_id=resolved_default_cid,
                customer_name=resolved_default_cname or default_customer_name,
            )
        existing_codes = {str(r[0]).strip().lower() for r in existing_q.all() if r[0] and str(r[0]).strip()}

        new_records = []
        row_errors = []
        error_rows = []
        seen_codes_in_file = set()
        total_data_rows = 0

        for idx, row in enumerate(rows_dict_list, start=2):
            if not any(v is not None and str(v).strip() != "" for v in row.values()):
                continue
            total_data_rows += 1
            try:
                def get_val(*keys: str, default: Any = None) -> Any:
                    for k in keys:
                        if k in row and row[k] is not None and str(row[k]).strip() != "":
                            return row[k]
                        k_norm = norm(k)
                        for rk, rv in row.items():
                            if rv is not None and str(rv).strip() != "" and norm(rk) == k_norm:
                                return rv
                    return default

                if default_customer_name and default_customer_name.strip():
                    cust_name = default_customer_name.strip()
                else:
                    cust_name = str(get_val("Customer", default="Indus Tower Ltd") or "Indus Tower Ltd").strip()
                item_code = str(get_val("Item Code", "ItemCode", default="") or "").strip()
                item_name = str(get_val("Item Name", "ItemName", default="") or "").strip()
                if not item_code and not item_name:
                    item_code = f"GBPA-{idx:04d}"
                    item_name = f"GBPA Item {idx}"
                elif not item_name:
                    item_name = item_code
                elif not item_code:
                    item_code = f"GBPA-{idx:04d}"

                code_key = item_code.lower()
                if code_key in existing_codes:
                    msg = f"Item Code '{item_code}' already exists for this customer."
                    row_errors.append(f"Row {idx}: {msg}")
                    error_rows.append({
                        **{h: str(get_val(h, default="") or "").strip() for h in GBPA_TEMPLATE_HEADERS_WITH_GST},
                        "Error Remarks": msg,
                    })
                    continue
                if code_key in seen_codes_in_file:
                    msg = f"Duplicate Item Code '{item_code}' within uploaded file."
                    row_errors.append(f"Row {idx}: {msg}")
                    error_rows.append({
                        **{h: str(get_val(h, default="") or "").strip() for h in GBPA_TEMPLATE_HEADERS_WITH_GST},
                        "Error Remarks": msg,
                    })
                    continue
                seen_codes_in_file.add(code_key)

                item_type = str(get_val("ItemType", "Item Type", default="Capex") or "Capex").strip()
                item_desc = str(get_val("Item Description", "Description", default="") or "").strip() or item_name
                uom = str(get_val("Uom", "UOM", default="Pcs") or "Pcs").strip()
                
                rate_val = _parse_numeric(get_val("Rate", default="0"))
                hsn_sac = str(get_val("HSN / SAC", "HSN/SAC", "HSN_SAC", default="HSN") or "HSN").strip()
                hsn_sac_code = str(get_val("HSN / SAC Code", "HSN/SAC Code", "HSN Code", default="") or "").strip()
                gst_rate_val = _parse_numeric(get_val("GST", "GST (%)", "GST Rate", default=None))
                
                budget_pct = _parse_numeric(get_val("Budget (%)", "Budget %", "Budget Percentage", default=None))
                budget_amt = None
                if rate_val is not None and budget_pct is not None:
                    budget_amt = (rate_val * budget_pct / Decimal("100")).quantize(Decimal("0.01"))
                ns_val = get_val("Non-standard", "Non-Standard", "Non Standard", "non_standard", "nonstandard", default=None)
                non_standard_bool = _parse_bool(ns_val) if ns_val is not None else False
                exp_val = get_val("Expenses", "expenses_enabled", default=None)
                expenses_enabled_bool = _parse_bool(exp_val) if exp_val is not None else False
                mat_val = get_val("Materials", "materials_enabled", default=None)
                materials_enabled_bool = _parse_bool(mat_val) if mat_val is not None else False
                inf_val = get_val("Infra", "infra_enabled", default=None)
                infra_enabled_bool = _parse_bool(inf_val) if inf_val is not None else False
                stn_val = get_val("STN", "stn", default=None)
                srn_val = get_val("SRN", "srn", default=None)
                stn_bool = _parse_bool(stn_val) if stn_val is not None else False
                srn_bool = _parse_bool(srn_val) if srn_val is not None else False

                if stn_bool and srn_bool:
                    infra_type_val = "STN / SRN"
                elif stn_bool:
                    infra_type_val = "STN"
                elif srn_bool:
                    infra_type_val = "SRN"
                else:
                    infra_type_val = None

                if infra_type_val and not infra_enabled_bool:
                    infra_enabled_bool = True

                gbpa_record = IndusCustomerGbpa(
                    company_name="Nexus",
                    customer_id=resolved_default_cid,
                    customer_name=resolved_default_cname or cust_name,
                    item_code=item_code,
                    item_name=item_name,
                    item_description=item_desc,
                    item_type=item_type,
                    hsn_sac=hsn_sac,
                    hsn_sac_code=hsn_sac_code if hsn_sac_code else None,
                    uom=uom,
                    rate=rate_val,
                    gst_rate=gst_rate_val,
                    budget_percentage=budget_pct,
                    budget_amount=budget_amt,
                    non_standard=non_standard_bool,
                    expenses_enabled=expenses_enabled_bool,
                    materials_enabled=materials_enabled_bool,
                    infra_enabled=infra_enabled_bool,
                    infra_type=infra_type_val,
                    status="Active"
                )
                new_records.append(gbpa_record)
            except Exception as e:
                row_errors.append(f"Row {idx}: {str(e)}")
                error_rows.append({
                    **{h: "" for h in GBPA_TEMPLATE_HEADERS_WITH_GST},
                    "Error Remarks": str(e),
                })

        if total_data_rows == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Uploaded file contains no data rows."
            )

        imported_count = 0
        if new_records:
            try:
                self.repo.bulk_create(new_records)
                imported_count = len(new_records)
            except Exception as e:
                self.db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Database error during bulk insert: {str(e)}"
                )

        # Propagate STN/SRN Doc Type to Project DB indus_project_infra for Infra page sync
        for rec in new_records:
            if rec.infra_enabled and rec.infra_type:
                self._sync_gbpa_infra_to_project_db(
                    item_name=rec.item_name,
                    item_code=rec.item_code,
                    item_description=rec.item_description,
                    uom=rec.uom,
                    infra_enabled=bool(rec.infra_enabled),
                    infra_type=rec.infra_type,
                    customer_name=rec.customer_name,
                )

        error_count = len(error_rows)
        if error_count == 0:
            msg = f"Successfully imported {imported_count} GBPA record(s)."
        elif imported_count > 0:
            msg = f"Imported {imported_count} GBPA record(s) with {error_count} error row(s)."
        else:
            msg = f"Upload rejected: {error_count} duplicate/error row(s) found."

        return {
            "success": (error_count == 0),
            "message": msg,
            "imported_count": imported_count,
            "total_count": total_data_rows,
            "total_rows": total_data_rows,
            "error_count": error_count,
            "errors": row_errors,
            "template_headers": GBPA_TEMPLATE_HEADERS_WITH_GST,
            "error_rows": error_rows,
        }


