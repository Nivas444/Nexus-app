from typing import Optional, Any, List, Dict
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.customer_scope import resolve_customer_scope, verify_customer_ownership
from app.repositories.indus_infra_repository import IndusInfraRepository
from app.schemas.indus_infra import (
    IndusInfraCreate,
    IndusInfraUpdate,
    IndusInfraResponse,
    IndusInfraListResponse
)

def _format_infra_response(item) -> IndusInfraResponse:
    comm_str = item.commissioning.isoformat() if item.commissioning else "No"
    return IndusInfraResponse(
        item_infrastructure_detail_id=item.item_infrastructure_detail_id,
        id=item.item_infrastructure_detail_id,
        company_name=item.company_name,
        customer_id=getattr(item, "customer_id", None),
        customer_name=item.customer_name,
        customerName=item.customer_name,
        item_code=item.item_code,
        infra_category=item.infra_category,
        infraCategory=item.infra_category,
        infra_description=item.infra_description,
        infraDescription=item.infra_description,
        uom=item.uom,
        make=item.make,
        commissioning=comm_str,
        i_map=item.i_map,
        iMap=item.i_map,
        status=item.status,
        created_at=item.created_at,
        updated_at=item.updated_at
    )

class IndusInfraService:
    def __init__(self, db: Session):
        self.db = db
        self.repo = IndusInfraRepository(db)

    def get_infra_list(
        self,
        page: int = 1,
        page_size: int = 100,
        search: Optional[str] = None,
        customer_id: Optional[int] = None,
        customer_name: Optional[str] = None,
        status_filter: Optional[str] = None,
        infra_category: Optional[str] = None,
        sort_by: str = "item_infrastructure_detail_id",
        sort_desc: bool = False
    ) -> IndusInfraListResponse:
        items, total, total_pages = self.repo.get_all(
            page=page,
            page_size=page_size,
            search=search,
            customer_id=customer_id,
            customer_name=customer_name,
            status=status_filter,
            infra_category=infra_category,
            sort_by=sort_by,
            sort_desc=sort_desc
        )

        formatted_items = [_format_infra_response(item) for item in items]

        return IndusInfraListResponse(
            items=formatted_items,
            total=total,
            page=page,
            page_size=page_size,
            total_pages=total_pages
        )

    def get_infra_by_id(self, item_id: int, customer_id: Optional[int] = None) -> IndusInfraResponse:
        item = self.repo.get_by_id(item_id)
        if not item:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Infrastructure record with ID {item_id} not found."
            )
        verify_customer_ownership(item, customer_id, "infrastructure record")
        return _format_infra_response(item)

    def create_infra(self, payload: IndusInfraCreate) -> IndusInfraResponse:
        cat = payload.infra_category or payload.infraCategory
        if not cat or not cat.strip():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Infra Category is required."
            )

        resolved_cid, _ = resolve_customer_scope(
            self.db,
            customer_id=getattr(payload, "customer_id", None),
            customer_name=payload.customer_name or payload.customerName,
        )
        desc = (payload.infra_description or payload.infraDescription or "").strip()
        if desc and self.repo.get_by_description(desc, customer_id=resolved_cid):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Infra Description '{desc}' already exists for this customer. Duplicate Infra Description is not allowed."
            )

        db_obj = self.repo.create(payload)
        return _format_infra_response(db_obj)

    def update_infra(self, item_id: int, payload: IndusInfraUpdate, customer_id: Optional[int] = None) -> IndusInfraResponse:
        db_obj = self.repo.get_by_id(item_id)
        if not db_obj:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Infrastructure record with ID {item_id} not found."
            )
        verify_customer_ownership(db_obj, customer_id or getattr(payload, "customer_id", None), "infrastructure record")

        desc = (payload.infra_description or payload.infraDescription or "").strip()
        if desc and self.repo.get_by_description(desc, exclude_id=item_id, customer_id=getattr(db_obj, "customer_id", None)):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Infra Description '{desc}' already exists for this customer. Duplicate Infra Description is not allowed."
            )

        updated_obj = self.repo.update(db_obj, payload)
        return _format_infra_response(updated_obj)

    def delete_infra(self, item_id: int, customer_id: Optional[int] = None) -> dict:
        db_obj = self.repo.get_by_id(item_id)
        if not db_obj:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Infrastructure record with ID {item_id} not found."
            )
        verify_customer_ownership(db_obj, customer_id, "infrastructure record")
        self.repo.delete(item_id)
        return {"success": True, "message": f"Infrastructure record {item_id} deleted successfully."}

    def process_bulk_upload(self, file_content: bytes, filename: str = "", default_customer_id: Optional[int] = None, default_customer_name: Optional[str] = None) -> dict:
        """Parses Excel or CSV content and bulk-inserts records into indus_customer_infra."""
        import re
        from app.models.indus_infra import IndusCustomerInfra
        from app.repositories.indus_infra_repository import parse_commissioning_value, resolve_customer_name, generate_next_infra_item_code
        from app.core.bulk_upload_utils import extract_bulk_upload_rows
        resolved_default_cid, resolved_default_cname = resolve_customer_scope(
            self.db,
            customer_id=default_customer_id,
            customer_name=default_customer_name,
        )
        if resolved_default_cname:
            default_customer_name = resolved_default_cname

        INFRA_TEMPLATE_HEADERS_CURRENT = [
            "Item Code", "Item Categry", "Item Description",
            "Uom", "Commissioning", "I - Map Entry",
        ]
        INFRA_TEMPLATE_HEADERS_WITH_MAKE = [
            "Item Code", "Item Categry", "Item Description",
            "Make", "Uom", "Commissioning", "I - Map Entry",
        ]
        INFRA_TEMPLATE_HEADERS_LEGACY = [
            "Customer", "Item Code", "Item Categry", "Item Description",
            "Make", "Uom", "Commissioning", "I - Map Entry",
        ]

        raw_headers, rows_dict_list = extract_bulk_upload_rows(
            file_content=file_content,
            filename=filename,
            template_label="Infra",
            expected_header_sets=[
                INFRA_TEMPLATE_HEADERS_CURRENT,
                INFRA_TEMPLATE_HEADERS_WITH_MAKE,
                INFRA_TEMPLATE_HEADERS_LEGACY,
            ],
        )

        def norm(h: str) -> str:
            return re.sub(r'[^a-zA-Z0-9]', '', str(h)).lower()

        def clean_cell(val: Any) -> str:
            if val is None:
                return ""
            if isinstance(val, float) and val.is_integer():
                return str(int(val))
            return str(val).strip()

        from app.core.customer_scope import apply_customer_filter
        existing_infra_q = self.db.query(IndusCustomerInfra.item_code, IndusCustomerInfra.infra_description)
        if resolved_default_cid is not None or (resolved_default_cname or default_customer_name):
            existing_infra_q = apply_customer_filter(
                existing_infra_q,
                IndusCustomerInfra,
                self.db,
                customer_id=resolved_default_cid,
                customer_name=resolved_default_cname or default_customer_name,
            )
        existing_infra_rows = existing_infra_q.all()
        existing_infra_codes = {str(r[0]).strip().lower() for r in existing_infra_rows if r[0] and str(r[0]).strip()}
        existing_infra_descs = {str(r[1]).strip().lower() for r in existing_infra_rows if r[1] and str(r[1]).strip()}

        new_records = []
        row_errors = []
        error_rows: List[Dict[str, Any]] = []
        incoming_codes = []
        seen_codes = set()
        seen_descriptions = set()
        auto_code_offset = 0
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

                raw_row_map = {
                    "Item Code": clean_cell(get_val("Item Code", "ItemCode", default="")),
                    "Item Categry": clean_cell(get_val("Item Categry", "Item Category", "Infra Category", default="")),
                    "Item Description": clean_cell(get_val("Item Description", "Infra Description", "Description", default="")),
                    "Uom": clean_cell(get_val("Uom", "UOM", default="")),
                    "Commissioning": clean_cell(get_val("Commissioning", default="")),
                    "I - Map Entry": clean_cell(get_val("I - Map Entry", "IMapEntry", "I-Map", "IMap", default="")),
                }

                if default_customer_name and default_customer_name.strip():
                    cust_name = resolve_customer_name(self.db, default_customer_name.strip())
                else:
                    cust_name = resolve_customer_name(self.db, str(get_val("Customer", default="Indus Tower Ltd") or "Indus Tower Ltd"))
                item_code = raw_row_map["Item Code"]
                if not item_code:
                    item_code = generate_next_infra_item_code(self.db, offset=auto_code_offset)
                    auto_code_offset += 1
                code_key = item_code.strip().lower()
                if code_key in seen_codes:
                    msg = f"Duplicate Item Code '{item_code}' within uploaded file."
                    row_errors.append(f"Row {idx}: {msg}")
                    error_rows.append({**raw_row_map, "Error Remarks": msg})
                    continue
                if code_key in existing_infra_codes:
                    msg = f"Item Code '{item_code}' already exists for this customer."
                    row_errors.append(f"Row {idx}: {msg}")
                    error_rows.append({**raw_row_map, "Error Remarks": msg})
                    continue
                cat = raw_row_map["Item Categry"] or "Infra Item"
                desc = raw_row_map["Item Description"] or cat
                desc_key = desc.strip().lower()
                if desc_key in seen_descriptions:
                    msg = f"Duplicate Infra Description '{desc}' within uploaded file."
                    row_errors.append(f"Row {idx}: {msg}")
                    error_rows.append({**raw_row_map, "Error Remarks": msg})
                    continue
                if desc_key in existing_infra_descs:
                    msg = f"Infra Description '{desc}' already exists for this customer."
                    row_errors.append(f"Row {idx}: {msg}")
                    error_rows.append({**raw_row_map, "Error Remarks": msg})
                    continue
                seen_codes.add(code_key)
                seen_descriptions.add(desc_key)
                make = clean_cell(get_val("Make", default=""))
                uom = raw_row_map["Uom"] or "Nos"
                comm_raw = get_val("Commissioning", default="No")
                comm_date = parse_commissioning_value(comm_raw)
                imap = raw_row_map["I - Map Entry"] or "No"

                infra_record = IndusCustomerInfra(
                    company_name="Nexus",
                    customer_id=resolved_default_cid,
                    customer_name=resolved_default_cname or cust_name,
                    item_code=item_code if item_code else None,
                    infra_category=cat,
                    infra_description=desc,
                    make=make if make else None,
                    uom=uom,
                    commissioning=comm_date,
                    i_map=imap,
                    status="Active"
                )
                new_records.append(infra_record)
                if item_code:
                    incoming_codes.append(item_code)
            except Exception as e:
                row_errors.append(f"Row {idx}: {str(e)}")
                error_rows.append({
                    "Item Code": "",
                    "Item Categry": "",
                    "Item Description": "",
                    "Uom": "",
                    "Commissioning": "",
                    "I - Map Entry": "",
                    "Error Remarks": str(e),
                })

        if total_data_rows == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Uploaded file contains no data rows."
            )

        imported_count = 0
        if new_records:
            # Idempotency check scoped ONLY to this customer
            if incoming_codes:
                from app.core.customer_scope import apply_customer_filter
                idemp_q = self.db.query(IndusCustomerInfra).filter(
                    IndusCustomerInfra.item_code.in_(incoming_codes)
                )
                if resolved_default_cid is not None or (resolved_default_cname or default_customer_name):
                    idemp_q = apply_customer_filter(
                        idemp_q,
                        IndusCustomerInfra,
                        self.db,
                        customer_id=resolved_default_cid,
                        customer_name=resolved_default_cname or default_customer_name,
                    )
                if idemp_q.count() == len(incoming_codes) and not error_rows:
                    return {
                        "success": True,
                        "imported_count": len(incoming_codes),
                        "total_count": total_data_rows,
                        "total_rows": total_data_rows,
                        "error_count": 0,
                        "is_retry": True,
                        "message": "Upload already processed. No duplicate records created.",
                        "errors": [],
                        "template_headers": INFRA_TEMPLATE_HEADERS_CURRENT,
                        "error_rows": [],
                    }

            try:
                self.repo.bulk_create(new_records)
                imported_count = len(new_records)
            except Exception as e:
                self.db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Database error during bulk insert: {str(e)}"
                )

        error_count = len(error_rows)
        if error_count == 0:
            msg = f"Successfully imported {imported_count} infra record(s)."
        elif imported_count > 0:
            msg = f"Imported {imported_count} infra record(s) with {error_count} error row(s)."
        else:
            msg = f"Upload failed: {error_count} error row(s) found."

        return {
            "success": (error_count == 0),
            "message": msg,
            "imported_count": imported_count,
            "total_count": total_data_rows,
            "total_rows": total_data_rows,
            "error_count": error_count,
            "errors": row_errors,
            "template_headers": INFRA_TEMPLATE_HEADERS_CURRENT,
            "error_rows": error_rows,
        }

