from typing import Optional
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
            expected_header_sets=[INFRA_TEMPLATE_HEADERS_CURRENT, INFRA_TEMPLATE_HEADERS_LEGACY],
        )

        def norm(h: str) -> str:
            return re.sub(r'[^a-zA-Z0-9]', '', str(h)).lower()

        new_records = []
        row_errors = []
        incoming_codes = []
        seen_descriptions = set()
        auto_code_offset = 0

        for idx, row in enumerate(rows_dict_list, start=2):
            try:
                def get_val(*keys: str, default: Any = None) -> Any:
                    for k in keys:
                        if k in row and row[k] is not None:
                            return row[k]
                        k_norm = norm(k)
                        for rk, rv in row.items():
                            if rv is not None and norm(rk) == k_norm:
                                return rv
                    return default

                if default_customer_name and default_customer_name.strip():
                    cust_name = resolve_customer_name(self.db, default_customer_name.strip())
                else:
                    cust_name = resolve_customer_name(self.db, str(get_val("Customer", default="Indus Tower Ltd") or "Indus Tower Ltd"))
                item_code = str(get_val("Item Code", "ItemCode", default="") or "").strip()
                if not item_code:
                    item_code = generate_next_infra_item_code(self.db, offset=auto_code_offset)
                    auto_code_offset += 1
                cat = str(get_val("Item Categry", "Item Category", "Infra Category", default="Infra Item") or "Infra Item").strip()
                desc = str(get_val("Item Description", "Infra Description", "Description", default="") or "").strip() or cat
                desc_key = desc.strip().lower()
                if desc_key in seen_descriptions:
                    row_errors.append(f"Row {idx}: Duplicate Infra Description '{desc}' within uploaded file.")
                    continue
                if self.repo.get_by_description(desc, customer_id=resolved_default_cid):
                    row_errors.append(f"Row {idx}: Infra Description '{desc}' already exists for this customer.")
                    continue
                seen_descriptions.add(desc_key)
                make = str(get_val("Make", default="") or "").strip()
                uom = str(get_val("Uom", "UOM", default="Nos") or "Nos").strip()
                comm_raw = get_val("Commissioning", default="No")
                comm_date = parse_commissioning_value(comm_raw)
                imap = str(get_val("I - Map Entry", "IMapEntry", "I-Map", "IMap", default="No") or "No").strip()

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

        if not new_records and row_errors:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Failed to parse records: {'; '.join(row_errors[:5])}"
            )

        # Idempotency check: if all incoming item_codes already exist in DB
        if incoming_codes:
            existing_count = self.db.query(IndusCustomerInfra).filter(
                IndusCustomerInfra.item_code.in_(incoming_codes)
            ).count()
            if existing_count == len(incoming_codes):
                return {
                    "success": True,
                    "imported_count": len(incoming_codes),
                    "is_retry": True,
                    "message": "Upload already processed. No duplicate records created.",
                    "errors": []
                }

        try:
            self.repo.bulk_create(new_records)
        except Exception as e:
            self.db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Database error during bulk insert: {str(e)}"
            )

        return {
            "success": True,
            "imported_count": len(new_records),
            "errors": row_errors
        }

