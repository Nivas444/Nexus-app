import base64
import re
from datetime import date, datetime
from decimal import Decimal
from typing import List, Optional, Dict, Any

from fastapi import HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy import func, or_

from app.models.commercial_project import (
    TelecomProject,
    TelecomIndusPo,
    ProjectExpense,
    ProjectDocument
)
from app.models.indus_gbpa import IndusCustomerGbpa
from app.schemas.commercial_project import (
    JmsLineItem,
    JmsPoDetailResponse,
    GbpaItemResponse,
    JmsDocumentResponse,
    JmsExpenseItem,
    JmsExpensesResponse,
    JmsProcessRequest,
    JmsProcessResponse,
    JmsRoutedItem,
    WccPoDetailResponse,
    WccLineItem,
    PoAmendPoDetailResponse,
    PoAmendLineItem
)


class JmsService:
    def __init__(self, project_db: Session, master_db: Optional[Session] = None):
        self.project_db = project_db
        self.master_db = master_db

    def _get_project_context(self, po_no: str, site_id: Optional[str] = None) -> Optional[TelecomProject]:
        query = self.project_db.query(TelecomProject).filter(TelecomProject.po_no == po_no)
        if site_id:
            query = query.filter(TelecomProject.site_id == site_id)
        return query.first()

    def _get_project_context_fast(
        self, po_no: str, site_id: Optional[str] = None, include_expense_sum: bool = False
    ):
        """
        Single-round-trip fetch of TelecomProject + boolean document presence flags
        (avoiding 4 lazy-loaded BYTEA blob queries) and optional expense sum.
        """
        has_amend_expr = or_(
            TelecomProject.po_amendment_merged_document.isnot(None),
            TelecomProject.po_amendment_merged_documents.isnot(None),
        ).label("has_amend_doc")
        has_jms_expr = or_(
            TelecomProject.jms_merged_document.isnot(None),
            TelecomProject.jms_merged_documents.isnot(None),
            TelecomProject.po_amendment_merged_document.isnot(None),
            TelecomProject.po_amendment_merged_documents.isnot(None),
        ).label("has_jms_doc")

        cols = [TelecomProject, has_amend_expr, has_jms_expr]
        if include_expense_sum:
            # Match Projects Module -> Expense page summation icon:
            # SUM(COALESCE(approved_amount, amount, 0)) where po_no == po_no OR site_id == site_id
            exp_val_expr = func.coalesce(ProjectExpense.approved_amount, ProjectExpense.amount, 0)
            exp_subq = self.project_db.query(func.coalesce(func.sum(exp_val_expr), 0))
            if po_no and site_id:
                exp_subq = exp_subq.filter(or_(ProjectExpense.po_no == str(po_no).strip(), ProjectExpense.site_id == str(site_id).strip()))
            elif po_no:
                exp_subq = exp_subq.filter(ProjectExpense.po_no == str(po_no).strip())
            elif site_id:
                exp_subq = exp_subq.filter(ProjectExpense.site_id == str(site_id).strip())
            cols.append(exp_subq.scalar_subquery().label("total_exp"))

        query = self.project_db.query(*cols).filter(TelecomProject.po_no == po_no)
        if site_id:
            query = query.filter(TelecomProject.site_id == site_id)
        row = query.first()
        if not row:
            exp_val = Decimal("0")
            if include_expense_sum:
                exp_val_expr = func.coalesce(ProjectExpense.approved_amount, ProjectExpense.amount, 0)
                exp_q = self.project_db.query(func.coalesce(func.sum(exp_val_expr), 0))
                if po_no and site_id:
                    exp_q = exp_q.filter(or_(ProjectExpense.po_no == str(po_no).strip(), ProjectExpense.site_id == str(site_id).strip()))
                elif po_no:
                    exp_q = exp_q.filter(ProjectExpense.po_no == str(po_no).strip())
                elif site_id:
                    exp_q = exp_q.filter(ProjectExpense.site_id == str(site_id).strip())
                exp_val = Decimal(str(exp_q.scalar() or 0))
            return None, False, False, exp_val

        proj = row[0]
        has_amend = bool(row[1])
        has_jms = bool(row[2])
        exp_val = Decimal(str(row[3] or 0)) if include_expense_sum else Decimal("0")
        return proj, has_amend, has_jms, exp_val

    def get_jms_po_details(self, po_no: str, site_id: Optional[str] = None) -> JmsPoDetailResponse:
        """
        Retrieve PO details, line items, and summary calculations from Nexus_Project DB.
        """
        proj, _has_amend_doc, _has_jms_doc, total_expense_amount = self._get_project_context_fast(
            po_no, site_id, include_expense_sum=True
        )
        
        # Query ProjectMaterial rows for this PO / site to compute:
        # 1) total_material_amount (Materials page summation) for the red Payable icon (Expense + Materials)
        # 2) net_qty per material/item for Material Amendment (JMS - Net = Difference < 0)
        from app.models.commercial_project import ProjectMaterial
        total_material_amount = Decimal("0.00")
        mat_net_by_key: Dict[str, Decimal] = {}
        try:
            mq = self.project_db.query(ProjectMaterial)
            if po_no and site_id:
                mq = mq.filter(or_(ProjectMaterial.po_no == str(po_no).strip(), ProjectMaterial.site_id == str(site_id).strip()))
            elif po_no:
                mq = mq.filter(ProjectMaterial.po_no == str(po_no).strip())
            elif site_id:
                mq = mq.filter(ProjectMaterial.site_id == str(site_id).strip())
            mat_rows = mq.all()
            for m in mat_rows:
                disp_q = Decimal(str(m.dispatched_qty or 0))
                mrn_q = Decimal(str(m.mrn_qty or 0))
                net_q = Decimal(str(m.net_qty)) if m.net_qty is not None else (disp_q - mrn_q)
                m_rate = Decimal(str(m.rate or 0))
                m_amt = Decimal(str(m.amount)) if m.amount is not None else (net_q * m_rate)
                total_material_amount += m_amt
                for raw_k in (m.materials_name, m.materials_description):
                    k = str(raw_k or "").strip().lower()
                    if k:
                        mat_net_by_key[k] = mat_net_by_key.get(k, Decimal("0")) + net_q
        except Exception:
            pass

        # Query line items for this PO (and site if provided)
        lines_query = self.project_db.query(TelecomIndusPo).filter(TelecomIndusPo.po_no == po_no)
        if site_id:
            lines_query = lines_query.filter(TelecomIndusPo.site_id == site_id)
        po_lines = lines_query.order_by(TelecomIndusPo.project_po_line_item_id.asc()).all()
        if not po_lines and site_id:
            po_lines = (
                self.project_db.query(TelecomIndusPo)
                .filter(TelecomIndusPo.po_no == po_no)
                .order_by(TelecomIndusPo.project_po_line_item_id.asc())
                .all()
            )

        line_items: List[JmsLineItem] = []
        total_jms_amount = Decimal("0.00")

        # Pre-load Master GBPA rates by item_code for any Project Added items
        master_rate_by_code = {}
        if self.master_db is not None and po_lines:
            added_codes = {
                str(r.item_code or "").strip().lower()
                for r in po_lines
                if (
                    str(r.po_amendment_type or "").strip().lower() == "project added"
                    or ((r.line_number is None or str(r.line_number).strip() == "") and r.po_amount is None)
                )
                and r.item_code
            }
            if added_codes:
                try:
                    from app.models.indus_gbpa import IndusCustomerGbpa
                    gbpa_rates = (
                        self.master_db.query(IndusCustomerGbpa.item_code, IndusCustomerGbpa.rate)
                        .filter(func.lower(func.trim(IndusCustomerGbpa.item_code)).in_(list(added_codes)))
                        .all()
                    )
                    for gc, gr in gbpa_rates:
                        if gc and gr is not None:
                            key = str(gc).strip().lower()
                            if key not in master_rate_by_code or float(gr) > 0:
                                master_rate_by_code[key] = Decimal(str(gr))
                except Exception:
                    pass

        for r in po_lines:
            is_added_item = (
                str(r.po_amendment_type or "").strip().lower() == "project added"
                or (
                    (r.line_number is None or str(r.line_number).strip() == "")
                    and r.po_amount is None
                )
            )
            code_key = str(r.item_code or "").strip().lower()
            if is_added_item and code_key in master_rate_by_code:
                po_rate = master_rate_by_code[code_key]
            else:
                po_rate = Decimal(str(r.po_rate or 0))
            po_qty = Decimal(str(r.po_qty or 0))
            
            # Default jms_qty to po_qty if not set
            if r.jms_qty is not None:
                jms_qty = Decimal(str(r.jms_qty))
            else:
                jms_qty = po_qty

            # jms_amount = po_rate * jms_qty
            if r.jms_amount is not None:
                jms_amount = Decimal(str(r.jms_amount))
            else:
                jms_amount = po_rate * jms_qty

            # Resolve net_material_qty from ProjectMaterial (Materials page) when matched;
            # Material Amendment rule: JMS - Net = Difference (< 0 triggers Material Amendment)
            desc_key = str(r.item_description or "").strip().lower()
            matched_net = (
                mat_net_by_key.get(code_key)
                if code_key and code_key in mat_net_by_key
                else (mat_net_by_key.get(desc_key) if desc_key and desc_key in mat_net_by_key else None)
            )
            if matched_net is None and desc_key:
                for mk, mv in mat_net_by_key.items():
                    if mk and (mk in desc_key or desc_key in mk):
                        matched_net = mv
                        break
            if matched_net is not None:
                net_material_qty = matched_net
            elif r.net_material_qty is not None:
                net_material_qty = Decimal(str(r.net_material_qty))
            else:
                net_material_qty = jms_qty

            po_diff = po_qty - jms_qty
            mat_diff = jms_qty - net_material_qty
            jms_status_val = r.jms_status or "Not Approved"
            highlighted = (jms_status_val == "Approved")

            total_jms_amount += jms_amount

            line_items.append(JmsLineItem(
                id=r.project_po_line_item_id,
                lineNo="" if is_added_item else str(r.line_number or ""),
                itemCode=r.item_code or "",
                itemName=r.item_description or r.item_code or "",
                uom=r.uom or "Nos",
                rate=float(po_rate),
                poQty=float(po_qty),
                jmsQty=float(jms_qty),
                amount=float(jms_amount),
                netMaterialQty=float(net_material_qty),
                poDifference=float(po_diff),
                materialDifference=float(mat_diff),
                jmsStatus=jms_status_val,
                highlighted=highlighted,
                selected=False,
                isAddedItem=is_added_item
            ))

        # Also surface any Transport Details item codes for this customer/project that are
        # missing from the uploaded PO as red rows with qty=0 (isAddedItem=True).
        if self.master_db is not None and proj and po_lines:
            try:
                from sqlalchemy import text as _sql_text
                present_codes = {str(li.itemCode or "").strip().lower() for li in line_items if li.itemCode}
                p_cust = str(proj.customer_name or "").strip()
                p_type = str(proj.project_type or "").strip()
                p_sub = str(proj.sub_project_type or "").strip()
                if p_sub or p_type:
                    tr_rows = self.master_db.execute(_sql_text("""
                        SELECT t.item_code, t.item_description, g.uom, g.rate
                        FROM indus_customer_projects_type_additional_transport t
                        LEFT JOIN customer c ON c.customer_id = t.customer_id
                        LEFT JOIN LATERAL (
                            SELECT uom, rate FROM indus_customer_gbpa
                            WHERE LOWER(TRIM(COALESCE(item_code, ''))) = LOWER(TRIM(COALESCE(t.item_code, '')))
                            ORDER BY (customer_id = t.customer_id) DESC NULLS LAST
                            LIMIT 1
                        ) g ON TRUE
                        WHERE COALESCE(TRIM(t.item_code), '') <> ''
                          AND LOWER(COALESCE(t.status, 'active')) NOT LIKE '%in%'
                          AND (:p_sub = '' OR LOWER(TRIM(COALESCE(t.sub_project_type, ''))) = LOWER(:p_sub))
                          AND (:p_type = '' OR LOWER(TRIM(COALESCE(t.project_type, ''))) = LOWER(:p_type))
                          AND (:p_cust = '' OR LOWER(TRIM(COALESCE(c.customer_name, t.customer_name, ''))) = LOWER(:p_cust))
                    """), {"p_sub": p_sub, "p_type": p_type, "p_cust": p_cust}).fetchall()
                    virtual_id = -1
                    for tr_code, tr_desc, g_uom, g_rate in tr_rows:
                        c_str = str(tr_code or "").strip()
                        c_low = c_str.lower()
                        if not c_low or c_low in present_codes:
                            continue
                        present_codes.add(c_low)
                        line_items.append(JmsLineItem(
                            id=virtual_id,
                            lineNo="",
                            itemCode=c_str,
                            itemName=str(tr_desc or c_str).strip(),
                            uom=str(g_uom or "Nos").strip(),
                            rate=float(g_rate or 0),
                            poQty=0.0,
                            jmsQty=0.0,
                            amount=0.0,
                            netMaterialQty=0.0,
                            poDifference=0.0,
                            materialDifference=0.0,
                            jmsStatus="Not Approved",
                            highlighted=False,
                            selected=False,
                            isAddedItem=True,
                        ))
                        virtual_id -= 1
            except Exception:
                pass

        # Expense sum already fetched in _get_project_context_fast (single DB round-trip)

        # Check if submit is permitted
        can_submit = (len(line_items) > 0 and all(item.jmsStatus == "Approved" for item in line_items))

        # Project metadata with safe non-None string fallbacks (New Projects have NULL project_type / sub_project_type / po_type)
        customer_name = (proj.customer_name if proj and proj.customer_name else None) or (po_lines[0].customer_name if po_lines and po_lines[0].customer_name else "Indus Towers Ltd")
        site_name = (proj.site_name if proj and proj.site_name else None) or (site_id or "")
        project_id = (proj.project_code if proj and proj.project_code else None) or f"PRJ-{po_no}"
        project_type = (proj.project_type if proj and proj.project_type else "")
        sub_project_type = (proj.sub_project_type if proj and proj.sub_project_type else "")
        po_type = (proj.po_type if proj and proj.po_type else "")
        raw_task = (proj.current_task or "").strip().lower() if proj else ""
        raw_status = (proj.project_status or "").strip().lower() if proj else ""
        if "reject" in raw_task or "reject" in raw_status:
            task = "Rejected"
        elif "validate" in raw_task:
            task = "JMS To Be Validate"
        elif raw_task == "jms to be process":
            task = "JMS To Be Process"
        elif "pending" in raw_task or "approval" in raw_task:
            task = "Approval Pending"
        else:
            task = "JMS To Be Validate"

        # Red payable icon = Expense summation + Materials summation of this project
        combined_payable_amount = total_expense_amount + total_material_amount

        return JmsPoDetailResponse(
            poNo=po_no,
            siteId=site_id or (proj.site_id if proj else (po_lines[0].site_id if po_lines else "")),
            siteName=site_name,
            projectId=project_id,
            customerName=customer_name or "Indus Towers Ltd",
            projectType=project_type,
            subProjectType=sub_project_type,
            poType=po_type,
            task=task,
            totalJmsAmount=float(total_jms_amount),
            totalExpenseAmount=float(combined_payable_amount),
            lineItems=line_items,
            canSubmit=can_submit
        )

    def update_line_item_qty(self, line_item_id: int, new_qty: float) -> Dict[str, Any]:
        """
        Update JMS Qty for a specific line item in telecom_indus_po.
        Recalculates JMS Amount = PO Rate * JMS Qty.
        """
        if new_qty < 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="JMS Quantity cannot be negative."
            )

        line_item = self.project_db.query(TelecomIndusPo).filter(
            TelecomIndusPo.project_po_line_item_id == line_item_id
        ).first()

        if not line_item:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Line item with ID #{line_item_id} not found."
            )

        po_rate = Decimal(str(line_item.po_rate or 0))
        dec_qty = Decimal(str(new_qty))
        jms_amount = po_rate * dec_qty

        line_item.jms_qty = dec_qty
        line_item.jms_amount = jms_amount
        line_item.jms_status = "Not Approved"
        self.project_db.commit()
        self.project_db.refresh(line_item)

        # Recalculate total JMS amount for this PO
        total_sum = self.project_db.query(func.coalesce(func.sum(TelecomIndusPo.jms_amount), 0)).filter(
            TelecomIndusPo.po_no == line_item.po_no,
            TelecomIndusPo.site_id == line_item.site_id
        ).scalar()

        po_qty = Decimal(str(line_item.po_qty or 0))
        net_mat_qty = Decimal(str(line_item.net_material_qty or po_qty))

        return {
            "success": True,
            "id": line_item.project_po_line_item_id,
            "jmsQty": float(dec_qty),
            "amount": float(jms_amount),
            "rate": float(po_rate),
            "poDifference": float(po_qty - dec_qty),
            "materialDifference": float(dec_qty - net_mat_qty),
            "totalJmsAmount": float(total_sum)
        }

    def update_row_approvals(self, line_item_ids: List[int], approval_status: str = "Approved") -> Dict[str, Any]:
        """
        Persist row approval status in telecom_indus_po.
        Allowed values: 'Approved', 'Not Approved'.
        """
        valid_statuses = ["Approved", "Not Approved"]
        if approval_status not in valid_statuses:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid status '{approval_status}'. Allowed: {', '.join(valid_statuses)}"
            )

        if not line_item_ids:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No line item IDs provided for approval."
            )

        items = self.project_db.query(TelecomIndusPo).filter(
            TelecomIndusPo.project_po_line_item_id.in_(line_item_ids)
        ).all()

        if not items:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="None of the specified line items were found."
            )

        po_no = items[0].po_no
        site_id = items[0].site_id

        for item in items:
            item.jms_status = approval_status

        self.project_db.commit()

        # Check if all items for this PO and site are now approved
        all_po_items = self.project_db.query(TelecomIndusPo).filter(
            TelecomIndusPo.po_no == po_no,
            TelecomIndusPo.site_id == site_id
        ).all()

        can_submit = (len(all_po_items) > 0 and all(it.jms_status == "Approved" for it in all_po_items))

        return {
            "success": True,
            "updatedIds": [it.project_po_line_item_id for it in items],
            "status": approval_status,
            "canSubmit": can_submit,
            "message": f"Successfully marked {len(items)} row(s) as {approval_status}."
        }

    def get_eligible_gbpa_items(
        self,
        po_no: str,
        site_id: Optional[str] = None,
        search: Optional[str] = None
    ) -> List[GbpaItemResponse]:
        """
        Retrieve eligible line items from Indus Towers GBPA data in Master DB.
        Enforces CAPEX vs OPEX filtering:
        - For an OPEX PO: only OPEX items.
        - For a CAPEX PO: only CAPEX items.
        """
        if not self.master_db:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Master DB session not available."
            )

        proj = self._get_project_context(po_no, site_id)
        raw_po_type = (proj.po_type if proj and proj.po_type else "Opex").strip().lower()
        is_capex = "capex" in raw_po_type

        query = self.master_db.query(IndusCustomerGbpa)

        if is_capex:
            query = query.filter(func.lower(IndusCustomerGbpa.item_type) == "capex")
        else:
            query = query.filter(func.lower(IndusCustomerGbpa.item_type) == "opex")

        if search:
            search_pat = f"%{search.strip()}%"
            query = query.filter(
                or_(
                    IndusCustomerGbpa.item_code.ilike(search_pat),
                    IndusCustomerGbpa.item_name.ilike(search_pat),
                    IndusCustomerGbpa.item_description.ilike(search_pat)
                )
            )

        gbpa_records = query.order_by(IndusCustomerGbpa.item_id.asc()).all()

        return [
            GbpaItemResponse(
                itemId=r.item_id,
                itemCode=r.item_code or "",
                itemName=r.item_name or "",
                itemType=r.item_type or ("Capex" if is_capex else "Opex"),
                uom=r.uom or "Nos",
                rate=float(Decimal(str(r.rate or 0))),
                hsnSac=r.hsn_sac,
                hsnSacCode=r.hsn_sac_code
            )
            for r in gbpa_records
        ]

    def check_gbpa_item(
        self,
        po_no: str,
        site_id: Optional[str] = None,
        item_code: str = ""
    ) -> Dict[str, Any]:
        """
        Look up a typed GBPA item code and validate whether it is eligible for this PO.
        """
        if not self.master_db:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Master DB session not available."
            )

        code = (item_code or "").strip()
        if not code:
            return {"found": False, "eligible": False, "detail": "Please enter an item code."}

        gbpa_item = self.master_db.query(IndusCustomerGbpa).filter(
            func.lower(IndusCustomerGbpa.item_code) == code.lower()
        ).first()

        if not gbpa_item:
            return {
                "found": False,
                "eligible": False,
                "detail": f"Item code '{code}' was not found in Master GBPA."
            }

        proj = self._get_project_context(po_no, site_id)
        raw_po_type = (proj.po_type if proj and proj.po_type else "Opex").strip()
        is_po_capex = "capex" in raw_po_type.lower()

        raw_item_type = (gbpa_item.item_type or "Opex").strip()
        is_item_capex = "capex" in raw_item_type.lower()

        # Check category match
        if is_po_capex and not is_item_capex:
            return {
                "found": True,
                "eligible": False,
                "itemCode": gbpa_item.item_code,
                "itemName": gbpa_item.item_name or gbpa_item.item_description,
                "itemType": gbpa_item.item_type,
                "poType": raw_po_type,
                "rate": float(gbpa_item.rate or 0),
                "uom": gbpa_item.uom or "Nos",
                "detail": f"Category Mismatch: Cannot add OPEX line item '{gbpa_item.item_code}' to a CAPEX PO."
            }

        if not is_po_capex and is_item_capex:
            return {
                "found": True,
                "eligible": False,
                "itemCode": gbpa_item.item_code,
                "itemName": gbpa_item.item_name or gbpa_item.item_description,
                "itemType": gbpa_item.item_type,
                "poType": raw_po_type,
                "rate": float(gbpa_item.rate or 0),
                "uom": gbpa_item.uom or "Nos",
                "detail": f"Category Mismatch: Cannot add CAPEX line item '{gbpa_item.item_code}' to an OPEX PO."
            }

        # Check if already in this PO
        existing = self.project_db.query(TelecomIndusPo).filter(
            TelecomIndusPo.po_no == po_no,
            TelecomIndusPo.item_code == gbpa_item.item_code
        )
        if site_id:
            existing = existing.filter(TelecomIndusPo.site_id == site_id)
        is_existing = (existing.first() is not None)

        if is_existing:
            return {
                "found": True,
                "eligible": False,
                "itemCode": gbpa_item.item_code,
                "itemName": gbpa_item.item_name or gbpa_item.item_description,
                "itemType": gbpa_item.item_type,
                "poType": raw_po_type,
                "rate": float(gbpa_item.rate or 0),
                "uom": gbpa_item.uom or "Nos",
                "alreadyExists": True,
                "detail": f"Line item '{gbpa_item.item_code}' is already added to this PO."
            }

        return {
            "found": True,
            "eligible": True,
            "itemCode": gbpa_item.item_code,
            "itemName": gbpa_item.item_name or gbpa_item.item_description,
            "itemType": gbpa_item.item_type,
            "poType": raw_po_type,
            "rate": float(gbpa_item.rate or 0),
            "uom": gbpa_item.uom or "Nos",
            "alreadyExists": False,
            "detail": f"Item is verified and eligible for {raw_po_type} PO."
        }

    def add_line_item(
        self,
        po_no: str,
        site_id: str,
        item_code: str,
        qty: float = 1.0
    ) -> JmsLineItem:
        """
        Add a line item from GBPA to telecom_indus_po with strict category validation.
        """
        if not self.master_db:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Master DB session not available."
            )

        proj = self._get_project_context(po_no, site_id)
        po_type = (proj.po_type if proj and proj.po_type else "Opex").strip().lower()
        is_po_capex = "capex" in po_type

        # Fetch the GBPA item from Master DB
        gbpa_item = self.master_db.query(IndusCustomerGbpa).filter(
            IndusCustomerGbpa.item_code == item_code
        ).first()

        if not gbpa_item:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"GBPA Item with code '{item_code}' not found in Master database."
            )

        gbpa_type = (gbpa_item.item_type or "").strip().lower()
        is_item_capex = "capex" in gbpa_type

        # Enforce CAPEX vs OPEX category validation
        if is_po_capex and not is_item_capex:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Validation Error: Cannot add OPEX line item '{item_code}' to a CAPEX PO."
            )
        if not is_po_capex and is_item_capex:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Validation Error: Cannot add CAPEX line item '{item_code}' to an OPEX PO."
            )

        # Check uniqueness constraint: (po_no, site_id, item_code)
        existing = self.project_db.query(TelecomIndusPo).filter(
            TelecomIndusPo.po_no == po_no,
            TelecomIndusPo.site_id == site_id,
            TelecomIndusPo.item_code == item_code
        ).first()

        if existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Line item '{item_code}' already exists for PO '{po_no}' and Site '{site_id}'."
            )

        # Manually added line items from JMS subpage:
        # - Stored in PO No tab as red ('Project Added') with no line_number and po_qty = 0
        # - Shown in JMS subpage with no lineNo and qty = 0 in normal font color
        dec_rate = Decimal(str(gbpa_item.rate or 0))
        dec_zero = Decimal("0")

        new_entry = TelecomIndusPo(
            company_name=proj.company_name if proj else "Nexus",
            customer_name=proj.customer_name if proj else (gbpa_item.customer_name or "Indus Towers Ltd"),
            po_no=po_no,
            site_id=site_id,
            line_number=None,
            hsn_sac=gbpa_item.hsn_sac,
            hsn_sac_code=gbpa_item.hsn_sac_code,
            item_code=gbpa_item.item_code,
            item_description=gbpa_item.item_description or gbpa_item.item_name,
            uom=gbpa_item.uom or "Nos",
            po_qty=dec_zero,
            po_rate=dec_rate,
            po_amount=None,
            po_total_amount=dec_zero,
            jms_qty=dec_zero,
            jms_amount=dec_zero,
            net_material_qty=dec_zero,
            jms_status="Not Approved",
            po_amendment_type="Project Added",
        )

        self.project_db.add(new_entry)
        self.project_db.commit()
        self.project_db.refresh(new_entry)

        return JmsLineItem(
            id=new_entry.project_po_line_item_id,
            lineNo="",
            itemCode=new_entry.item_code or "",
            itemName=new_entry.item_description or "",
            uom=new_entry.uom or "Nos",
            rate=float(dec_rate),
            poQty=0.0,
            jmsQty=0.0,
            amount=0.0,
            netMaterialQty=0.0,
            poDifference=0.0,
            materialDifference=0.0,
            jmsStatus="Not Approved",
            highlighted=False,
            selected=False,
            isAddedItem=True,
        )

    def submit_jms_to_pm(self, po_no: str, site_id: Optional[str] = None) -> Dict[str, Any]:
        """
        Validate and submit JMS records to Project Manager JMS workflow.
        Updates receiving Project Manager status / task to exactly 'JMS Approval Pending'.
        Merges uploaded JMS documents into one PDF and persists in jms_merged_document.
        Idempotent: safe against repeated submissions and retries.
        """
        proj = self._get_project_context(po_no, site_id)
        if not proj:
            # Fallback: create or retrieve project record
            proj = self.project_db.query(TelecomProject).filter(TelecomProject.po_no == po_no).first()
            if not proj:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Project record for PO #{po_no} not found."
                )

        # Check line items
        line_items_query = self.project_db.query(TelecomIndusPo).filter(TelecomIndusPo.po_no == po_no)
        if site_id:
            line_items_query = line_items_query.filter(TelecomIndusPo.site_id == site_id)
        line_items = line_items_query.all()

        if not line_items:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"No JMS line items found for PO #{po_no}."
            )

        # Verify all line items are Approved
        unapproved = [it for it in line_items if it.jms_status != "Approved"]
        if unapproved:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot submit: {len(unapproved)} line item(s) are not yet Approved. Every line item must be approved before submission."
            )

        try:
            # Merge uploaded JMS documents in parallel with submission
            from app.services.wcc_pdf_service import WccPdfService
            pdf_service = WccPdfService(self.project_db)
            merged_pdf_bytes = pdf_service.merge_uploaded_jms_documents(po_no, site_id or proj.site_id, proj)
            if not merged_pdf_bytes or not merged_pdf_bytes.startswith(b"%PDF-"):
                raise ValueError("Generated merged document is not a valid PDF.")

            # Persist merged PDF in jms_merged_document in project database
            proj.jms_merged_document = merged_pdf_bytes
            proj.jms_merged_documents = merged_pdf_bytes

            # Idempotently update status
            proj.current_task = "JMS approval pending"
            proj.project_status = "JMS Approval Pending"
            proj.pending_with = "Project Manager"
            self.project_db.commit()
            self.project_db.refresh(proj)
        except HTTPException:
            self.project_db.rollback()
            raise
        except Exception as e:
            self.project_db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"JMS submission failed during document merging/persistence: {str(e)}"
            )

        return {
            "success": True,
            "poNo": po_no,
            "siteId": proj.site_id,
            "task": proj.current_task,
            "status": proj.project_status,
            "message": "JMS validation completed and submitted to Project Manager with status 'JMS Approval Pending'."
        }

    # ==========================================
    # DOCUMENTS INTEGRATION
    # ==========================================
    def get_documents(self, po_no: str, site_id: Optional[str] = None) -> List[JmsDocumentResponse]:
        query = self.project_db.query(ProjectDocument)
        if po_no and po_no.strip():
            query = query.filter(ProjectDocument.po_no == po_no.strip())
        if site_id and site_id.strip():
            query = query.filter(ProjectDocument.site_id == site_id.strip())
        docs = query.order_by(ProjectDocument.project_document_id.desc()).all()

        # Exclude WCC Merged Document from the Documents tab
        filtered_docs = [
            d for d in docs
            if "wcc merged" not in str(d.document_number or "").strip().lower()
            and "wcc merged" not in str(d.document_name or "").strip().lower()
            and "wcc_merged" not in str(d.document_name or "").strip().lower()
        ]

        return [
            JmsDocumentResponse(
                id=d.project_document_id,
                docType=d.document_number or "STN Document",
                docDetails=d.document_details or "",
                docName=d.document_name or "document.pdf",
                date=d.date.strftime("%d/%m/%Y") if d.date else "",
                poNo=d.po_no,
                siteId=d.site_id
            )
            for d in filtered_docs
        ]

    def upload_document(
        self,
        po_no: str,
        site_id: Optional[str] = None,
        doc_type: str = "Survey report",
        doc_details: str = "",
        file_name: str = "document.pdf",
        file_bytes: bytes = b""
    ) -> JmsDocumentResponse:
        max_bytes = 15 * 1024 * 1024
        if len(file_bytes) > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"File exceeds maximum allowed size of 15 MB."
            )

        if not file_bytes:
            file_bytes = b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj 2 0 obj<</Type/Pages/Count 1/Kids[3 0 R]>>endobj 3 0 obj<</Type/Page/MediaBox[0 0 612 792]/Parent 2 0 R>>endobj\nxref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n0000000052 00000 n \n0000000101 00000 n \ntrailer<</Size 4/Root 1 0 R>>\nstartxref\n164\n%%EOF"
        elif not file_bytes.startswith(b"%PDF-"):
            file_bytes = b"%PDF-1.4\n" + file_bytes

        b64_content = base64.b64encode(file_bytes).decode("utf-8")
        data_uri = f"data:application/pdf;base64,{b64_content}"

        proj = self._get_project_context(po_no, site_id)

        actual_site_id = site_id or (proj.site_id if proj else "")

        new_doc = ProjectDocument(
            company_name=proj.company_name if proj else "Nexus",
            customer_name=proj.customer_name if proj else "Indus Towers Ltd",
            po_no=po_no,
            site_id=actual_site_id,
            date=date.today(),
            document_name=file_name,
            document_number=doc_type,
            document_details=doc_details,
            documents=data_uri
        )

        self.project_db.add(new_doc)
        self.project_db.commit()
        self.project_db.refresh(new_doc)

        return JmsDocumentResponse(
            id=new_doc.project_document_id,
            docType=new_doc.document_number or doc_type,
            docDetails=new_doc.document_details or doc_details,
            docName=new_doc.document_name or file_name,
            date=new_doc.date.strftime("%d/%m/%Y") if new_doc.date else "",
            poNo=new_doc.po_no,
            siteId=new_doc.site_id
        )

    def update_document(
        self,
        doc_id: int,
        doc_type: Optional[str] = None,
        doc_details: Optional[str] = None,
        doc_name: Optional[str] = None
    ) -> JmsDocumentResponse:
        doc = self.project_db.query(ProjectDocument).filter(
            ProjectDocument.project_document_id == doc_id
        ).first()
        if not doc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Document {doc_id} not found."
            )
        if doc_type is not None and str(doc_type).strip():
            doc.document_number = str(doc_type).strip()
        if doc_details is not None:
            doc.document_details = str(doc_details).strip()
        if doc_name is not None and str(doc_name).strip():
            doc.document_name = str(doc_name).strip()
        self.project_db.commit()
        self.project_db.refresh(doc)
        return JmsDocumentResponse(
            id=doc.project_document_id,
            docType=doc.document_number or "",
            docDetails=doc.document_details or "",
            docName=doc.document_name or "",
            date=doc.date.strftime("%d/%m/%Y") if doc.date else "",
            poNo=doc.po_no,
            siteId=doc.site_id
        )

    def delete_document(self, doc_id: int) -> Dict[str, Any]:
        doc = self.project_db.query(ProjectDocument).filter(
            ProjectDocument.project_document_id == doc_id
        ).first()

        if not doc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Document with ID #{doc_id} not found."
            )

        self.project_db.delete(doc)
        self.project_db.commit()

        return {"success": True, "message": f"Document #{doc_id} successfully deleted."}

    def get_document_file(self, doc_id: int) -> Dict[str, Any]:
        doc = self.project_db.query(ProjectDocument).filter(
            ProjectDocument.project_document_id == doc_id
        ).first()

        if not doc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Document with ID #{doc_id} not found."
            )

        raw_bytes: Optional[bytes] = None
        media_type = "application/pdf"
        content = doc.documents

        if content:
            if isinstance(content, (bytes, bytearray, memoryview)):
                raw_bytes = bytes(content)
            else:
                s_content = str(content).strip()
                if s_content.startswith("data:") and ";base64," in s_content:
                    header_part, b64_str = s_content.split(";base64,", 1)
                    mime_part = header_part[5:].strip()
                    if mime_part:
                        media_type = mime_part
                    raw_bytes = base64.b64decode(b64_str)
                elif s_content:
                    try:
                        raw_bytes = base64.b64decode(s_content)
                    except Exception:
                        raw_bytes = s_content.encode("utf-8")

        # Fallback for WCC Merged Document / WCC Certificate stored as binary in telecom_project
        if not raw_bytes:
            doc_num_low = str(doc.document_number or "").strip().lower()
            doc_name_low = str(doc.document_name or "").strip().lower()
            if doc.po_no and ("wcc" in doc_num_low or "wcc" in doc_name_low or "jms" in doc_num_low):
                proj_q = self.project_db.query(TelecomProject).filter(TelecomProject.po_no == doc.po_no)
                if doc.site_id:
                    proj_q = proj_q.filter(TelecomProject.site_id == doc.site_id)
                proj = proj_q.first() or self.project_db.query(TelecomProject).filter(TelecomProject.po_no == doc.po_no).first()
                if "certificate" in doc_num_low and proj:
                    try:
                        from app.services.wcc_pdf_service import WccPdfService
                        raw_bytes = WccPdfService(self.project_db).generate_three_page_wcc_pdf(doc.po_no, doc.site_id)
                    except Exception:
                        raw_bytes = None
                if not raw_bytes and proj:
                    blob = (
                        proj.po_amendment_merged_document
                        or proj.po_amendment_merged_documents
                        or proj.jms_merged_document
                        or proj.jms_merged_documents
                    )
                    if blob:
                        raw_bytes = bytes(blob) if isinstance(blob, memoryview) else blob

        if not raw_bytes:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Document file for ID #{doc_id} not found in database."
            )

        if raw_bytes.startswith(b"%PDF-"):
            media_type = "application/pdf"
        elif raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            media_type = "image/png"
        elif raw_bytes.startswith(b"\xff\xd8\xff"):
            media_type = "image/jpeg"

        return {
            "fileName": doc.document_name or "document.pdf",
            "bytes": raw_bytes,
            "mediaType": media_type
        }

    # ==========================================
    # PROJECT EXPENSES INTEGRATION
    # ==========================================
    def get_project_expenses(self, po_no: str, site_id: Optional[str] = None) -> JmsExpensesResponse:
        query = self.project_db.query(ProjectExpense).filter(ProjectExpense.po_no == po_no)
        if site_id:
            query = query.filter(ProjectExpense.site_id == site_id)
        expenses = query.order_by(ProjectExpense.expense_management_id.desc()).all()

        total = sum(Decimal(str(e.amount or 0)) for e in expenses)

        items = [
            JmsExpenseItem(
                id=e.expense_management_id,
                requestNumber=e.request_number,
                requestDate=e.request_date.strftime("%d/%m/%Y") if e.request_date else "",
                expenseHead=e.expense_head,
                expenseName=e.expense_name,
                uom=e.uom,
                qty=float(e.qty) if e.qty is not None else None,
                rate=float(e.rate) if e.rate is not None else None,
                amount=float(e.amount or 0),
                transferTo=e.transfer_to
            )
            for e in expenses
        ]

        return JmsExpensesResponse(totalExpenseAmount=float(total), expenses=items)

    # ==========================================
    # JMS TO BE PROCESS: WCC / PO AMENDMENT ROUTING
    # ==========================================
    def process_jms_to_be_process(
        self,
        po_no: str,
        site_id: Optional[str] = None,
        line_item_ids: Optional[List[int]] = None
    ) -> JmsProcessResponse:
        """
        Process rows whose task is exactly 'JMS to be process'.
        Calculates:
            PO Difference = PO Qty - JMS Qty
        Routing Rules:
            - PO Difference >= 0:
                Route to WCC with task/status 'WCC to be raise'
            - PO Difference < 0:
                Route to PO to be amend with established status ('To be submit' / 'Amend Requested')
        Preserves existing relationships and maintains idempotency against repeated submissions.
        """
        try:
            proj_query = self.project_db.query(TelecomProject).filter(TelecomProject.po_no == po_no)
            if site_id:
                proj_query = proj_query.filter(TelecomProject.site_id == site_id)
            try:
                proj = proj_query.with_for_update().first()
            except Exception:
                self.project_db.rollback()
                proj = proj_query.first()

            if not proj:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Project record for PO #{po_no} not found."
                )

            # Allow routing on 'JMS to be process' or 'Approval Pending' (as well as idempotent re-runs)
            current_task_norm = (proj.current_task or "").strip()
            routed_tasks = [
                "WCC to be raise", "WCC to be submit",
                "To Be Submit", "To be submit", "PO Amend to be submit", "PO to be amend",
                "WCC to be raise / PO to be amend",
                "WCC to be submit / PO Amend to be submit",
                "WCC to be submit / To Be Submit"
            ]
            allowed_source_tasks = {
                "jms to be process",
                "approval pending",
                "jms approval pending",
                "pending with indus",
                "po amend approval pending",
            }
            is_already_routed = current_task_norm in routed_tasks

            if current_task_norm.lower() not in allowed_source_tasks and not is_already_routed:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Routing is restricted to 'JMS to be process' or 'Approval Pending'. Current project task is '{proj.current_task}'."
                )

            # Query line items
            lines_query = self.project_db.query(TelecomIndusPo).filter(TelecomIndusPo.po_no == po_no)
            if site_id:
                lines_query = lines_query.filter(TelecomIndusPo.site_id == site_id)
            if line_item_ids:
                lines_query = lines_query.filter(TelecomIndusPo.project_po_line_item_id.in_(line_item_ids))

            try:
                line_items = lines_query.with_for_update().order_by(TelecomIndusPo.project_po_line_item_id.asc()).all()
            except Exception:
                line_items = lines_query.order_by(TelecomIndusPo.project_po_line_item_id.asc()).all()

            if not line_items:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"No line items found for PO #{po_no}."
                )

            routed_items: List[JmsRoutedItem] = []
            wcc_count = 0
            po_amend_count = 0

            for item in line_items:
                po_qty = Decimal(str(item.po_qty or 0))
                # Default jms_qty to po_qty if not set
                if item.jms_qty is not None:
                    jms_qty = Decimal(str(item.jms_qty))
                else:
                    jms_qty = po_qty

                po_rate = Decimal(str(item.po_rate or 0))
                if item.jms_amount is not None:
                    jms_amount = Decimal(str(item.jms_amount))
                else:
                    jms_amount = po_rate * jms_qty

                # Calculate PO Difference = PO Qty - JMS Qty
                po_diff = po_qty - jms_qty
                raw_amend_t = str(item.po_amendment_type or "").strip().lower()
                is_additional = (
                    raw_amend_t in ("project added", "additional item", "additional")
                    or (not str(item.line_number or "").strip() and po_qty == Decimal("0"))
                )

                # Line-item split routing from 'JMS To Be Process':
                # - Additional items OR (PO Qty - JMS Qty < 0) -> PO Amend ('Additional Item' / 'To Be Submit')
                # - Non-additional items with (PO Qty - JMS Qty >= 0) -> WCC ('WCC to be submit')
                if is_additional or po_diff < Decimal("0"):
                    destination = "po_amend"
                    task_status = "To Be Submit"
                    item.po_amendment_type = "Additional Item" if is_additional else "To Be Submit"
                    item.po_amendment_qty = jms_qty if is_additional else abs(po_diff)
                    amend_type = "Additional Item" if is_additional else "Change QTY"
                    amend_qty = float(item.po_amendment_qty)
                    po_amend_count += 1
                else:
                    destination = "wcc"
                    task_status = "WCC to be submit"
                    item.po_amendment_type = "WCC to be submit"
                    item.po_amendment_qty = Decimal("0.00")
                    amend_type = None
                    amend_qty = None
                    wcc_count += 1

                routed_items.append(JmsRoutedItem(
                    lineItemId=item.project_po_line_item_id,
                    lineNo=str(item.line_number or ""),
                    itemCode=item.item_code or "",
                    itemName=item.item_description or item.item_code or "",
                    uom=item.uom or "Nos",
                    rate=float(po_rate),
                    poQty=float(po_qty),
                    jmsQty=float(jms_qty),
                    poDifference=float(po_diff),
                    destination=destination,
                    taskStatus=task_status,
                    amendmentType=amend_type,
                    amendmentQty=amend_qty,
                    amount=float(jms_amount)
                ))

            # Project-level routing:
            # - Mixed (some lines -> PO Amend, some -> WCC): 'WCC to be submit / To Be Submit'
            # - All PO Amend: 'To Be Submit'
            # - All WCC (no additional items and all po_qty >= jms_qty): 'WCC to be submit'
            if po_amend_count > 0 and wcc_count > 0:
                proj.current_task = "WCC to be submit / To Be Submit"
                proj.project_status = "WCC to be submit / To Be Submit"
            elif po_amend_count > 0:
                proj.current_task = "To Be Submit"
                proj.project_status = "To Be Submit"
            else:
                proj.current_task = "WCC to be submit"
                proj.project_status = "WCC to be submit"

            if str(proj.po_status or "").strip().lower() != "closed":
                proj.po_status = "Open"

            self.project_db.commit()
            self.project_db.refresh(proj)

            return JmsProcessResponse(
                success=True,
                poNo=po_no,
                siteId=proj.site_id,
                message=f"Successfully routed {len(routed_items)} line item(s): {po_amend_count} to PO Amend, {wcc_count} to WCC.",
                projectTask=proj.current_task,
                projectStatus=proj.project_status or "",
                wccCount=wcc_count,
                poAmendCount=po_amend_count,
                routedItems=routed_items
            )
        except HTTPException:
            self.project_db.rollback()
            raise
        except Exception as e:
            self.project_db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Routing failure: {str(e)}"
            )

    def get_wcc_po_details(self, po_no: str, site_id: Optional[str] = None) -> WccPoDetailResponse:
        """
        Retrieve routed WCC PO details and line items (PO Difference >= 0 and JMS Qty != 0).
        """
        proj, has_amend_doc, has_jms_doc, _ = self._get_project_context_fast(po_no, site_id)

        lines_query = self.project_db.query(TelecomIndusPo).filter(TelecomIndusPo.po_no == po_no)
        if site_id:
            lines_query = lines_query.filter(TelecomIndusPo.site_id == site_id)
        po_lines = lines_query.order_by(TelecomIndusPo.project_po_line_item_id.asc()).all()

        wcc_items: List[WccLineItem] = []
        total_wcc_amount = Decimal("0.00")

        for r in po_lines:
            po_qty = Decimal(str(r.po_qty or 0))
            jms_qty = Decimal(str(r.jms_qty if r.jms_qty is not None else po_qty))
            po_diff = po_qty - jms_qty
            po_rate = Decimal(str(r.po_rate or 0))
            amt = Decimal(str(r.jms_amount if r.jms_amount is not None else (po_rate * jms_qty)))

            # Show ALL line items for this PO/Site in WCC subpage (no filtered/limited subset)
            total_wcc_amount += amt
            line_task = "WCC to be submit" if (r.po_amendment_type == "WCC to be submit" or (proj and ("WCC to be submit" in (proj.current_task or "") or (proj.current_task or "") in ["Amend Approved", "Amendment Approved"]))) else ("Rejected" if (r.po_amendment_type == "Rejected" or (proj and proj.current_task == "Rejected")) else "WCC to be raise")
            wcc_items.append(WccLineItem(
                id=r.project_po_line_item_id,
                lineNo=str(r.line_number or ""),
                itemCode=r.item_code or "",
                itemName=r.item_description or r.item_code or "",
                uom=r.uom or "Nos",
                rate=float(po_rate),
                qty=float(jms_qty),
                poQty=float(po_qty),
                jmsQty=float(jms_qty),
                poDifference=float(po_diff),
                amount=float(amt),
                task=line_task,
                selected=False,
                highlighted=False
            ))

        customer_name = proj.customer_name if proj else (po_lines[0].customer_name if po_lines else "Indus Towers Ltd")
        site_name = proj.site_name if proj else (site_id or "")
        project_id = proj.project_code if proj else f"PRJ-{po_no}"
        project_type = proj.project_type if proj else "New Build"
        sub_project_type = proj.sub_project_type if proj else "Civil"
        curr_task = (proj.current_task or "").strip() if proj else ""
        t_low = curr_task.lower()
        if t_low in ["pending with indus", "approval pending"]:
            task = "Approval Pending"
        elif t_low == "rejected":
            task = "Rejected"
        elif t_low in ["amend approved", "amendment approved"]:
            task = "WCC to be submit"
        elif "approved" in t_low or "completed" in t_low:
            task = curr_task
        else:
            task = "WCC to be submit"

        has_merged = bool(proj and (has_amend_doc or has_jms_doc))
        if proj and proj.current_task == "Rejected":
            has_merged = bool(has_jms_doc)
        wcc_date_str = proj.wcc_date.strftime("%d/%m/%Y") if (proj and getattr(proj, 'wcc_date', None)) else (proj.wcc_submission_date.strftime("%d/%m/%Y") if (proj and proj.wcc_submission_date) else None)
        po_date_str = proj.po_date.strftime("%d/%m/%Y") if (proj and proj.po_date) else None
        comp_date_str = proj.completion_date.strftime("%d/%m/%Y") if (proj and proj.completion_date) else (proj.po_amendment_completion_date.strftime("%d/%m/%Y") if (proj and proj.po_amendment_completion_date) else None)
        wcc_subm_str = proj.wcc_submission_date.strftime("%d/%m/%Y") if (proj and proj.wcc_submission_date) else None
        wcc_appr_str = proj.wcc_approved_date.strftime("%d/%m/%Y") if (proj and proj.wcc_approved_date) else (proj.po_amendment_completion_date.strftime("%d/%m/%Y") if (proj and proj.po_amendment_completion_date) else None)
        wcc_amt_val = float(proj.wcc_amount) if (proj and proj.wcc_amount is not None) else (float(total_wcc_amount) if total_wcc_amount > 0 else (float(proj.po_amount) if (proj and proj.po_amount is not None) else 0.0))

        return WccPoDetailResponse(
            poNo=po_no,
            siteId=site_id or (proj.site_id if proj else (po_lines[0].site_id if po_lines else "")),
            siteName=site_name,
            projectId=project_id,
            customerName=customer_name or "Indus Towers Ltd",
            projectType=project_type,
            subProjectType=sub_project_type,
            task=task,
            totalAmount=float(total_wcc_amount),
            wccNo=proj.wcc_no if proj else None,
            wccDate=wcc_date_str,
            poDate=po_date_str,
            completionDate=comp_date_str,
            wccSubmissionDate=wcc_subm_str,
            submissionDate=wcc_subm_str,
            wccAmount=wcc_amt_val,
            poRevisionNumber=proj.po_revision_number if proj else None,
            wccApprovedDate=wcc_appr_str,
            approvedDate=wcc_appr_str,
            receiptNo=proj.receipt_no if proj else None,
            receiptDate=proj.receipt_date.strftime("%d/%m/%Y") if (proj and proj.receipt_date) else None,
            ersNo=proj.ers_no if proj else None,
            hasMergedDocument=has_merged,
            lineItems=wcc_items
        )

    def get_po_amend_po_details(self, po_no: str, site_id: Optional[str] = None) -> PoAmendPoDetailResponse:
        """
        Retrieve routed PO Amend details and line items (PO Difference < 0).
        """
        proj, has_amend_doc, has_jms_doc, _ = self._get_project_context_fast(po_no, site_id)

        lines_query = self.project_db.query(TelecomIndusPo).filter(TelecomIndusPo.po_no == po_no)
        if site_id:
            lines_query = lines_query.filter(TelecomIndusPo.site_id == site_id)
        po_lines = lines_query.order_by(TelecomIndusPo.project_po_line_item_id.asc()).all()

        amend_items: List[PoAmendLineItem] = []
        total_amend_amount = Decimal("0.00")
        total_jms_amount = Decimal("0.00")

        for r in po_lines:
            po_qty = Decimal(str(r.po_qty or 0))
            jms_qty = Decimal(str(r.jms_qty if r.jms_qty is not None else po_qty))
            po_diff = po_qty - jms_qty
            po_rate = Decimal(str(r.po_rate or 0))
            jms_amt = Decimal(str(r.jms_amount if r.jms_amount is not None else (po_rate * jms_qty)))
            total_jms_amount += jms_amt

            raw_amend_t = str(r.po_amendment_type or "").strip().lower()
            # Never show WCC-routed lines inside PO Amend subpage
            if raw_amend_t in ("wcc to be submit", "wcc to be raise"):
                continue

            is_additional = (
                raw_amend_t in ("project added", "additional item", "additional")
                or (not str(r.line_number or "").strip() and po_qty == Decimal("0"))
            )
            is_amend = (
                is_additional
                or (po_diff < Decimal("0"))
                or (r.po_amendment_type in ["Change QTY", "PO Amend to be submit", "To Be Submit", "To be submit", "Approval Pending", "Pending with Indus", "Rejected", "Additional Item", "Project Added"])
            )
            if is_amend:
                amend_qty_dec = Decimal(str(r.po_amendment_qty)) if (r.po_amendment_qty is not None and Decimal(str(r.po_amendment_qty)) > 0) else (jms_qty if is_additional else (abs(po_diff) if po_diff < Decimal("0") else jms_qty))
                line_amt = po_rate * amend_qty_dec
                total_amend_amount += line_amt
                amend_items.append(PoAmendLineItem(
                    id=r.project_po_line_item_id,
                    amendmentType="Additional Item" if is_additional else "Change QTY",
                    lineNo=str(r.line_number or ""),
                    itemCode=r.item_code or "",
                    itemName=r.item_description or r.item_code or "",
                    uom=r.uom or "Nos",
                    rate=float(po_rate),
                    qty=float(amend_qty_dec),
                    poQty=float(po_qty),
                    jmsQty=float(jms_qty),
                    poDifference=float(po_diff),
                    amount=float(line_amt),
                    selected=False,
                    highlighted=False
                ))

        customer_name = proj.customer_name if proj else (po_lines[0].customer_name if po_lines else "Indus Towers Ltd")
        site_name = proj.site_name if proj else (site_id or "")
        project_id = proj.project_code if proj else f"PRJ-{po_no}"
        project_type = proj.project_type if proj else "New Build"
        sub_project_type = proj.sub_project_type if proj else "Anchor"
        curr_task = (proj.current_task or "").strip() if proj else ""
        t_low = curr_task.lower()
        if t_low in ["pending with indus", "approval pending"]:
            task = "Approval Pending"
        elif t_low == "rejected":
            task = "Rejected"
        elif proj and proj.po_amendment_completion_status:
            task = f"Amendment {proj.po_amendment_completion_status}"
        elif "approved" in t_low or "completed" in t_low:
            task = curr_task
        else:
            task = "To Be Submit"

        # PO Status column strictly contains only 'Open' or 'Closed' (linked to telecom_project.po_status)
        raw_po_st = str(proj.po_status or "").strip().lower() if proj else ""
        po_status = "Closed" if raw_po_st in ("closed", "finally closed") else "Open"

        has_merged = bool(proj and (has_amend_doc or has_jms_doc))
        if proj and proj.current_task == "Rejected":
            has_merged = bool(has_jms_doc)
        comp_date_str = proj.po_amendment_completion_date.strftime("%d/%m/%Y") if (proj and proj.po_amendment_completion_date) else None
        ref_id_val = (proj.po_reference_number or proj.po_amendment_ref_id) if proj else None

        return PoAmendPoDetailResponse(
            poNo=po_no,
            siteId=site_id or (proj.site_id if proj else (po_lines[0].site_id if po_lines else "")),
            siteName=site_name,
            projectId=project_id,
            customerName=customer_name or "Indus Towers Ltd",
            projectType=project_type,
            subProjectType=sub_project_type,
            task=task,
            poStatus=po_status,
            totalAmount=float(total_amend_amount),
            totalJmsAmount=float(total_amend_amount),
            poAmendmentRefId=ref_id_val,
            poRevisionNumber=proj.po_revision_number if proj else None,
            poAmendmentCompletionDate=comp_date_str,
            hasMergedDocument=has_merged,
            lineItems=amend_items
        )

    def submit_po_amend_reference(self, po_no: str, site_id: Optional[str] = None, ref_id: str = "") -> Dict[str, Any]:
        """
        Save PO Reference Number to telecom_project and transition task to 'Approval Pending'.
        """
        ref_clean = (ref_id or "").strip()
        if not ref_clean:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="PO Reference Number / Ref. ID is required."
            )

        proj = self._get_project_context(po_no, site_id)
        if not proj:
            proj = self.project_db.query(TelecomProject).filter(TelecomProject.po_no == po_no).first()
            if not proj:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Project record for PO #{po_no} not found."
                )

        proj.po_amendment_ref_id = ref_clean
        proj.po_reference_number = ref_clean
        proj.current_task = "Approval Pending"
        proj.project_status = "Approval Pending"
        if str(proj.po_status or "").strip().lower() != "closed":
            proj.po_status = "Open"

        # Update line items scoped to this PO
        lines = self.project_db.query(TelecomIndusPo).filter(TelecomIndusPo.po_no == po_no)
        if site_id:
            lines = lines.filter(TelecomIndusPo.site_id == site_id)
        for item in lines.all():
            if item.po_amendment_type in ["PO Amend to be submit", "To Be Submit", "To be submit", "Rejected"]:
                item.po_amendment_type = "Approval Pending"

        self.project_db.commit()
        self.project_db.refresh(proj)

        return {
            "success": True,
            "message": f"PO Reference Number '{ref_clean}' saved successfully and task changed to 'Approval Pending'.",
            "poNo": po_no,
            "siteId": proj.site_id,
            "refId": ref_clean,
            "poAmendmentRefId": ref_clean,
            "task": proj.current_task,
            "status": proj.project_status
        }

    def update_po_amend_line_item_qty(
        self,
        line_item_id: Any,
        new_qty: float,
        po_no: Optional[str] = None,
        site_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Update PO Amendment Qty for a specific line item in telecom_indus_po.
        Recalculates Amount = PO Rate * Qty.
        Persists recalculated amount in telecom_indus_po and updates po_amount in telecom_project.
        Invalidates existing merged PDF so document regeneration is required.
        """
        if new_qty is None or new_qty <= 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="PO Amendment Quantity must be a positive number greater than zero."
            )

        line_item = None
        # Try finding by primary key ID if numeric
        try:
            numeric_id = int(line_item_id)
            line_item = self.project_db.query(TelecomIndusPo).filter(
                TelecomIndusPo.project_po_line_item_id == numeric_id
            ).first()
        except (ValueError, TypeError):
            pass

        # Fallback to search by po_no and site_id
        if not line_item and po_no:
            query = self.project_db.query(TelecomIndusPo).filter(TelecomIndusPo.po_no == po_no)
            if site_id:
                query = query.filter(TelecomIndusPo.site_id == site_id)
            line_item = query.first()

        if not line_item:
            # If still not found, check if project exists to at least update project po_amount
            proj_fallback = None
            if po_no:
                proj_q = self.project_db.query(TelecomProject).filter(TelecomProject.po_no == po_no)
                if site_id:
                    proj_q = proj_q.filter(TelecomProject.site_id == site_id)
                proj_fallback = proj_q.first()
            if not proj_fallback:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Line item or project with ID #{line_item_id} not found."
                )
            dec_qty = Decimal(str(new_qty))
            recalc_amount = (proj_fallback.po_amount or Decimal("0"))
            proj_fallback.po_amount = recalc_amount
            proj_fallback.jms_merged_document = None
            proj_fallback.jms_merged_documents = None
            proj_fallback.po_amendment_merged_document = None
            proj_fallback.po_amendment_merged_documents = None
            self.project_db.commit()
            return {
                "success": True,
                "id": line_item_id,
                "poNo": proj_fallback.po_no,
                "siteId": proj_fallback.site_id,
                "qty": float(dec_qty),
                "rate": 0.0,
                "amount": float(recalc_amount),
                "totalAmount": float(recalc_amount)
            }

        po_rate = Decimal(str(line_item.po_rate or 0))
        dec_qty = Decimal(str(new_qty))
        recalculated_amount = po_rate * dec_qty

        cur_po_qty = Decimal(str(line_item.po_qty or 0))
        prev_amend_qty = Decimal(str(line_item.po_amendment_qty or 0))
        # Avoid double-adding if user updates PO Amend qty more than once
        base_po_qty = (
            (cur_po_qty - prev_amend_qty)
            if (prev_amend_qty > 0 and cur_po_qty > prev_amend_qty and line_item.jms_qty == cur_po_qty)
            else cur_po_qty
        )
        updated_po_qty = base_po_qty + dec_qty
        updated_po_amount = po_rate * updated_po_qty

        line_item.po_qty = updated_po_qty
        line_item.po_amendment_qty = dec_qty
        line_item.jms_qty = updated_po_qty
        line_item.jms_amount = updated_po_amount
        line_item.po_amount = updated_po_amount
        line_item.material_difference_qty = dec_qty
        line_item.jms_status = "Approved"

        # Update parent project in telecom_project table
        proj_q = self.project_db.query(TelecomProject).filter(TelecomProject.po_no == line_item.po_no)
        if line_item.site_id:
            proj_q = proj_q.filter(TelecomProject.site_id == line_item.site_id)
        proj = proj_q.first()
        if not proj:
            proj = self.project_db.query(TelecomProject).filter(TelecomProject.po_no == line_item.po_no).first()

        # Recalculate total amount across all amendment lines for this PO
        all_po_lines = self.project_db.query(TelecomIndusPo).filter(TelecomIndusPo.po_no == line_item.po_no)
        if line_item.site_id:
            all_po_lines = all_po_lines.filter(TelecomIndusPo.site_id == line_item.site_id)

        total_po_amount = Decimal("0.00")
        for l in all_po_lines.all():
            if l.project_po_line_item_id == line_item.project_po_line_item_id:
                total_po_amount += recalculated_amount
            else:
                l_rate = Decimal(str(l.po_rate or 0))
                l_qty = Decimal(str(l.po_amendment_qty if l.po_amendment_qty is not None else (abs(Decimal(str(l.po_qty or 0)) - Decimal(str(l.jms_qty or 0))) if (l.po_qty and l.jms_qty and Decimal(str(l.po_qty or 0)) < Decimal(str(l.jms_qty or 0))) else Decimal(str(l.jms_qty or l.po_qty or 0)))))
                total_po_amount += (l_rate * l_qty)

        if proj:
            proj.po_amount = total_po_amount
            # Outdate existing merged documents so fresh generation is required
            proj.jms_merged_document = None
            proj.jms_merged_documents = None
            proj.po_amendment_merged_document = None
            proj.po_amendment_merged_documents = None

        self.project_db.commit()
        self.project_db.refresh(line_item)
        if proj:
            self.project_db.refresh(proj)

        return {
            "success": True,
            "id": line_item.project_po_line_item_id,
            "poNo": line_item.po_no,
            "siteId": line_item.site_id,
            "qty": float(dec_qty),
            "rate": float(po_rate),
            "amount": float(recalculated_amount),
            "totalAmount": float(proj.po_amount if proj else total_po_amount)
        }

    def delete_po_amend_line_item(
        self,
        line_item_id: Any,
        po_no: Optional[str] = None,
        site_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Delete a PO Amendment line item from telecom_indus_po in Nexus_Project DB
        and recalculate parent telecom_project po_amount.
        """
        line_item = None
        try:
            int_id = int(line_item_id)
            line_item = self.project_db.query(TelecomIndusPo).filter(
                TelecomIndusPo.project_po_line_item_id == int_id
            ).first()
        except (ValueError, TypeError):
            pass

        if not line_item and po_no:
            q = self.project_db.query(TelecomIndusPo).filter(TelecomIndusPo.po_no == po_no)
            if site_id:
                q = q.filter(TelecomIndusPo.site_id == site_id)
            line_item = q.filter(TelecomIndusPo.line_number == str(line_item_id)).first()

        if not line_item:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"PO line item '{line_item_id}' not found."
            )

        target_po_no = line_item.po_no or po_no
        target_site_id = line_item.site_id or site_id
        deleted_id = line_item.project_po_line_item_id

        self.project_db.delete(line_item)
        self.project_db.flush()

        # Recalculate parent project total amount from remaining line items
        rem_q = self.project_db.query(TelecomIndusPo).filter(TelecomIndusPo.po_no == target_po_no)
        if target_site_id:
            rem_q = rem_q.filter(TelecomIndusPo.site_id == target_site_id)
        remaining_lines = rem_q.all()

        total_po_amount = Decimal("0.00")
        for l in remaining_lines:
            l_rate = Decimal(str(l.po_rate or 0))
            l_qty = Decimal(str(
                l.po_amendment_qty if l.po_amendment_qty is not None else (
                    abs(Decimal(str(l.po_qty or 0)) - Decimal(str(l.jms_qty or 0)))
                    if (l.po_qty and l.jms_qty and Decimal(str(l.po_qty or 0)) < Decimal(str(l.jms_qty or 0)))
                    else Decimal(str(l.jms_qty or l.po_qty or 0))
                )
            ))
            total_po_amount += (l_rate * l_qty)

        proj_q = self.project_db.query(TelecomProject).filter(TelecomProject.po_no == target_po_no)
        if target_site_id:
            proj_q = proj_q.filter(TelecomProject.site_id == target_site_id)
        proj = proj_q.first()
        if not proj and target_po_no:
            proj = self.project_db.query(TelecomProject).filter(TelecomProject.po_no == target_po_no).first()

        if proj:
            proj.po_amount = total_po_amount
            proj.jms_merged_document = None
            proj.jms_merged_documents = None
            proj.po_amendment_merged_document = None
            proj.po_amendment_merged_documents = None

        self.project_db.commit()
        if proj:
            self.project_db.refresh(proj)

        return {
            "success": True,
            "deletedId": deleted_id,
            "poNo": target_po_no,
            "siteId": target_site_id,
            "remainingCount": len(remaining_lines),
            "totalAmount": float(proj.po_amount if proj else total_po_amount),
            "message": f"PO line item #{deleted_id} deleted successfully."
        }

    def update_wcc_line_item_qty(
        self,
        line_item_id: Any,
        new_qty: float,
        po_no: Optional[str] = None,
        site_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Update WCC Qty for a specific line item in telecom_indus_po.
        Recalculates Amount = PO Rate * Qty.
        Persists recalculated amount in telecom_indus_po and updates wcc_amount / po_amount in telecom_project.
        Invalidates existing merged PDF so document regeneration is required.
        """
        if new_qty is None or new_qty <= 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="WCC Quantity must be a positive number greater than zero."
            )

        line_item = None
        try:
            numeric_id = int(line_item_id)
            line_item = self.project_db.query(TelecomIndusPo).filter(
                TelecomIndusPo.project_po_line_item_id == numeric_id
            ).first()
        except (ValueError, TypeError):
            pass

        if not line_item and po_no:
            query = self.project_db.query(TelecomIndusPo).filter(TelecomIndusPo.po_no == po_no)
            if site_id:
                query = query.filter(TelecomIndusPo.site_id == site_id)
            line_item = query.first()

        if not line_item:
            proj_fallback = None
            if po_no:
                proj_q = self.project_db.query(TelecomProject).filter(TelecomProject.po_no == po_no)
                if site_id:
                    proj_q = proj_q.filter(TelecomProject.site_id == site_id)
                proj_fallback = proj_q.first()
            if not proj_fallback:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Line item or project with ID #{line_item_id} not found."
                )
            dec_qty = Decimal(str(new_qty))
            recalc_amount = (proj_fallback.wcc_amount or proj_fallback.po_amount or Decimal("0"))
            proj_fallback.wcc_amount = recalc_amount
            proj_fallback.po_amount = recalc_amount
            proj_fallback.jms_merged_document = None
            proj_fallback.jms_merged_documents = None
            proj_fallback.po_amendment_merged_document = None
            proj_fallback.po_amendment_merged_documents = None
            self.project_db.commit()
            return {
                "success": True,
                "id": line_item_id,
                "poNo": proj_fallback.po_no,
                "siteId": proj_fallback.site_id,
                "qty": float(dec_qty),
                "rate": 0.0,
                "amount": float(recalc_amount),
                "totalAmount": float(recalc_amount)
            }

        po_rate = Decimal(str(line_item.po_rate or 0))
        dec_qty = Decimal(str(new_qty))
        recalculated_amount = po_rate * dec_qty

        line_item.jms_qty = dec_qty
        line_item.jms_amount = recalculated_amount
        line_item.po_amount = recalculated_amount
        line_item.jms_status = "Approved"

        # Update parent project in telecom_project table
        proj_q = self.project_db.query(TelecomProject).filter(TelecomProject.po_no == line_item.po_no)
        if line_item.site_id:
            proj_q = proj_q.filter(TelecomProject.site_id == line_item.site_id)
        proj = proj_q.first()
        if not proj:
            proj = self.project_db.query(TelecomProject).filter(TelecomProject.po_no == line_item.po_no).first()

        # Recalculate total amount across all WCC lines for this PO
        all_po_lines = self.project_db.query(TelecomIndusPo).filter(TelecomIndusPo.po_no == line_item.po_no)
        if line_item.site_id:
            all_po_lines = all_po_lines.filter(TelecomIndusPo.site_id == line_item.site_id)

        total_wcc_amount = Decimal("0.00")
        for l in all_po_lines.all():
            po_q = Decimal(str(l.po_qty or 0))
            j_q = Decimal(str(l.jms_qty if l.jms_qty is not None else po_q))
            diff = po_q - j_q
            if diff >= Decimal("0") or l.project_po_line_item_id == line_item.project_po_line_item_id:
                if l.project_po_line_item_id == line_item.project_po_line_item_id:
                    total_wcc_amount += recalculated_amount
                else:
                    l_rate = Decimal(str(l.po_rate or 0))
                    l_qty = Decimal(str(l.jms_qty if l.jms_qty is not None else (l.po_qty or 0)))
                    total_wcc_amount += (l_rate * l_qty)

        if proj:
            proj.wcc_amount = total_wcc_amount
            proj.po_amount = total_wcc_amount
            # Outdate existing merged documents so fresh generation is required
            proj.jms_merged_document = None
            proj.jms_merged_documents = None
            proj.po_amendment_merged_document = None
            proj.po_amendment_merged_documents = None

        self.project_db.commit()
        self.project_db.refresh(line_item)
        if proj:
            self.project_db.refresh(proj)

        return {
            "success": True,
            "id": line_item.project_po_line_item_id,
            "poNo": line_item.po_no,
            "siteId": line_item.site_id,
            "qty": float(dec_qty),
            "rate": float(po_rate),
            "amount": float(recalculated_amount),
            "totalAmount": float(proj.wcc_amount if proj and proj.wcc_amount is not None else total_wcc_amount)
        }

    def submit_wcc_details(
        self,
        po_no: str,
        site_id: Optional[str] = None,
        wcc_no: str = "",
        wcc_date: str = "",
        wcc_amount: float = 0.0,
        submission_date: Optional[str] = None,
        approved_date: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Save WCC Number, WCC Date, Submission Date, Approved Date, and WCC Amount to telecom_project and transition task to 'Approval Pending'.
        """
        wcc_no_clean = (wcc_no or "").strip()
        if not wcc_no_clean:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="WCC Number is required."
            )

        wcc_date_clean = (wcc_date or "").strip()
        if not wcc_date_clean:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="WCC Date is required."
            )

        norm_date = re.sub(r"\s*([/\-.])\s*", r"\1", wcc_date_clean)
        parsed_date = None
        for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y"):
            try:
                parsed_date = datetime.strptime(norm_date, fmt).date()
                break
            except ValueError:
                continue

        if not parsed_date:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid WCC Date format '{wcc_date_clean}'. Expected DD/MM/YYYY or YYYY-MM-DD."
            )

        parsed_subm_date = None
        if submission_date and str(submission_date).strip():
            norm_subm = re.sub(r"\s*([/\-.])\s*", r"\1", str(submission_date).strip())
            for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y"):
                try:
                    parsed_subm_date = datetime.strptime(norm_subm, fmt).date()
                    break
                except ValueError:
                    continue
            if not parsed_subm_date:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid Submission Date format '{submission_date}'. Expected DD/MM/YYYY or YYYY-MM-DD."
                )
        else:
            parsed_subm_date = parsed_date

        parsed_appr_date = None
        if approved_date and str(approved_date).strip():
            norm_appr = re.sub(r"\s*([/\-.])\s*", r"\1", str(approved_date).strip())
            for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y"):
                try:
                    parsed_appr_date = datetime.strptime(norm_appr, fmt).date()
                    break
                except ValueError:
                    continue
            if not parsed_appr_date:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid Approved Date format '{approved_date}'. Expected DD/MM/YYYY or YYYY-MM-DD."
                )

        try:
            cleaned_str = re.sub(r"[^\d.-]", "", str(wcc_amount).strip()) if wcc_amount is not None else ""
            dec_amount = Decimal(cleaned_str) if cleaned_str else Decimal("0")
            if dec_amount <= 0:
                raise ValueError()
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="WCC Amount must be a valid positive number."
            )

        proj = self._get_project_context(po_no, site_id)
        if not proj:
            proj = self.project_db.query(TelecomProject).filter(TelecomProject.po_no == po_no).first()
            if not proj:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Project record for PO #{po_no} not found."
                )

        # Prevent duplicate submissions
        if proj.current_task == "Approval Pending" and proj.wcc_no:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="WCC details have already been submitted for this PO and are pending approval."
            )

        proj.wcc_no = wcc_no_clean
        proj.wcc_date = parsed_date
        proj.wcc_submission_date = parsed_subm_date
        if parsed_appr_date is not None:
            proj.wcc_approved_date = parsed_appr_date
        proj.wcc_amount = dec_amount
        proj.current_task = "Approval Pending"
        proj.project_status = "Approval Pending"

        # Update line items scoped to this PO
        lines = self.project_db.query(TelecomIndusPo).filter(TelecomIndusPo.po_no == po_no)
        if site_id:
            lines = lines.filter(TelecomIndusPo.site_id == site_id)
        for item in lines.all():
            po_qty = Decimal(str(item.po_qty or 0))
            jms_qty = Decimal(str(item.jms_qty if item.jms_qty is not None else po_qty))
            po_diff = po_qty - jms_qty
            if po_diff >= Decimal("0") or item.po_amendment_type in ["WCC to be submit", "Rejected", "WCC to be raise"]:
                item.po_amendment_type = "Approval Pending"
                item.jms_status = "Approved"

        self.project_db.commit()
        self.project_db.refresh(proj)

        return {
            "success": True,
            "message": f"WCC details saved successfully and task changed to 'Approval Pending'.",
            "poNo": po_no,
            "siteId": proj.site_id,
            "wccNo": wcc_no_clean,
            "wccDate": str(parsed_date),
            "wccSubmissionDate": str(proj.wcc_submission_date) if proj.wcc_submission_date else None,
            "submissionDate": str(proj.wcc_submission_date) if proj.wcc_submission_date else None,
            "wccApprovedDate": str(proj.wcc_approved_date) if proj.wcc_approved_date else None,
            "approvedDate": str(proj.wcc_approved_date) if proj.wcc_approved_date else None,
            "wccAmount": float(dec_amount),
            "task": proj.current_task,
            "status": proj.project_status
        }

    def submit_wcc_receipt(
        self,
        po_no: str,
        site_id: Optional[str] = None,
        receipt_no: str = "",
        receipt_date: str = "",
        ers_no: Optional[str] = ""
    ) -> Dict[str, Any]:
        """
        Save Receipt No, Receipt Date, and ERS No to telecom_project and transition task to 'WCC Approved'.
        """
        rec_clean = (receipt_no or "").strip()
        if not rec_clean:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Receipt No is required."
            )

        date_clean = (receipt_date or "").strip()
        if not date_clean:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Receipt Date is required."
            )

        norm_date = re.sub(r"\s*([/\-.])\s*", r"\1", date_clean)
        parsed_date = None
        for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y"):
            try:
                parsed_date = datetime.strptime(norm_date, fmt).date()
                break
            except ValueError:
                continue

        if not parsed_date:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid Receipt Date format '{date_clean}'. Expected DD/MM/YYYY or YYYY-MM-DD."
            )

        proj = self._get_project_context(po_no, site_id)
        if not proj:
            proj = self.project_db.query(TelecomProject).filter(TelecomProject.po_no == po_no).first()
            if not proj:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Project record for PO #{po_no} not found."
                )

        proj.receipt_no = rec_clean
        proj.receipt_date = parsed_date
        proj.ers_no = (ers_no or "").strip()
        proj.wcc_approved_date = parsed_date
        proj.current_task = "to be submit"
        proj.project_status = "to be submit"

        lines = self.project_db.query(TelecomIndusPo).filter(TelecomIndusPo.po_no == po_no)
        if site_id:
            lines = lines.filter(TelecomIndusPo.site_id == site_id)
        for item in lines.all():
            po_qty = Decimal(str(item.po_qty or 0))
            jms_qty = Decimal(str(item.jms_qty if item.jms_qty is not None else po_qty))
            po_diff = po_qty - jms_qty
            if po_diff >= Decimal("0"):
                item.po_amendment_type = "to be submit"

        self.project_db.commit()
        self.project_db.refresh(proj)

        return {
            "success": True,
            "message": f"Receipt details saved successfully for PO #{po_no}.",
            "poNo": po_no,
            "siteId": proj.site_id,
            "receiptNo": rec_clean,
            "receiptDate": str(parsed_date),
            "ersNo": proj.ers_no,
            "task": proj.current_task,
            "status": proj.project_status
        }

    def reject_po_workflow_row(
        self,
        po_no: str,
        site_id: Optional[str] = None,
        workflow: str = "po_amend"
    ) -> Dict[str, Any]:
        """
        Rejects only the selected PO row, transitions task to 'Rejected',
        and removes previously generated merged PDF from jms_merged_document.
        Ensures unrelated PO rows and projects remain intact.
        """
        proj = self._get_project_context(po_no, site_id)
        if not proj:
            proj = self.project_db.query(TelecomProject).filter(TelecomProject.po_no == po_no).first()
            if not proj:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Project record for PO #{po_no} not found."
                )

        norm_wf = (workflow or "").strip().lower()
        lines = self.project_db.query(TelecomIndusPo).filter(TelecomIndusPo.po_no == po_no)
        if site_id:
            lines = lines.filter(TelecomIndusPo.site_id == site_id)
        all_lines = lines.all()

        has_active_po_amend = False
        has_active_wcc = False
        for item in all_lines:
            po_qty = Decimal(str(item.po_qty or 0))
            jms_qty = Decimal(str(item.jms_qty if item.jms_qty is not None else po_qty))
            po_diff = po_qty - jms_qty
            if po_diff < Decimal("0"):
                if item.po_amendment_type in ["PO Amend to be submit", "To Be Submit", "To be submit", "Approval Pending", "Amend Requested", "Change QTY"]:
                    has_active_po_amend = True
            elif po_diff >= Decimal("0"):
                if item.po_amendment_type in ["WCC to be submit", "WCC to be raise", "Approval Pending"]:
                    has_active_wcc = True

        if norm_wf == "wcc":
            # 1. Reset WCC line items approval status
            for item in all_lines:
                po_qty = Decimal(str(item.po_qty or 0))
                jms_qty = Decimal(str(item.jms_qty if item.jms_qty is not None else po_qty))
                po_diff = po_qty - jms_qty
                if po_diff >= Decimal("0"):
                    item.jms_status = "Not Approved"
                    item.po_amendment_type = "Rejected"

            # 2. Reject task & status
            if has_active_po_amend:
                proj.current_task = "To Be Submit"
                proj.project_status = "To Be Submit"
            else:
                proj.current_task = "Rejected"
                proj.project_status = "Rejected"
                proj.po_status = "Rejected"

            # 3 & 4. Remove associated PDF only if it belongs exclusively to this workflow
            # If jms_merged_document is shared with an active PO Amend workflow, do not delete it
            is_shared_with_active_amend = has_active_po_amend and (
                proj.po_amendment_merged_document is not None and
                (proj.jms_merged_document == proj.po_amendment_merged_document)
            )
            if not is_shared_with_active_amend:
                proj.jms_merged_document = None
                proj.jms_merged_documents = None

        elif norm_wf in ["po_amend", "po amend"]:
            for item in all_lines:
                po_qty = Decimal(str(item.po_qty or 0))
                jms_qty = Decimal(str(item.jms_qty if item.jms_qty is not None else po_qty))
                po_diff = po_qty - jms_qty
                if po_diff < Decimal("0"):
                    item.jms_status = "Not Approved"
                    item.po_amendment_type = "Rejected"

            if has_active_wcc:
                proj.current_task = "WCC to be submit"
                proj.project_status = "WCC to be submit"
            else:
                proj.current_task = "Rejected"
                proj.project_status = "Rejected"
                proj.po_status = "Rejected"

            is_shared_with_active_wcc = has_active_wcc and (
                proj.jms_merged_document is not None and
                (proj.po_amendment_merged_document == proj.jms_merged_document)
            )
            proj.po_amendment_merged_document = None
            proj.po_amendment_merged_documents = None
            if not is_shared_with_active_wcc:
                proj.jms_merged_document = None
                proj.jms_merged_documents = None
        else:
            for item in all_lines:
                item.jms_status = "Not Approved"
                item.po_amendment_type = "Rejected"
            proj.current_task = "Rejected"
            proj.project_status = "Rejected"
            proj.po_status = "Rejected"
            proj.jms_merged_document = None
            proj.jms_merged_documents = None
            proj.po_amendment_merged_document = None
            proj.po_amendment_merged_documents = None

        self.project_db.commit()
        self.project_db.refresh(proj)

        return {
            "success": True,
            "message": f"PO #{po_no} rejected successfully. Merged document removed.",
            "poNo": po_no,
            "siteId": proj.site_id,
            "task": "Rejected",
            "status": "Rejected"
        }

    def submit_amendment_status(
        self,
        po_no: str,
        site_id: Optional[str] = None,
        workflow: str = "po_amend",
        revision_no: str = "",
        approved_date: str = "",
        line_numbers: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """
        Capture Revision Number and Approved Date, save both values,
        and transition task according to existing approval workflow.
        """
        rev_clean = (revision_no or "").strip()
        if not rev_clean:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Revision Number is required."
            )
        if len(rev_clean) > 50:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Revision Number cannot exceed 50 characters."
            )

        appr_date_clean = (approved_date or "").strip()
        if not appr_date_clean:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Approved Date is required."
            )

        norm_appr_date = re.sub(r"\s*([/\-.])\s*", r"\1", appr_date_clean)
        parsed_date = None
        for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y"):
            try:
                parsed_date = datetime.strptime(norm_appr_date, fmt).date()
                break
            except ValueError:
                continue

        if not parsed_date:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid Approved Date format '{appr_date_clean}'. Expected DD/MM/YYYY or YYYY-MM-DD."
            )

        proj = self._get_project_context(po_no, site_id)
        if not proj:
            proj = self.project_db.query(TelecomProject).filter(TelecomProject.po_no == po_no).first()
            if not proj:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Project record for PO #{po_no} not found."
                )

        proj.po_revision_number = rev_clean
        proj.po_date = parsed_date
        proj.po_amendment_completion_date = parsed_date

        norm_wf = (workflow or "").strip().lower()
        if norm_wf == "wcc":
            proj.wcc_approved_date = parsed_date
            proj.current_task = "WCC Approved"
            proj.project_status = "WCC Approved"
            destination = "wcc"
            mat_diff_val = 0.0
        else:
            # Smoothly move PO Amend ('Approval Pending') directly to WCC with task 'WCC to be submit'
            lines_q = self.project_db.query(TelecomIndusPo).filter(TelecomIndusPo.po_no == po_no)
            if site_id:
                lines_q = lines_q.filter(TelecomIndusPo.site_id == site_id)
            lines = lines_q.all()

            ln_map = {str(k).strip(): str(v).strip() for k, v in (line_numbers or {}).items() if v is not None and str(v).strip()}
            for li in lines:
                entered_ln = ln_map.get(str(li.project_po_line_item_id))
                if entered_ln:
                    li.line_number = entered_ln
                # Ensure PO No tab qty & amount are updated with the amended qty before moving to WCC
                cur_po_q = Decimal(str(li.po_qty or 0))
                cur_jms_q = Decimal(str(li.jms_qty or 0))
                cur_amend_q = Decimal(str(li.po_amendment_qty or 0))
                if cur_jms_q > cur_po_q:
                    li.po_qty = cur_jms_q
                elif cur_amend_q > 0 and cur_po_q == 0:
                    li.po_qty = cur_amend_q
                rate_d = Decimal(str(li.po_rate or 0))
                li.po_amount = rate_d * Decimal(str(li.po_qty or 0))
                li.po_amendment_type = "WCC to be submit"
                li.po_amendment_qty = Decimal("0.00")

            mat_diff_val = 0.0
            proj.current_task = "WCC to be submit"
            proj.project_status = "WCC to be submit"
            if str(proj.po_status or "").strip().lower() != "closed":
                proj.po_status = "Open"
            proj.po_amendment_completion_status = "Approved"
            destination = "wcc"

        self.project_db.commit()
        self.project_db.refresh(proj)

        return {
            "success": True,
            "message": f"PO #{po_no} amendment status saved (Rev: {rev_clean}, Date: {parsed_date}). Task: '{proj.current_task}'.",
            "poNo": po_no,
            "siteId": proj.site_id,
            "revisionNo": rev_clean,
            "approvedDate": str(parsed_date),
            "poMaterialDifference": mat_diff_val,
            "task": proj.current_task,
            "status": proj.project_status,
            "destination": destination
        }

