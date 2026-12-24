from typing import Optional, List, Tuple, Any
from datetime import date, datetime
import math
from sqlalchemy.orm import Session
from sqlalchemy import or_, desc, asc, func

from app.core.customer_scope import apply_customer_filter, resolve_customer_scope
from app.models.indus_infra import IndusCustomerInfra
from app.models.customer import Customer
from app.schemas.indus_infra import IndusInfraCreate, IndusInfraUpdate

def resolve_customer_name(db: Session, customer_identifier: Optional[str]) -> Optional[str]:
    """
    Resolve the canonical customer name from the database.
    Returns None if no valid customer identifier is supplied (no hardcoded default).
    """
    if not customer_identifier:
        return None

    clean_id = customer_identifier.strip()
    if not clean_id or clean_id.lower() in ["undefined", "null"]:
        return None

    cust = None
    if clean_id.isdigit():
        cust = db.query(Customer).filter(Customer.customer_id == int(clean_id)).first()

    if not cust:
        cust = db.query(Customer).filter(
            or_(
                Customer.customer_name.ilike(clean_id),
                Customer.legal_name.ilike(clean_id),
                Customer.customer_code.ilike(clean_id)
            )
        ).first()

    if cust and cust.customer_name:
        return cust.customer_name.strip()

    return clean_id

def parse_commissioning_value(val: Any) -> bool:
    """
    Safely convert boolean, string, or date to Python bool for PostgreSQL boolean column.
    """
    if val is None or val == "":
        return False
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, (date, datetime)):
        return True
    if isinstance(val, str):
        val_str = val.strip().lower()
        if val_str in ["yes", "y", "true", "1", "active"]:
            return True
        if val_str in ["no", "n", "false", "0", "inactive", "null", "none", ""]:
            return False
        return True
    return False

def generate_next_infra_item_code(db: Session, offset: int = 0) -> str:
    """
    Generate the next unique sequential item_code (e.g. INF-0001, INF-0002)
    for indus_customer_infra when no explicit item_code is provided.
    """
    import re
    rows = db.query(IndusCustomerInfra.item_code).filter(
        IndusCustomerInfra.item_code.isnot(None)
    ).all()
    max_num = 0
    for (code,) in rows:
        if not code:
            continue
        m = re.match(r'^INF-(\d+)$', str(code).strip(), re.IGNORECASE)
        if m:
            num = int(m.group(1))
            if num > max_num:
                max_num = num
    return f"INF-{max_num + 1 + offset:04d}"


class IndusInfraRepository:
    def __init__(self, db: Session):
        self.db = db

    def get_all(
        self,
        page: int = 1,
        page_size: int = 100,
        search: Optional[str] = None,
        customer_id: Optional[int] = None,
        customer_name: Optional[str] = None,
        status: Optional[str] = None,
        infra_category: Optional[str] = None,
        sort_by: str = "item_infrastructure_detail_id",
        sort_desc: bool = False
    ) -> Tuple[List[IndusCustomerInfra], int, int]:
        query = self.db.query(IndusCustomerInfra)

        query = apply_customer_filter(
            query,
            IndusCustomerInfra,
            self.db,
            customer_id=customer_id,
            customer_name=customer_name,
        )

        if search:
            search_pattern = f"%{search.strip()}%"
            query = query.filter(
                or_(
                    IndusCustomerInfra.infra_category.ilike(search_pattern),
                    IndusCustomerInfra.infra_description.ilike(search_pattern),
                    IndusCustomerInfra.make.ilike(search_pattern),
                    IndusCustomerInfra.uom.ilike(search_pattern),
                    IndusCustomerInfra.item_code.ilike(search_pattern)
                )
            )

        if status:
            if "in" in status.lower():
                query = query.filter(IndusCustomerInfra.status.ilike("%in%"))
            else:
                query = query.filter(IndusCustomerInfra.status == "Active")

        if infra_category:
            query = query.filter(IndusCustomerInfra.infra_category.ilike(f"%{infra_category.strip()}%"))

        total = query.count()
        total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1

        sort_col = getattr(IndusCustomerInfra, sort_by, IndusCustomerInfra.item_infrastructure_detail_id)
        if sort_desc:
            query = query.order_by(desc(sort_col))
        else:
            query = query.order_by(asc(sort_col))

        offset = (page - 1) * page_size
        items = query.offset(offset).limit(page_size).all()

        return items, total, total_pages

    def get_by_id(self, item_id: int) -> Optional[IndusCustomerInfra]:
        return self.db.query(IndusCustomerInfra).filter(
            IndusCustomerInfra.item_infrastructure_detail_id == item_id
        ).first()

    def get_by_description(
        self,
        infra_description: str,
        exclude_id: Optional[int] = None,
        customer_id: Optional[int] = None,
    ) -> Optional[IndusCustomerInfra]:
        if not infra_description or not infra_description.strip():
            return None
        query = self.db.query(IndusCustomerInfra).filter(
            func.lower(func.trim(IndusCustomerInfra.infra_description)) == infra_description.strip().lower()
        )
        if customer_id is not None:
            query = query.filter(IndusCustomerInfra.customer_id == customer_id)
        if exclude_id is not None:
            query = query.filter(IndusCustomerInfra.item_infrastructure_detail_id != exclude_id)
        return query.first()

    def create(self, obj_in: IndusInfraCreate) -> IndusCustomerInfra:
        try:
            resolved_cid, resolved_cname = resolve_customer_scope(
                self.db,
                customer_id=getattr(obj_in, "customer_id", None),
                customer_name=obj_in.customer_name or obj_in.customerName,
            )
            cust_name = resolved_cname or (obj_in.customer_name or obj_in.customerName or "").strip() or None
            cat = obj_in.infra_category or obj_in.infraCategory or ""
            desc = obj_in.infra_description or obj_in.infraDescription or ""
            item_code = (obj_in.item_code or obj_in.itemCode or "").strip()
            if not item_code:
                item_code = generate_next_infra_item_code(self.db)
            imap = obj_in.i_map or obj_in.iMap or "No"
            comm = parse_commissioning_value(obj_in.commissioning)
            comp_name = obj_in.company_name or "Nexus"
            stat = obj_in.status or "Active"

            db_obj = IndusCustomerInfra(
                customer_id=resolved_cid,
                company_name=comp_name,
                customer_name=cust_name,
                item_code=item_code,
                infra_category=cat,
                infra_description=desc,
                uom=obj_in.uom,
                make=obj_in.make,
                commissioning=comm,
                i_map=imap,
                status=stat
            )
            self.db.add(db_obj)
            self.db.commit()
            self.db.refresh(db_obj)
            return db_obj
        except Exception:
            self.db.rollback()
            raise

    def update(self, db_obj: IndusCustomerInfra, obj_in: IndusInfraUpdate) -> IndusCustomerInfra:
        try:
            if obj_in.customer_name or obj_in.customerName:
                db_obj.customer_name = resolve_customer_name(self.db, obj_in.customer_name or obj_in.customerName)
            if obj_in.company_name is not None:
                db_obj.company_name = obj_in.company_name
            if obj_in.item_code is not None or obj_in.itemCode is not None:
                raw_code = obj_in.item_code if obj_in.item_code is not None else obj_in.itemCode
                cleaned = raw_code.strip() if isinstance(raw_code, str) and raw_code.strip() else None
                db_obj.item_code = cleaned or db_obj.item_code or generate_next_infra_item_code(self.db)
            elif not db_obj.item_code or not str(db_obj.item_code).strip():
                db_obj.item_code = generate_next_infra_item_code(self.db)
            old_category = str(db_obj.infra_category or "").strip()
            new_category = old_category
            if obj_in.infra_category is not None or obj_in.infraCategory is not None:
                cand_cat = str(obj_in.infra_category if obj_in.infra_category is not None else obj_in.infraCategory).strip()
                if cand_cat:
                    db_obj.infra_category = cand_cat
                    new_category = cand_cat
            if obj_in.infra_description is not None or obj_in.infraDescription is not None:
                db_obj.infra_description = obj_in.infra_description or obj_in.infraDescription
            if obj_in.uom is not None:
                db_obj.uom = obj_in.uom
            if obj_in.make is not None:
                db_obj.make = obj_in.make
            if obj_in.commissioning is not None:
                db_obj.commissioning = parse_commissioning_value(obj_in.commissioning)
            if obj_in.i_map is not None or obj_in.iMap is not None:
                db_obj.i_map = obj_in.i_map or obj_in.iMap
            if obj_in.status is not None:
                db_obj.status = obj_in.status

            # Cascade renamed infra_category to Master GBPA Infra table
            category_changed = bool(old_category and new_category and old_category.lower() != new_category.lower())
            if category_changed:
                try:
                    from app.models.indus_gbpa_infra import IndusCustomerGbpaInfra
                    self.db.query(IndusCustomerGbpaInfra).filter(
                        func.lower(func.trim(IndusCustomerGbpaInfra.infra_category)) == old_category.lower()
                    ).update({IndusCustomerGbpaInfra.infra_category: new_category}, synchronize_session=False)
                except Exception:
                    pass

            self.db.commit()
            self.db.refresh(db_obj)

            # Cascade renamed infra_category to Project DB tables (indus_project_infra, project_tasks)
            if category_changed:
                try:
                    from app.db.session import ProjectSessionLocal
                    from app.models.commercial_project import IndusProjectInfra, ProjectTask
                    pdb = ProjectSessionLocal()
                    try:
                        pdb.query(IndusProjectInfra).filter(
                            func.lower(func.trim(IndusProjectInfra.infra_category)) == old_category.lower()
                        ).update({IndusProjectInfra.infra_category: new_category}, synchronize_session=False)
                        pdb.query(ProjectTask).filter(
                            func.lower(func.trim(ProjectTask.infra_category)) == old_category.lower()
                        ).update({ProjectTask.infra_category: new_category}, synchronize_session=False)
                        pdb.commit()
                    except Exception:
                        pdb.rollback()
                    finally:
                        pdb.close()
                except Exception:
                    pass

            return db_obj
        except Exception:
            self.db.rollback()
            raise

    def delete(self, item_id: int) -> bool:
        try:
            db_obj = self.get_by_id(item_id)
            if not db_obj:
                return False
            self.db.delete(db_obj)
            self.db.commit()
            return True
        except Exception:
            self.db.rollback()
            raise

    def bulk_create(self, items: List[IndusCustomerInfra]) -> List[IndusCustomerInfra]:
        try:
            self.db.add_all(items)
            self.db.commit()
            return items
        except Exception:
            self.db.rollback()
            raise

