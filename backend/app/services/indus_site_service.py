from typing import Optional, List, Dict, Any
from fastapi import HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from app.core.customer_scope import apply_customer_filter, resolve_customer_scope, verify_customer_ownership
from app.models.indus_site import IndusSiteDetails
from app.repositories.indus_site_repository import IndusSiteRepository
from app.schemas.indus_site import (
    IndusSiteCreate,
    IndusSiteUpdate,
    IndusSiteResponse,
    IndusSiteListResponse,
    IndusSiteContactItem,
    IndusSiteContactSave,
    IndusSiteContactListResponse,
    parse_status_field
)

class IndusSiteService:
    def __init__(self, db: Session):
        self.db = db
        self.repo = IndusSiteRepository(db)

    def _extract_contacts(self, site: IndusSiteDetails) -> List[IndusSiteContactItem]:
        contacts: List[IndusSiteContactItem] = []
        if site.fse_name or site.fse_contact_number or site.fse_email:
            contacts.append(
                IndusSiteContactItem(
                    id="SC-FSE",
                    name=site.fse_name or "",
                    designation="Site Engineer",
                    contact=site.fse_contact_number or "",
                    contact_number=site.fse_contact_number or "",
                    email=site.fse_email or "",
                    status=site.status or "Active",
                    site_id=site.site_id,
                    site_code=site.site_code or ""
                )
            )
        if site.aom_name or site.aom_contact_number or site.aom_email:
            contacts.append(
                IndusSiteContactItem(
                    id="SC-AOM",
                    name=site.aom_name or "",
                    designation="Operations Officer",
                    contact=site.aom_contact_number or "",
                    contact_number=site.aom_contact_number or "",
                    email=site.aom_email or "",
                    status=site.status or "Active",
                    site_id=site.site_id,
                    site_code=site.site_code or ""
                )
            )
        return contacts

    def _to_response(self, site: IndusSiteDetails) -> IndusSiteResponse:
        contacts = self._extract_contacts(site)
        return IndusSiteResponse(
            id=site.site_id,
            site_id=site.site_id,
            site_code=site.site_code,
            siteCode=site.site_code,
            siteId=site.site_code,
            wh_id=site.wh_id,
            whId=site.wh_id,
            site_name=site.site_name,
            siteName=site.site_name,
            tower_type=site.tower_type,
            towerType=site.tower_type,
            district=site.district,
            town=site.town,
            address=site.address,
            latitude=str(site.latitude) if site.latitude is not None else None,
            longitude=str(site.longitude) if site.longitude is not None else None,
            transport_zone=site.transport_zone,
            transportZone=site.transport_zone,
            fse_name=site.fse_name,
            fse_contact_number=site.fse_contact_number,
            fse_email=site.fse_email,
            aom_name=site.aom_name,
            aom_contact_number=site.aom_contact_number,
            aom_email=site.aom_email,
            status=site.status or "Active",
            company_name=site.company_name or "Nexus",
            customer_id=getattr(site, "customer_id", None),
            customer_name=site.customer_name,
            contacts=contacts,
            created_at=site.created_at,
            updated_at=site.updated_at
        )

    def get_sites_list(
        self,
        page: int = 1,
        page_size: int = 50,
        search: Optional[str] = None,
        tower_type: Optional[str] = None,
        status_filter: Optional[str] = None,
        sort_by: str = "site_id",
        sort_desc: bool = True,
        customer_id: Optional[int] = None,
        customer_name: Optional[str] = None
    ) -> IndusSiteListResponse:
        items, total = self.repo.list_sites(
            page=page,
            page_size=page_size,
            search=search,
            tower_type=tower_type,
            status_filter=status_filter,
            sort_by=sort_by,
            sort_desc=sort_desc,
            customer_id=customer_id,
            customer_name=customer_name
        )
        return IndusSiteListResponse(
            total=total,
            items=[self._to_response(item) for item in items],
            page=page,
            page_size=page_size
        )

    def get_site_by_id(self, site_id: int, customer_id: Optional[int] = None) -> IndusSiteResponse:
        site = self.repo.get_by_id(site_id)
        if not site:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Site with ID {site_id} not found."
            )
        verify_customer_ownership(site, customer_id, "site")
        return self._to_response(site)

    def create_site(self, payload: IndusSiteCreate) -> IndusSiteResponse:
        site_code = (payload.site_code or "").strip()
        site_name = (payload.site_name or "").strip()

        if not site_code:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Site ID is required."
            )
        if not site_name:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Site Name is required."
            )

        resolved_cid, resolved_cname = resolve_customer_scope(
            self.db,
            customer_id=getattr(payload, "customer_id", None),
            customer_name=payload.customer_name,
        )

        # Enforce unique site_code within this customer only
        existing_code = self.repo.get_by_code(
            site_code,
            customer_id=resolved_cid,
            customer_name=resolved_cname or payload.customer_name,
        )
        if existing_code:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Site ID '{site_code}' already exists for this customer."
            )

        # Enforce unique site_name within this customer only
        existing_name = self.repo.get_by_name(
            site_name,
            customer_id=resolved_cid,
            customer_name=resolved_cname or payload.customer_name,
        )
        if existing_name:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Site Name '{site_name}' already exists for this customer."
            )

        site_data: Dict[str, Any] = {
            "company_name": payload.company_name or "Nexus",
            "customer_id": resolved_cid,
            "customer_name": resolved_cname or payload.customer_name,
            "site_code": site_code,
            "wh_id": payload.wh_id.strip() if payload.wh_id else None,
            "site_name": site_name,
            "tower_type": payload.tower_type.strip() if payload.tower_type else None,
            "district": payload.district.strip() if payload.district else None,
            "town": payload.town.strip() if payload.town else None,
            "address": payload.address.strip() if payload.address else None,
            "latitude": payload.latitude if payload.latitude not in ("", None) else None,
            "longitude": payload.longitude if payload.longitude not in ("", None) else None,
            "transport_zone": payload.transport_zone.strip() if payload.transport_zone else None,
            "fse_name": payload.fse_name.strip() if payload.fse_name else None,
            "fse_contact_number": payload.fse_contact_number.strip() if payload.fse_contact_number else None,
            "fse_email": payload.fse_email.strip() if payload.fse_email else None,
            "aom_name": payload.aom_name.strip() if payload.aom_name else None,
            "aom_contact_number": payload.aom_contact_number.strip() if payload.aom_contact_number else None,
            "aom_email": payload.aom_email.strip() if payload.aom_email else None,
            "status": parse_status_field(payload.status)
        }

        try:
            site = self.repo.create(site_data)
            return self._to_response(site)
        except IntegrityError as e:
            self.db.rollback()
            err_msg = str(e.orig).lower()
            if "site_code" in err_msg or "site_id" in err_msg:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Site ID '{site_code}' already exists."
                )
            if "site_name" in err_msg:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Site Name '{site_name}' already exists."
                )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Database constraint violation: {str(e.orig)}"
            )

    def update_site(self, site_id: int, payload: IndusSiteUpdate, customer_id: Optional[int] = None) -> IndusSiteResponse:
        existing = self.repo.get_by_id(site_id)
        if not existing:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Site with ID {site_id} not found."
            )
        verify_customer_ownership(existing, customer_id or getattr(payload, "customer_id", None), "site")

        site_code = (payload.site_code or existing.site_code or "").strip()
        site_name = (payload.site_name or existing.site_name or "").strip()

        if not site_code:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Site ID cannot be empty."
            )
        if not site_name:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Site Name cannot be empty."
            )

        # Check unique site_code within this customer (excluding current site_id)
        existing_code = self.repo.get_by_code(
            site_code,
            exclude_id=site_id,
            customer_id=existing.customer_id,
            customer_name=existing.customer_name,
        )
        if existing_code:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Site ID '{site_code}' already exists on another site for this customer."
            )

        # Check unique site_name within this customer (excluding current site_id)
        existing_name = self.repo.get_by_name(
            site_name,
            exclude_id=site_id,
            customer_id=existing.customer_id,
            customer_name=existing.customer_name,
        )
        if existing_name:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Site Name '{site_name}' already exists on another site for this customer."
            )

        update_dict: Dict[str, Any] = {}
        if payload.site_code is not None:
            update_dict["site_code"] = site_code
        if payload.site_name is not None:
            update_dict["site_name"] = site_name
        if payload.wh_id is not None:
            update_dict["wh_id"] = payload.wh_id.strip() if payload.wh_id else None
        if payload.tower_type is not None:
            update_dict["tower_type"] = payload.tower_type.strip() if payload.tower_type else None
        if payload.district is not None:
            update_dict["district"] = payload.district.strip() if payload.district else None
        if payload.town is not None:
            update_dict["town"] = payload.town.strip() if payload.town else None
        if payload.address is not None:
            update_dict["address"] = payload.address.strip() if payload.address else None
        if payload.latitude is not None:
            update_dict["latitude"] = payload.latitude if payload.latitude not in ("", None) else None
        if payload.longitude is not None:
            update_dict["longitude"] = payload.longitude if payload.longitude not in ("", None) else None
        if payload.transport_zone is not None:
            update_dict["transport_zone"] = payload.transport_zone.strip() if payload.transport_zone else None
        if payload.fse_name is not None:
            update_dict["fse_name"] = payload.fse_name.strip() if payload.fse_name else None
        if payload.fse_contact_number is not None:
            update_dict["fse_contact_number"] = payload.fse_contact_number.strip() if payload.fse_contact_number else None
        if payload.fse_email is not None:
            update_dict["fse_email"] = payload.fse_email.strip() if payload.fse_email else None
        if payload.aom_name is not None:
            update_dict["aom_name"] = payload.aom_name.strip() if payload.aom_name else None
        if payload.aom_contact_number is not None:
            update_dict["aom_contact_number"] = payload.aom_contact_number.strip() if payload.aom_contact_number else None
        if payload.aom_email is not None:
            update_dict["aom_email"] = payload.aom_email.strip() if payload.aom_email else None
        if payload.status is not None:
            update_dict["status"] = parse_status_field(payload.status)

        try:
            updated = self.repo.update(site_id, update_dict)
            return self._to_response(updated)
        except IntegrityError as e:
            self.db.rollback()
            err_msg = str(e.orig).lower()
            if "site_code" in err_msg or "site_id" in err_msg:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Site ID '{site_code}' already exists."
                )
            if "site_name" in err_msg:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Site Name '{site_name}' already exists."
                )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Database constraint violation: {str(e.orig)}"
            )

    def delete_site(self, site_id: int, customer_id: Optional[int] = None) -> dict:
        site = self.repo.get_by_id(site_id)
        if not site:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Site with ID {site_id} not found."
            )
        verify_customer_ownership(site, customer_id, "site")
        self.repo.delete(site_id)
        return {"success": True, "message": f"Site {site_id} deleted successfully."}

    def get_site_contacts(self, site_id: int) -> IndusSiteContactListResponse:
        site = self.repo.get_by_id(site_id)
        if not site:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Site with ID {site_id} not found."
            )
        contacts = self._extract_contacts(site)
        return IndusSiteContactListResponse(
            total=len(contacts),
            items=contacts
        )

    def save_site_contact(self, site_id: int, payload: IndusSiteContactSave) -> IndusSiteContactListResponse:
        site = self.repo.get_by_id(site_id)
        if not site:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Site with ID {site_id} not found."
            )

        desig = str(payload.designation or "").lower()
        cid = str(payload.id or "").upper()
        
        update_dict: Dict[str, Any] = {}
        if "engineer" in desig or "fse" in desig or cid == "SC-FSE" or cid == "1":
            if payload.name is not None:
                update_dict["fse_name"] = payload.name.strip() if payload.name else None
            if payload.contact_number is not None:
                update_dict["fse_contact_number"] = payload.contact_number.strip() if payload.contact_number else None
            if payload.email is not None:
                update_dict["fse_email"] = payload.email.strip() if payload.email else None
        else: # Default to AOM / Operations Officer
            if payload.name is not None:
                update_dict["aom_name"] = payload.name.strip() if payload.name else None
            if payload.contact_number is not None:
                update_dict["aom_contact_number"] = payload.contact_number.strip() if payload.contact_number else None
            if payload.email is not None:
                update_dict["aom_email"] = payload.email.strip() if payload.email else None

        updated = self.repo.update(site_id, update_dict)
        contacts = self._extract_contacts(updated)
        return IndusSiteContactListResponse(
            total=len(contacts),
            items=contacts
        )

    def process_bulk_upload(self, file_content: bytes, filename: str = "", default_customer_id: Optional[int] = None, default_customer_name: Optional[str] = None) -> Dict[str, Any]:
        """
        Parses Excel or CSV content and atomically bulk-inserts records into indus_site_details.
        Rejects duplicate Site IDs or Site Names (both within the uploaded file and already in DB)
        with HTTP 409 so re-uploading the same file never creates or overwrites duplicates.
        """
        import re
        from app.core.bulk_upload_utils import extract_bulk_upload_rows
        resolved_default_cid, resolved_default_cname = resolve_customer_scope(
            self.db,
            customer_id=default_customer_id,
            customer_name=default_customer_name,
        )
        if resolved_default_cname:
            default_customer_name = resolved_default_cname

        SITE_DETAILS_HEADERS = [
            "Site ID", "WH ID", "Site Name", "Tower Type", "District",
            "Town", "Site Address", "Lattitude", "Longtitude", "Transport Zone",
            "FSE Name", "AOM Name",
        ]

        raw_headers, rows_dict_list = extract_bulk_upload_rows(
            file_content=file_content,
            filename=filename,
            template_label="Site",
            expected_header_sets=[SITE_DETAILS_HEADERS],
        )

        if not rows_dict_list:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Uploaded file contains no data rows."
            )

        def norm(h: str) -> str:
            return re.sub(r'[^a-zA-Z0-9]', '', str(h)).lower()

        def clean_cell(val: Any) -> str:
            if val is None:
                return ""
            if isinstance(val, float) and val.is_integer():
                return str(int(val))
            return str(val).strip()

        # Preload existing site_code and site_name sets scoped ONLY to this customer
        existing_query = self.db.query(IndusSiteDetails.site_code, IndusSiteDetails.site_name)
        if resolved_default_cid is not None or (resolved_default_cname or default_customer_name):
            existing_query = apply_customer_filter(
                existing_query,
                IndusSiteDetails,
                self.db,
                customer_id=resolved_default_cid,
                customer_name=resolved_default_cname or default_customer_name,
            )
        existing_rows = existing_query.all()
        existing_codes = {str(r[0]).strip().lower() for r in existing_rows if r[0] and str(r[0]).strip()}
        existing_names = {str(r[1]).strip().lower() for r in existing_rows if r[1] and str(r[1]).strip()}

        seen_codes_in_file = set()
        seen_names_in_file = set()
        new_records: List[IndusSiteDetails] = []
        row_errors: List[str] = []
        error_rows: List[Dict[str, Any]] = []
        total_data_rows = 0

        for idx, row in enumerate(rows_dict_list, start=2):
            def get_val(*keys: str, default: Any = None) -> Any:
                for k in keys:
                    if k in row and row[k] is not None and str(row[k]).strip() != "":
                        return row[k]
                    k_norm = norm(k)
                    for rk, rv in row.items():
                        if rv is not None and str(rv).strip() != "" and norm(rk) == k_norm:
                            return rv
                return default

            # Skip completely blank rows (e.g. empty formatted rows in Excel template)
            if not any(v is not None and str(v).strip() != "" for v in row.values()):
                continue

            total_data_rows += 1

            # Build normalized row dict matching SITE_DETAILS_HEADERS for structured error export
            raw_row_map = {
                "Site ID": clean_cell(get_val("Site ID", "SiteID", "Site Code", default="")),
                "WH ID": clean_cell(get_val("WH ID", "WHID", "WH_ID", "Warehouse ID", "Warehouse", default="")),
                "Site Name": clean_cell(get_val("Site Name", "SiteName", default="")),
                "Tower Type": clean_cell(get_val("Tower Type", "TowerType", default="")),
                "District": clean_cell(get_val("District", "District Name", default="")),
                "Town": clean_cell(get_val("Town", "City", default="")),
                "Site Address": clean_cell(get_val("Site Address", "Address", default="")),
                "Lattitude": clean_cell(get_val("Lattitude", "Latitude", default="")),
                "Longtitude": clean_cell(get_val("Longtitude", "Longitude", default="")),
                "Transport Zone": clean_cell(get_val("Transport Zone", "TransportZone", default="")),
                "FSE Name": clean_cell(get_val("FSE Name", "FSEName", "FSE", default="")),
                "AOM Name": clean_cell(get_val("AOM Name", "AOMName", "AOM", default="")),
            }

            row_specific_errors: List[str] = []
            try:
                if default_customer_name and default_customer_name.strip():
                    cust_name = default_customer_name.strip()
                else:
                    cust_name = clean_cell(get_val("Customer", default="")) or None

                site_code = raw_row_map["Site ID"]
                wh_id = raw_row_map["WH ID"]
                site_name = raw_row_map["Site Name"]

                if not site_code:
                    row_specific_errors.append("Site ID is required.")
                if not site_name and site_code:
                    site_name = f"Site {site_code}"

                code_key = site_code.lower()
                name_key = site_name.lower()

                if code_key:
                    if code_key in existing_codes:
                        row_specific_errors.append(f"Site ID '{site_code}' already exists.")
                    elif code_key in seen_codes_in_file:
                        row_specific_errors.append(f"Duplicate Site ID '{site_code}' in uploaded file.")

                if name_key:
                    if name_key in existing_names:
                        row_specific_errors.append(f"Site Name '{site_name}' already exists.")
                    elif name_key in seen_names_in_file:
                        row_specific_errors.append(f"Duplicate Site Name '{site_name}' in uploaded file.")

                if row_specific_errors:
                    remark_text = "; ".join(row_specific_errors)
                    err_entry = dict(raw_row_map)
                    err_entry["Error Remarks"] = remark_text
                    error_rows.append(err_entry)
                    row_errors.append(f"Row {idx}: {remark_text}")
                    continue

                seen_codes_in_file.add(code_key)
                seen_names_in_file.add(name_key)

                tower_type = raw_row_map["Tower Type"] or "GBT"
                district = raw_row_map["District"]
                town = raw_row_map["Town"]
                address = raw_row_map["Site Address"]

                lat_raw = get_val("Lattitude", "Latitude", default=None)
                long_raw = get_val("Longtitude", "Longitude", default=None)
                lat_val = None
                long_val = None
                if lat_raw is not None and str(lat_raw).strip():
                    try:
                        lat_val = float(str(lat_raw).strip())
                    except Exception:
                        pass
                if long_raw is not None and str(long_raw).strip():
                    try:
                        long_val = float(str(long_raw).strip())
                    except Exception:
                        pass

                transport_zone = raw_row_map["Transport Zone"]
                fse_name = raw_row_map["FSE Name"]
                aom_name = raw_row_map["AOM Name"]

                site_record = IndusSiteDetails(
                    company_name="Nexus",
                    customer_id=resolved_default_cid,
                    customer_name=resolved_default_cname or cust_name,
                    site_code=site_code,
                    wh_id=wh_id if wh_id else None,
                    site_name=site_name,
                    tower_type=tower_type,
                    district=district if district else None,
                    town=town if town else None,
                    address=address if address else None,
                    latitude=lat_val,
                    longitude=long_val,
                    transport_zone=transport_zone if transport_zone else None,
                    fse_name=fse_name if fse_name else None,
                    aom_name=aom_name if aom_name else None,
                    status="Active"
                )
                new_records.append(site_record)
            except Exception as e:
                remark_text = str(e)
                err_entry = dict(raw_row_map)
                err_entry["Error Remarks"] = remark_text
                error_rows.append(err_entry)
                row_errors.append(f"Row {idx}: {remark_text}")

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
            except IntegrityError as e:
                self.db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Duplicate site detected during bulk upload: {str(e.orig)}"
                )
            except Exception as e:
                self.db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Database error during bulk insert: {str(e)}"
                )

        error_count = len(error_rows)
        if error_count == 0:
            msg = f"Successfully imported {imported_count} site record(s)."
        elif imported_count > 0:
            msg = f"Imported {imported_count} site record(s) with {error_count} error row(s)."
        else:
            msg = f"Upload failed: {error_count} error row(s) found. Download the error report for details."

        return {
            "success": (error_count == 0),
            "message": msg,
            "imported_count": imported_count,
            "total_rows": total_data_rows,
            "total_count": total_data_rows,
            "error_count": error_count,
            "errors": row_errors,
            "template_headers": SITE_DETAILS_HEADERS,
            "error_rows": error_rows,
            "items": [self._to_response(rec).model_dump() for rec in new_records]
        }

