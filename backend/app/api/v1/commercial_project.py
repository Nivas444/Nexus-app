from typing import Optional, Dict, Any, List
from fastapi import APIRouter, Depends, Header, HTTPException, UploadFile, File, Form, status, Response, Query
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.cache import operational_data_cache
from app.db.session import get_db, get_project_db, get_accounts_db
from app.services.commercial_project_service import CommercialProjectService
from app.services.commercial_invoice_service import CommercialInvoiceService
from app.core.security import AuthenticatedUser, get_current_user
from app.schemas.commercial_project import (
    CommercialProjectListResponse,
    CommercialPoToBeOpenListResponse,
    CommercialBulkUploadResponse,
    CommercialProjectDeleteRequest,
    CommercialProjectDeleteResponse,
    SavePmProjectDetailsRequest,
    SavePmProjectDetailsResponse,
    WccSubmitDetailsRequest,
    CommercialInvoiceListResponse,
    CommercialInvoiceSubmitDetailsRequest,
    CommercialInvoiceSubmitHashRequest,
    CommercialReceivableListResponse,
    CommercialReceivableUpdateInvoiceAmountRequest,
    CommercialReceivableUpdateDeductionRequest,
    CommercialReceivableUpdateReceivedAmountRequest,
    CommercialIndusPaymentReceiptRequest,
    CommercialM1PaymentReceiptRequest
)

router = APIRouter(prefix="/commercial", tags=["Commercial Manager - New Project & PO"])


@router.get("/projects", response_model=CommercialProjectListResponse, summary="List New Projects from telecom_project")
def list_commercial_projects(
    db: Session = Depends(get_project_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Retrieves real Project records from PostgreSQL table `telecom_project` in `Nexus_Project DB`.
    """
    def _load():
        service = CommercialProjectService(db)
        return service.get_projects_list()

    return operational_data_cache.get_or_set("commercial:projects:list", _load, ttl=20.0)


@router.delete("/projects/{project_id}", summary="Delete Commercial Project")
def delete_commercial_project(
    project_id: str,
    db: Session = Depends(get_project_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Deletes a project record from PostgreSQL `telecom_project` table in `Nexus_Project DB`.
    """
    service = CommercialProjectService(db)
    success = service.delete_project(project_id)
    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' not found."
        )
    return {"success": True, "message": f"Project '{project_id}' deleted successfully."}


@router.post("/projects/delete", response_model=CommercialProjectDeleteResponse, summary="Bulk Delete Commercial Projects")
def bulk_delete_commercial_projects(
    payload: CommercialProjectDeleteRequest,
    db: Session = Depends(get_project_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Bulk deletes projects from PostgreSQL `telecom_project` table in `Nexus_Project DB`.
    """
    service = CommercialProjectService(db)
    count = service.delete_projects_bulk(payload.project_ids)
    return CommercialProjectDeleteResponse(
        success=True,
        deleted_count=count,
        message=f"Successfully deleted {count} project(s)."
    )


@router.post("/projects/save-pm-details", response_model=SavePmProjectDetailsResponse, summary="Save Project Manager details and move to YTS / WIP / Project Update")
def save_pm_project_details(
    payload: SavePmProjectDetailsRequest,
    db: Session = Depends(get_project_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Saves PM toggles, tower specs, planning BOQ and moves project to YTS/WIP/Project Update.
    """
    service = CommercialProjectService(db)
    return service.save_pm_project_details(payload)


@router.post("/projects/edit-project-update", summary="Save Edit Project Update fields to telecom_project in Project DB")
def edit_project_update(
    payload: dict,
    db: Session = Depends(get_project_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Updates project status, support required, pending with, and remarks in `telecom_project` table.
    """
    service = CommercialProjectService(db)
    return service.update_project_status_fields(payload)


@router.post("/projects/save-new-project-details", summary="Update Commercial New Project row details in telecom_project")
def save_new_project_details(
    payload: dict,
    db: Session = Depends(get_project_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Updates Customer, Project ID (project_code), PO Type, PO Date, Project Type,
    Sub-Project Type, and RA Bill on a `telecom_project` row without changing project_status.
    """
    import re
    from datetime import datetime, date
    from sqlalchemy import text
    from app.models.commercial_project import TelecomProject

    raw_id = payload.get("id") or payload.get("project_id")
    po_no = str(payload.get("poNo") or payload.get("po_no") or "").strip()
    site_id = str(payload.get("siteId") or payload.get("site_id") or "").strip()

    proj = None
    if raw_id is not None:
        m = re.search(r"(\d+)", str(raw_id))
        if m:
            proj = db.query(TelecomProject).filter(TelecomProject.project_id == int(m.group(1))).first()
    if not proj and po_no and site_id:
        proj = db.query(TelecomProject).filter(
            TelecomProject.po_no == po_no,
            TelecomProject.site_id == site_id,
        ).first()
    if not proj and po_no:
        proj = db.query(TelecomProject).filter(TelecomProject.po_no == po_no).first()
    if not proj:
        raise HTTPException(status_code=404, detail="Project row not found")

    if "customerName" in payload or "customer_name" in payload:
        cval = str(payload.get("customerName") if "customerName" in payload else payload.get("customer_name") or "").strip()
        if cval:
            proj.customer_name = cval

    if "projectId" in payload or "project_code" in payload:
        pval = str(payload.get("projectId") if "projectId" in payload else payload.get("project_code") or "").strip()
        proj.project_code = pval or None

    if "poType" in payload or "po_type" in payload:
        ptval = str(payload.get("poType") if "poType" in payload else payload.get("po_type") or "").strip()
        if ptval:
            proj.po_type = ptval

    raw_date = payload.get("poDate") if "poDate" in payload else (payload.get("date") if "date" in payload else payload.get("po_date"))
    if raw_date is not None and str(raw_date).strip():
        s_dt = re.sub(r"\s+", "", str(raw_date).strip())
        parsed_dt = None
        for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y"):
            try:
                parsed_dt = datetime.strptime(s_dt, fmt).date()
                break
            except ValueError:
                continue
        if parsed_dt:
            proj.po_date = parsed_dt

    if "projectType" in payload or "project_type" in payload:
        prtype = str(payload.get("projectType") if "projectType" in payload else payload.get("project_type") or "").strip()
        proj.project_type = prtype or None

    if "subProjectType" in payload or "sub_project_type" in payload:
        subpr = str(payload.get("subProjectType") if "subProjectType" in payload else payload.get("sub_project_type") or "").strip()
        proj.sub_project_type = subpr or None

    if "siteName" in payload or "site_name" in payload:
        snval = str(payload.get("siteName") if "siteName" in payload else payload.get("site_name") or "").strip()
        if snval:
            proj.site_name = snval

    if "raBill" in payload or "ra_bill" in payload:
        raw_ra = payload.get("raBill") if "raBill" in payload else payload.get("ra_bill")
        proj.ra_bill = bool(raw_ra)

    # When submitted from Commercial New Project -> PO No tab, move row to Project Login -> New Project (`PM New`)
    if payload.get("submitToPm") is True or payload.get("submit_to_pm") is True:
        proj.project_status = "PM New"

    # Auto-sync upgradation_type from Master `indus_customer_project_type` when sub_project_type is set
    if proj.sub_project_type:
        try:
            norm_spt = re.sub(r"[^a-z0-9]", "", str(proj.sub_project_type).lower())
            norm_pt = re.sub(r"[^a-z0-9]", "", str(proj.project_type or "").lower())
            norm_cust = re.sub(r"[^a-z0-9]", "", str(proj.customer_name or "").lower())
            upg_rows = db.execute(text("""
                SELECT COALESCE(NULLIF(TRIM(c.customer_name), ''), TRIM(pt.customer_name)) AS cname,
                       TRIM(COALESCE(pt.project_type, '')) AS ptype,
                       TRIM(COALESCE(pt.sub_project_type, '')) AS sptype,
                       TRIM(COALESCE(pt.upgradation_type, '')) AS utype
                FROM indus_customer_project_type pt
                LEFT JOIN customer c ON c.customer_id = pt.customer_id
                WHERE COALESCE(TRIM(pt.upgradation_type), '') <> ''
            """)).fetchall()
            matched_upg = ""
            for u_c, u_p, u_s, u_v in upg_rows:
                if re.sub(r"[^a-z0-9]", "", str(u_s or "").lower()) == norm_spt:
                    if (not norm_cust or re.sub(r"[^a-z0-9]", "", str(u_c or "").lower()) == norm_cust) and (
                        not norm_pt or re.sub(r"[^a-z0-9]", "", str(u_p or "").lower()) == norm_pt
                    ):
                        matched_upg = u_v
                        break
                    if not matched_upg:
                        matched_upg = u_v
            if matched_upg:
                proj.upgradation_type = matched_upg
        except Exception:
            pass

    db.commit()
    db.refresh(proj)

    formatted_date = proj.po_date.strftime("%d/%m/%Y") if proj.po_date else ""
    ageing_str = f"{max(0, (date.today() - proj.po_date).days)} Days" if proj.po_date else ""
    return {
        "success": True,
        "message": "New Project details updated successfully.",
        "project": {
            "id": f"prj-{proj.project_id}",
            "customerName": proj.customer_name or "",
            "poNo": proj.po_no or "",
            "projectId": proj.project_code or "",
            "poType": proj.po_type or "",
            "date": formatted_date,
            "ageing": ageing_str,
            "projectType": proj.project_type or "",
            "subProjectType": proj.sub_project_type or "",
            "upgradationType": proj.upgradation_type or "",
            "raBill": bool(proj.ra_bill),
            "siteId": proj.site_id or "",
            "siteName": proj.site_name or "",
            "projectStatus": proj.project_status or "New",
        },
    }


@router.post("/projects/bulk-upload", response_model=CommercialBulkUploadResponse, summary="Bulk Upload New Projects via Excel")
async def bulk_upload_commercial_projects(
    file: UploadFile = File(..., description="Excel (.xlsx) file matching the Project template"),
    db: Session = Depends(get_project_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Upload and parse Excel file into PostgreSQL `telecom_project` table in `Nexus_Project DB`.
    """
    content = await file.read()
    service = CommercialProjectService(db)
    return service.process_project_bulk_upload(content, file.filename or "")


@router.post("/po/bulk-upload", response_model=CommercialBulkUploadResponse, summary="Bulk Upload PO Line Items via Excel")
async def bulk_upload_commercial_po(
    file: UploadFile = File(..., description="Excel (.xlsx) file matching the PO template"),
    db: Session = Depends(get_project_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Upload and parse Excel file into PostgreSQL `telecom_indus_po` table in `Nexus_Project DB`.
    Enforces the composite duplicate rule: (PO No, Site ID, Item Code) must be unique.
    """
    content = await file.read()
    service = CommercialProjectService(db)
    return service.process_po_bulk_upload(content, file.filename or "")


@router.post("/bulk-upload", response_model=CommercialBulkUploadResponse, summary="Unified Bulk Upload for Commercial Manager")
async def bulk_upload_commercial_unified(
    file: UploadFile = File(..., description="Excel (.xlsx) file"),
    upload_type: str = Form("projects", description="'projects' or 'po'"),
    db: Session = Depends(get_project_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Unified endpoint accepting upload_type ('projects' or 'po') and dispatching to the respective processor.
    """
    content = await file.read()
    service = CommercialProjectService(db)
    norm_type = upload_type.strip().lower()

    if norm_type in ["po", "purchase_order", "po_lines"]:
        return service.process_po_bulk_upload(content, file.filename or "")
    elif norm_type in ["po_amend", "po_amendment", "amend", "amendment"]:
        return service.process_po_amend_bulk_upload(content, file.filename or "")
    else:
        return service.process_project_bulk_upload(content, file.filename or "")


@router.get("/po-amend/projects", response_model=CommercialProjectListResponse, summary="List PO Amend Projects from telecom_project")
def list_po_amend_projects(
    db: Session = Depends(get_project_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Retrieves real Project records from PostgreSQL table `telecom_project` in `Nexus_Project DB` for PO Amend workflow.
    """
    service = CommercialProjectService(db)
    return service.get_po_amend_projects_list()


@router.post("/po-amend/bulk-upload", response_model=CommercialBulkUploadResponse, summary="Bulk Upload PO Amendment via CSV/Excel")
async def bulk_upload_commercial_po_amend(
    file: UploadFile = File(..., description="CSV or Excel (.xlsx) file matching the PO Amendment template"),
    db: Session = Depends(get_project_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Upload and parse CSV or Excel file to update PO Revision Number, Amendment Completion Date,
    and Amendment Completion Status into PostgreSQL `telecom_project` table in `Nexus_Project DB`.
    """
    content = await file.read()
    service = CommercialProjectService(db)
    return service.process_po_amend_bulk_upload(content, file.filename or "")


@router.get("/wcc/projects", response_model=CommercialProjectListResponse, summary="List WCC Projects from telecom_project")
def list_wcc_projects(
    db: Session = Depends(get_project_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Retrieves real Project records from PostgreSQL table `telecom_project` in `Nexus_Project DB` for WCC workflow.
    """
    service = CommercialProjectService(db)
    return service.get_wcc_projects_list()


@router.get("/po-to-be-open/projects", response_model=CommercialPoToBeOpenListResponse, summary="List PO To Be Open Projects from telecom_project")
def list_po_to_be_open_projects(
    db: Session = Depends(get_project_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Retrieves real Project records from PostgreSQL `telecom_project` and `project_expenses` in `Nexus_Project DB`
    for PO To Be Open workflow satisfying ALL 3 conditions:
    1. PO status is 'Closed' or 'Finally Closed'.
    2. WCC not raised against that PO.
    3. Expense records available and linked with spent amount > 0.
    """
    service = CommercialProjectService(db)
    return service.get_po_to_be_open_projects_list()



@router.post("/wcc/submit-details", summary="Submit WCC Details and transition task to Approval Pending")
def submit_wcc_details_commercial(
    payload: WccSubmitDetailsRequest,
    project_db: Session = Depends(get_project_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    from app.services.jms_service import JmsService
    service = JmsService(project_db)
    return service.submit_wcc_details(
        payload.poNo,
        payload.siteId,
        payload.wccNo,
        payload.wccDate,
        payload.wccAmount,
        payload.submissionDate or payload.wccSubmissionDate,
        payload.approvedDate or payload.wccApprovedDate
    )


@router.get("/invoice/pdf/download", summary="Download Commercial Invoice PDF")
def download_commercial_invoice_pdf(
    invoice_no: Optional[str] = Query(None, description="Invoice Number"),
    po_no: Optional[str] = Query(None, description="PO Number"),
    site_id: Optional[str] = Query(None, description="Site ID"),
    irn_no: Optional[str] = Query(None, description="IRN Number"),
    ers_no: Optional[str] = Query(None, description="ERS Number"),
    invoice_date: Optional[str] = Query(None, description="Invoice Date (DD/MM/YYYY)"),
    gst_type: Optional[str] = Query(None, description="GST Type (SGST or IGST)"),
    tax_invoice_only: bool = Query(False, description="If true, return only the Tax Invoice section"),
    project_db: Session = Depends(get_project_db),
    accounts_db: Session = Depends(get_accounts_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Generates and downloads the official Tax Invoice PDF matching Invoice CGST_SGST.pdf layout.
    Stores the generated PDF in PostgreSQL table `sales` column `invoice_document` in `Nexus_Accounts DB`,
    and returns the binary PDF attachment.
    """
    from app.services.invoice_pdf_service import CommercialInvoicePdfService
    from app.models.commercial_sales import Sales

    pdf_service = CommercialInvoicePdfService(project_db)
    pdf_bytes = None
    try:
        pdf_bytes = pdf_service.generate_invoice_pdf(
            invoice_no=invoice_no,
            po_no=po_no,
            site_id=site_id,
            irn_no=irn_no,
            ers_no=ers_no,
            invoice_date_str=invoice_date,
            gst_type=gst_type,
            tax_invoice_only=tax_invoice_only,
        )
    except Exception as e:
        # If generation raised an exception, check if PDF is already stored in sales table
        if invoice_no:
            sales_row = accounts_db.query(Sales).filter(
                or_(Sales.voucher_number == invoice_no, Sales.document_no == invoice_no)
            ).first()
            if sales_row and sales_row.invoice_document:
                pdf_bytes = bytes(sales_row.invoice_document)

        if not pdf_bytes:
            if isinstance(e, ValueError):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=str(e)
                )
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Invoice PDF generation failed: {str(e)}"
            )

    file_label = (invoice_no or po_no or "Document").replace("/", "_").replace("\\", "_")
    file_prefix = "Tax_Invoice" if tax_invoice_only else "Invoice_Merged"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{file_prefix}_{file_label}.pdf"',
            "Access-Control-Expose-Headers": "Content-Disposition"
        }
    )


@router.get("/invoice/projects", response_model=CommercialInvoiceListResponse, summary="List Commercial Invoices from DB")
def list_commercial_invoices(
    project_db: Session = Depends(get_project_db),
    accounts_db: Session = Depends(get_accounts_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Retrieves real Invoice records from PostgreSQL table `telecom_project` in `Nexus_Project DB`
    and links with `sales` table in `Nexus_Accounts DB`.
    """
    service = CommercialInvoiceService(project_db, accounts_db)
    return service.get_invoice_projects_list()


@router.post("/invoice/submit-details", summary="Submit Commercial Invoice Details (ERS, IRN, Due Date)")
def submit_commercial_invoice_details(
    payload: CommercialInvoiceSubmitDetailsRequest,
    project_db: Session = Depends(get_project_db),
    accounts_db: Session = Depends(get_accounts_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Submits invoice details (ERS No, IRN No, Due Date), updates task status to 'Approval Pending'
    in `telecom_project` and persists record in `sales` in `Nexus_Accounts DB`.
    """
    service = CommercialInvoiceService(project_db, accounts_db)
    try:
        return service.submit_invoice_details(payload)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )


@router.post("/invoice/update-task", summary="Update Commercial Invoice Task Status (e.g. In-Process, Rejected)")
def update_commercial_invoice_task(
    payload: Dict[str, Any],
    project_db: Session = Depends(get_project_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    from app.models.commercial_project import TelecomProject

    po_no = str(payload.get("poNo") or payload.get("po_no") or "").strip()
    site_id = str(payload.get("siteId") or payload.get("site_id") or "").strip()
    new_task = str(payload.get("task") or "").strip()
    if not po_no or not new_task:
        raise HTTPException(status_code=400, detail="poNo and task are required")

    q = project_db.query(TelecomProject).filter(TelecomProject.po_no == po_no)
    if site_id:
        proj = q.filter(TelecomProject.site_id == site_id).first() or q.first()
    else:
        proj = q.first()
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")

    proj.current_task = new_task
    project_db.commit()
    return {"success": True, "poNo": po_no, "task": new_task}


@router.post("/invoice/submit-hash", summary="Submit Invoice# Tab Details to receipt_indus table")
def submit_commercial_invoice_hash(
    payload: CommercialInvoiceSubmitHashRequest,
    project_db: Session = Depends(get_project_db),
    accounts_db: Session = Depends(get_accounts_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Persists invoice amount, TDS, and receivable from the 'Invoice#' tab into table `receipt_indus`
    in `Nexus_Accounts DB` and marks status as moved to Receivable.
    """
    service = CommercialInvoiceService(project_db, accounts_db)
    return service.submit_invoice_hash_receipt(payload)


@router.get("/receivable/projects", response_model=CommercialReceivableListResponse, summary="List Commercial Receivables from DB")
def list_commercial_receivables(
    project_db: Session = Depends(get_project_db),
    accounts_db: Session = Depends(get_accounts_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Retrieves real Receivable records from PostgreSQL table `receipt_indus` in `Nexus_Accounts DB`
    linked with `sales` and `telecom_project`.
    """
    service = CommercialInvoiceService(project_db, accounts_db)
    return service.get_receivable_projects_list()


@router.post("/receivable/update-invoice-amount", summary="Update Receivable Invoice Amount in sales table")
def update_receivable_invoice_amount(
    payload: CommercialReceivableUpdateInvoiceAmountRequest,
    project_db: Session = Depends(get_project_db),
    accounts_db: Session = Depends(get_accounts_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Updates invoice amount details in PostgreSQL table `sales` in `Nexus_Accounts DB`.
    """
    service = CommercialInvoiceService(project_db, accounts_db)
    return service.update_receivable_invoice_amount(
        invoice_no=payload.invoiceNo,
        basic_amount=payload.basicAmount,
        cgst=payload.cgst,
        sgst=payload.sgst,
        igst=payload.igst,
        total_amount=payload.totalAmount
    )


@router.post("/receivable/update-deduction", summary="Update Receivable Deduction in receipt_indus and sales tables")
def update_receivable_deduction(
    payload: CommercialReceivableUpdateDeductionRequest,
    project_db: Session = Depends(get_project_db),
    accounts_db: Session = Depends(get_accounts_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Updates deduction subtab details in PostgreSQL table `receipt_indus` and `tds_deduction` in `sales`.
    """
    service = CommercialInvoiceService(project_db, accounts_db)
    return service.update_receivable_deduction(
        invoice_no=payload.invoiceNo,
        tds=payload.tds,
        dn_amount=payload.dnAmount,
        discount=payload.discount,
        treds_fee=payload.tredsFee
    )


@router.post("/receivable/update-received-amount", summary="Update Receivable Received Amount in receipt_indus table")
def update_receivable_received_amount(
    payload: CommercialReceivableUpdateReceivedAmountRequest,
    project_db: Session = Depends(get_project_db),
    accounts_db: Session = Depends(get_accounts_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Updates received amount and date in PostgreSQL table `receipt_indus` in `Nexus_Accounts DB`.
    """
    service = CommercialInvoiceService(project_db, accounts_db)
    return service.update_receivable_received_amount(
        invoice_no=payload.invoiceNo,
        received_amount=payload.receivedAmount,
        received_date=payload.receivedDate
    )

@router.post("/receivable/indus-payment-receipt", summary="Submit Indus Payment Receipt to receipt_indus table")
def submit_indus_payment_receipt(
    payload: CommercialIndusPaymentReceiptRequest,
    project_db: Session = Depends(get_project_db),
    accounts_db: Session = Depends(get_accounts_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Stores Indus Payment Receipt into PostgreSQL table `receipt_indus`.
    Stores treds and dn booleans, and calculates/stores indus_processed_amount.
    """
    service = CommercialInvoiceService(project_db, accounts_db)
    return service.submit_indus_payment_receipt(payload)


@router.post("/receivable/m1-payment-receipt", summary="Submit M1 Payment Receipt to receipt_indus and sales tables")
def submit_m1_payment_receipt(
    payload: CommercialM1PaymentReceiptRequest,
    project_db: Session = Depends(get_project_db),
    accounts_db: Session = Depends(get_accounts_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Stores M1 Payment Receipt into PostgreSQL table `receipt_indus` and `sales`.
    Stores treds_processed_amount in both tables.
    """
    service = CommercialInvoiceService(project_db, accounts_db)
    return service.submit_m1_payment_receipt(payload)


@router.post("/receivable/bulk-upload", summary="Bulk Upload for Receivable")
async def bulk_upload_commercial_receivable(
    file: UploadFile = File(..., description="Excel (.xlsx) or CSV file"),
    project_db: Session = Depends(get_project_db),
    accounts_db: Session = Depends(get_accounts_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Parses and processes bulk upload file for Receivable.
    """
    content = await file.read()
    service = CommercialInvoiceService(project_db, accounts_db)
    return service.process_receivable_bulk_upload(content, file.filename or "")


@router.get("/projects/expenses", summary="List Project Expenses by PO Number")
def get_project_expenses(
    po_no: Optional[str] = Query(None, description="PO Number to filter expenses"),
    site_id: Optional[str] = Query(None, description="Site ID to filter expenses"),
    db: Session = Depends(get_project_db),
    master_db: Session = Depends(get_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Returns expenses from project_expenses table linked to the specified PO Number.
    """
    service = CommercialProjectService(db)
    items = service.get_project_expenses(po_no=po_no, site_id=site_id, master_db=master_db)
    return {"success": True, "count": len(items), "data": items}


@router.get("/projects/po-line-items", summary="Get Capex / Opex Line Items for a PO")
def get_po_line_items(
    po_no: str = Query(..., description="PO Number"),
    q: Optional[str] = Query(None, description="Search query for autocomplete"),
    db: Session = Depends(get_project_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Returns Capex / Opex line items from telecom_indus_po for autocomplete search.
    """
    service = CommercialProjectService(db)
    items = service.get_po_line_items(po_no=po_no, query=q)
    return {"success": True, "count": len(items), "data": items}


@router.get("/projects/other-po-gbpa-items", summary="Get GBPA items present in different POs filtered by toggle and Capex/Opex")
def get_other_po_gbpa_items(
    po_no: Optional[str] = Query(None, description="Current active PO Number to exclude"),
    po_type: Optional[str] = Query(None, description="PO Type filter: Capex or Opex"),
    toggle: str = Query("expenses", description="GBPA toggle filter: expenses, materials, or infra"),
    customer_name: Optional[str] = Query(None, description="Customer name filter"),
    project_db: Session = Depends(get_project_db),
    master_db: Session = Depends(get_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Returns distinct Active GBPA items whose item_code appears in a different PO number
    in telecom_indus_po, filtered by the requested GBPA toggle (expenses/materials/infra)
    and PO type (Capex/Opex).
    """
    from sqlalchemy import func
    from app.models.commercial_project import TelecomIndusPo, TelecomProject
    from app.models.indus_gbpa import IndusCustomerGbpa

    clean_po = str(po_no or "").strip()
    po_type_norm = ""
    if po_type and str(po_type).strip():
        pt = str(po_type).strip().lower()
        po_type_norm = "opex" if "opex" in pt else ("capex" if "capex" in pt else "")
    elif clean_po:
        proj = project_db.query(TelecomProject).filter(TelecomProject.po_no == clean_po).first()
        if proj and proj.po_type:
            pt = str(proj.po_type).strip().lower()
            po_type_norm = "opex" if "opex" in pt else ("capex" if "capex" in pt else "")

    other_q = project_db.query(TelecomIndusPo.item_code).filter(
        TelecomIndusPo.item_code.isnot(None),
        func.trim(TelecomIndusPo.item_code) != ""
    )
    if clean_po:
        other_q = other_q.filter(TelecomIndusPo.po_no != clean_po)
    other_codes = {str(r[0]).strip().lower() for r in other_q.distinct().all() if r[0] and str(r[0]).strip()}

    current_codes = set()
    if clean_po:
        cur_rows = project_db.query(TelecomIndusPo.item_code).filter(
            TelecomIndusPo.po_no == clean_po,
            TelecomIndusPo.item_code.isnot(None)
        ).distinct().all()
        current_codes = {str(r[0]).strip().lower() for r in cur_rows if r[0] and str(r[0]).strip()}

    eligible_codes = other_codes - current_codes
    if not eligible_codes:
        return {"success": True, "count": 0, "po_type": po_type_norm, "data": []}

    toggle_clean = str(toggle or "expenses").strip().lower()

    def _run_gbpa_query(use_customer: bool):
        q = master_db.query(IndusCustomerGbpa).filter(
            IndusCustomerGbpa.item_code.isnot(None),
            func.lower(func.trim(IndusCustomerGbpa.item_code)).in_(list(eligible_codes)),
            ~func.lower(func.coalesce(IndusCustomerGbpa.status, "Active")).like("%in%")
        )
        if use_customer and customer_name and str(customer_name).strip():
            q = q.filter(func.lower(func.trim(IndusCustomerGbpa.customer_name)) == str(customer_name).strip().lower())
        if po_type_norm:
            q = q.filter(func.lower(func.trim(IndusCustomerGbpa.item_type)) == po_type_norm)
        if toggle_clean == "materials":
            q = q.filter(IndusCustomerGbpa.materials_enabled.is_(True))
        elif toggle_clean == "infra":
            q = q.filter(IndusCustomerGbpa.infra_enabled.is_(True))
        else:
            q = q.filter(IndusCustomerGbpa.expenses_enabled.is_(True))
        return q.order_by(IndusCustomerGbpa.item_name.asc()).all()

    gbpa_rows = _run_gbpa_query(use_customer=True)
    if not gbpa_rows and customer_name and str(customer_name).strip():
        gbpa_rows = _run_gbpa_query(use_customer=False)

    seen_names = set()
    data = []
    for g in gbpa_rows:
        name = str(g.item_name or "").strip()
        if not name or name.lower() in seen_names:
            continue
        seen_names.add(name.lower())
        data.append({
            "item_id": g.item_id,
            "item_code": g.item_code or "",
            "item_name": name,
            "item_type": g.item_type or "",
            "infra_type": g.infra_type or "",
            "uom": g.uom or "",
            "rate": float(g.rate) if g.rate is not None else 0.0
        })

    return {"success": True, "count": len(data), "po_type": po_type_norm, "data": data}


@router.get("/projects/current-po-gbpa-items", summary="Get GBPA items present in the active PO matched by item_code, toggle, and Active status")
def get_current_po_gbpa_items(
    po_no: str = Query(..., description="Active PO Number"),
    toggle: str = Query("expenses", description="GBPA toggle filter: expenses, materials, or infra"),
    customer_name: Optional[str] = Query(None, description="Customer name filter"),
    project_db: Session = Depends(get_project_db),
    master_db: Session = Depends(get_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Returns distinct Active GBPA items whose item_code appears in the active PO (telecom_indus_po),
    filtered by the requested GBPA toggle (expenses_enabled / materials_enabled / infra_enabled)
    and status = Active.
    """
    from sqlalchemy import func
    from app.models.commercial_project import TelecomIndusPo
    from app.models.indus_gbpa import IndusCustomerGbpa

    clean_po = str(po_no or "").strip()
    if not clean_po:
        return {"success": True, "count": 0, "data": []}

    po_rows = (
        project_db.query(TelecomIndusPo.item_code)
        .filter(
            TelecomIndusPo.po_no == clean_po,
            TelecomIndusPo.item_code.isnot(None),
            func.trim(TelecomIndusPo.item_code) != ""
        )
        .order_by(TelecomIndusPo.project_po_line_item_id.asc())
        .all()
    )
    ordered_codes = []
    seen_codes = set()
    for (c,) in po_rows:
        low = str(c).strip().lower()
        if low and low not in seen_codes:
            seen_codes.add(low)
            ordered_codes.append(low)

    if not ordered_codes:
        return {"success": True, "count": 0, "data": []}

    toggle_clean = str(toggle or "expenses").strip().lower()

    # Single Master DB query (avoiding 2 round-trips) — prefer customer-matching rows in Python
    q = master_db.query(
        IndusCustomerGbpa.item_id,
        IndusCustomerGbpa.customer_name,
        IndusCustomerGbpa.item_code,
        IndusCustomerGbpa.item_name,
        IndusCustomerGbpa.item_type,
        IndusCustomerGbpa.infra_type,
        IndusCustomerGbpa.uom,
        IndusCustomerGbpa.rate,
    ).filter(
        IndusCustomerGbpa.item_code.isnot(None),
        func.lower(func.trim(IndusCustomerGbpa.item_code)).in_(ordered_codes),
        ~func.lower(func.coalesce(IndusCustomerGbpa.status, "Active")).like("%in%")
    )
    if toggle_clean == "materials":
        q = q.filter(IndusCustomerGbpa.materials_enabled.is_(True))
    elif toggle_clean == "infra":
        q = q.filter(IndusCustomerGbpa.infra_enabled.is_(True))
    else:
        q = q.filter(IndusCustomerGbpa.expenses_enabled.is_(True))
    all_gbpa_rows = q.all()

    cust_low = str(customer_name or "").strip().lower()
    gbpa_rows = [
        g for g in all_gbpa_rows
        if cust_low and str(g.customer_name or "").strip().lower() == cust_low
    ] if cust_low else all_gbpa_rows
    if not gbpa_rows:
        gbpa_rows = all_gbpa_rows

    # Resolve best non-empty infra_type per item_code and item_name across all matching GBPA rows
    infra_type_by_code = {}
    infra_type_by_name = {}
    for g in all_gbpa_rows:
        c_low = str(g.item_code or "").strip().lower()
        n_low = str(g.item_name or "").strip().lower()
        it_val = str(g.infra_type or "").strip()
        if it_val:
            if c_low and c_low not in infra_type_by_code:
                infra_type_by_code[c_low] = it_val
            if n_low and n_low not in infra_type_by_name:
                infra_type_by_name[n_low] = it_val

    gbpa_by_code = {}
    for g in gbpa_rows:
        c_low = str(g.item_code or "").strip().lower()
        if not c_low:
            continue
        if c_low not in gbpa_by_code or (not gbpa_by_code[c_low].infra_type and g.infra_type):
            gbpa_by_code[c_low] = g

    # When toggle == "infra", also resolve infra_category & infra_description from
    # GBPA -> Item Name -> Infra (`indus_customer_gbpa_infra`) first, then Customer -> Infra (`indus_customer_infra`) by item_code.
    gbpa_infra_cat_by_name = {}
    gbpa_infra_desc_by_name = {}
    cust_infra_cat_by_code = {}
    cust_infra_desc_by_code = {}
    if toggle and toggle.strip().lower() == "infra":
        try:
            from app.models.indus_gbpa_infra import IndusCustomerGbpaInfra
            from app.models.indus_infra import IndusCustomerInfra
            for gi_name, gi_cat, gi_desc, gi_st in master_db.query(
                IndusCustomerGbpaInfra.item_name,
                IndusCustomerGbpaInfra.infra_category,
                IndusCustomerGbpaInfra.infra_description,
                IndusCustomerGbpaInfra.status,
            ).all():
                if gi_st and str(gi_st).strip().lower() == "inactive":
                    continue
                nk = str(gi_name or "").strip().lower()
                if nk:
                    if gi_cat and str(gi_cat).strip():
                        gbpa_infra_cat_by_name.setdefault(nk, str(gi_cat).strip())
                    if gi_desc and str(gi_desc).strip():
                        gbpa_infra_desc_by_name.setdefault(nk, str(gi_desc).strip())
            for ci_code, ci_cat, ci_desc, ci_st in master_db.query(
                IndusCustomerInfra.item_code,
                IndusCustomerInfra.infra_category,
                IndusCustomerInfra.infra_description,
                IndusCustomerInfra.status,
            ).all():
                if ci_st and str(ci_st).strip().lower() == "inactive":
                    continue
                ck = str(ci_code or "").strip().lower()
                if ck:
                    if ci_cat and str(ci_cat).strip():
                        cust_infra_cat_by_code.setdefault(ck, str(ci_cat).strip())
                    if ci_desc and str(ci_desc).strip():
                        cust_infra_desc_by_code.setdefault(ck, str(ci_desc).strip())
        except Exception:
            pass

    seen_names = set()
    data = []
    for c_low in ordered_codes:
        g = gbpa_by_code.get(c_low)
        if not g:
            continue
        name = str(g.item_name or "").strip()
        if not name or name.lower() in seen_names:
            continue
        seen_names.add(name.lower())
        resolved_infra_type = (
            str(g.infra_type or "").strip()
            or infra_type_by_code.get(c_low)
            or infra_type_by_name.get(name.lower())
            or ""
        )
        resolved_infra_cat = (
            gbpa_infra_cat_by_name.get(name.lower())
            or cust_infra_cat_by_code.get(c_low)
            or ""
        )
        resolved_infra_desc = (
            gbpa_infra_desc_by_name.get(name.lower())
            or cust_infra_desc_by_code.get(c_low)
            or ""
        )
        data.append({
            "item_id": g.item_id,
            "item_code": g.item_code or "",
            "item_name": name,
            "item_type": g.item_type or "",
            "infra_type": resolved_infra_type,
            "infra_category": resolved_infra_cat,
            "infra_description": resolved_infra_desc,
            "uom": g.uom or "",
            "rate": float(g.rate) if g.rate is not None else 0.0
        })

    return {"success": True, "count": len(data), "data": data}


@router.post("/projects/add-po-item", summary="Add an item to telecom_indus_po with po_qty=0 and into respective project table")
def add_project_po_item(
    payload: dict,
    project_db: Session = Depends(get_project_db),
    master_db: Session = Depends(get_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    When a user adds an item via + in Projects -> Expense / Material / Infra:
    1. Inserts the item into `telecom_indus_po` with `po_qty = 0` (if not already present for this PO + Site).
    2. Inserts a corresponding row into `project_expenses`, `project_materials`, or `indus_project_infra`.
    """
    from decimal import Decimal
    from sqlalchemy import func
    from app.models.commercial_project import (
        TelecomIndusPo,
        ProjectExpense,
        ProjectMaterial,
        IndusProjectInfra,
    )
    from app.models.indus_gbpa import IndusCustomerGbpa

    po_no = str((payload or {}).get("po_no") or "").strip()
    site_id = str((payload or {}).get("site_id") or "").strip()
    customer_name = str((payload or {}).get("customer_name") or "Indus Tower Ltd").strip()
    item_name = str((payload or {}).get("item_name") or "").strip()
    item_code = str((payload or {}).get("item_code") or "").strip()
    module = str((payload or {}).get("module") or "expense").strip().lower()

    if not po_no or not item_name:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="po_no and item_name are required."
        )

    # Resolve site_id from existing PO rows if frontend omitted it so PO No tab always shows the row
    if not site_id:
        existing_site_row = (
            project_db.query(TelecomIndusPo.site_id)
            .filter(TelecomIndusPo.po_no == po_no, TelecomIndusPo.site_id.isnot(None))
            .first()
        )
        if existing_site_row and existing_site_row[0]:
            site_id = str(existing_site_row[0]).strip()

    # Resolve canonical GBPA item metadata (item_code, uom, rate, hsn_sac)
    gbpa_row = None
    if item_code:
        gbpa_row = master_db.query(IndusCustomerGbpa).filter(
            func.lower(func.trim(IndusCustomerGbpa.item_code)) == item_code.lower()
        ).first()
    if not gbpa_row:
        gbpa_row = master_db.query(IndusCustomerGbpa).filter(
            func.lower(func.trim(IndusCustomerGbpa.item_name)) == item_name.lower()
        ).first()

    resolved_code = (gbpa_row.item_code.strip() if gbpa_row and gbpa_row.item_code else item_code) or item_name[:100]
    resolved_desc = (gbpa_row.item_description or gbpa_row.item_name or item_name) if gbpa_row else item_name
    resolved_uom = (gbpa_row.uom or "Nos") if gbpa_row else "Nos"
    resolved_rate = Decimal(str(gbpa_row.rate or 0)) if gbpa_row else Decimal("0")
    resolved_hsn = (gbpa_row.hsn_sac or "HSN") if gbpa_row else "HSN"
    resolved_hsn_code = (gbpa_row.hsn_sac_code or "") if gbpa_row else ""

    # 1. Upsert into telecom_indus_po with po_qty = 0 and Master rate
    po_q = project_db.query(TelecomIndusPo).filter(
        TelecomIndusPo.po_no == po_no,
        func.lower(func.trim(TelecomIndusPo.item_code)) == resolved_code.lower()
    )
    if site_id:
        po_q = po_q.filter(TelecomIndusPo.site_id == site_id)
    existing_po_line = po_q.first()
    po_line_created = False

    if not existing_po_line:
        new_po_line = TelecomIndusPo(
            company_name="Nexus",
            customer_name=customer_name,
            po_no=po_no,
            site_id=site_id or None,
            line_number=None,
            hsn_sac=resolved_hsn,
            hsn_sac_code=resolved_hsn_code or None,
            item_code=resolved_code,
            item_description=resolved_desc,
            uom=resolved_uom,
            po_qty=Decimal("0"),
            po_rate=resolved_rate,
            po_amount=None,
            gst_amount=None,
            po_total_amount=None,
            jms_qty=Decimal("0"),
            jms_amount=None,
            po_amendment_type="Project Added",
            jms_status="Pending",
        )
        project_db.add(new_po_line)
        project_db.flush()
        existing_po_line = new_po_line
        po_line_created = True
    elif existing_po_line.po_rate is None and resolved_rate:
        existing_po_line.po_rate = resolved_rate
        project_db.flush()

    # 2. Insert into respective module table in Project DB
    module_record_id = None
    if module == "expense":
        exp_q = project_db.query(ProjectExpense).filter(
            ProjectExpense.po_no == po_no,
            func.lower(func.trim(ProjectExpense.expense_name)) == item_name.lower()
        )
        if site_id:
            exp_q = exp_q.filter(ProjectExpense.site_id == site_id)
        existing_exp = exp_q.first()
        if not existing_exp:
            existing_exp = ProjectExpense(
                company_name="Nexus",
                customer_name=customer_name,
                po_no=po_no,
                site_id=site_id or None,
                expense_head="PO Expense",
                expense_name=item_name,
                expense_description=item_name,
                expense_type="PO Expense",
                uom=resolved_uom,
                qty=Decimal("0"),
                rate=resolved_rate,
                amount=Decimal("0"),
                approved_amount=Decimal("0"),
                transferred_amount=Decimal("0"),
                payable_amount=Decimal("0"),
                status="Pending",
            )
            project_db.add(existing_exp)
            project_db.flush()
        module_record_id = existing_exp.expense_management_id
    elif module == "material":
        mat_q = project_db.query(ProjectMaterial).filter(
            ProjectMaterial.po_no == po_no,
            func.lower(func.trim(ProjectMaterial.materials_name)) == item_name.lower()
        )
        if site_id:
            mat_q = mat_q.filter(ProjectMaterial.site_id == site_id)
        existing_mat = mat_q.first()
        if not existing_mat:
            existing_mat = ProjectMaterial(
                company_name="Nexus",
                customer_name=customer_name,
                po_no=po_no,
                site_id=site_id or None,
                materials_name=item_name,
                materials_description=resolved_desc,
                uom=resolved_uom,
                request_qty=Decimal("0"),
                dispatched_qty=Decimal("0"),
                mrn_qty=Decimal("0"),
                jms_qty=Decimal("0"),
                rate=resolved_rate,
                amount=Decimal("0"),
            )
            project_db.add(existing_mat)
            project_db.flush()
        module_record_id = existing_mat.material_management_id
    elif module == "infra":
        # Resolve actual user-uploaded/typed infra_category from Master GBPA Infra (strip any ' - <suffix>' from GBPA item_name)
        resolved_infra_cat = item_name
        try:
            from app.models.indus_gbpa_infra import IndusCustomerGbpaInfra
            gi_row = master_db.query(IndusCustomerGbpaInfra.infra_category).filter(
                func.lower(func.trim(IndusCustomerGbpaInfra.item_name)) == item_name.lower()
            ).first()
            if gi_row and gi_row[0] and str(gi_row[0]).strip():
                resolved_infra_cat = str(gi_row[0]).strip()
            elif " - " in resolved_infra_cat:
                resolved_infra_cat = resolved_infra_cat.split(" - ", 1)[0].strip()
        except Exception:
            if " - " in resolved_infra_cat:
                resolved_infra_cat = resolved_infra_cat.split(" - ", 1)[0].strip()

        inf_q = project_db.query(IndusProjectInfra).filter(
            IndusProjectInfra.po_no == po_no,
            func.lower(func.trim(IndusProjectInfra.infra_category)) == resolved_infra_cat.lower()
        )
        if site_id:
            inf_q = inf_q.filter(IndusProjectInfra.site_id == site_id)
        existing_inf = inf_q.first()
        if not existing_inf:
            existing_inf = IndusProjectInfra(
                company_name="Nexus",
                customer_name=customer_name,
                po_no=po_no,
                site_id=site_id or None,
                infra_category=resolved_infra_cat,
                uom=resolved_uom,
                qty=Decimal("0"),
                status="Pending",
            )
            project_db.add(existing_inf)
            project_db.flush()
        module_record_id = existing_inf.infrastructure_management_id

    project_db.commit()
    return {
        "success": True,
        "po_line_item_id": existing_po_line.project_po_line_item_id,
        "po_line_created": po_line_created,
        "po_qty": float(existing_po_line.po_qty or 0),
        "item_code": resolved_code,
        "item_name": item_name,
        "module": module,
        "module_record_id": module_record_id,
    }


@router.get("/projects/infra-items", summary="List saved indus_project_infra rows for a PO / Site")
def get_project_infra_items(
    po_no: Optional[str] = Query(None, description="PO Number"),
    site_id: Optional[str] = Query(None, description="Site ID"),
    project_db: Session = Depends(get_project_db),
    master_db: Session = Depends(get_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    from app.models.commercial_project import IndusProjectInfra, TelecomIndusPo
    from app.models.indus_gbpa_infra import IndusCustomerGbpaInfra
    from app.models.indus_gbpa import IndusCustomerGbpa
    from app.models.indus_infra import IndusCustomerInfra

    # Lookup real infra_description from Master DB indus_customer_gbpa_infra,
    # infra_type (Doc Type: STN/SRN) and item_code from indus_customer_gbpa,
    # and authoritative infra_category from indus_customer_infra mapped by item_code.
    gbpa_desc_by_name: Dict[str, str] = {}
    gbpa_desc_by_cat: Dict[str, str] = {}
    gbpa_cat_by_name: Dict[str, str] = {}
    gbpa_cat_by_desc: Dict[str, str] = {}
    gbpa_valid_descs_by_key: Dict[str, set] = {}
    gbpa_doc_type_by_name: Dict[str, str] = {}
    gbpa_code_by_name: Dict[str, str] = {}
    infra_cat_by_code: Dict[str, str] = {}
    infra_cat_by_desc: Dict[str, str] = {}
    try:
        for inf_code, inf_cat, inf_desc, inf_status in master_db.query(
            IndusCustomerInfra.item_code,
            IndusCustomerInfra.infra_category,
            IndusCustomerInfra.infra_description,
            IndusCustomerInfra.status,
        ).all():
            if inf_status and str(inf_status).strip().lower() == "inactive":
                continue
            cat_val = str(inf_cat or "").strip()
            if not cat_val:
                continue
            if inf_code and str(inf_code).strip():
                infra_cat_by_code.setdefault(str(inf_code).strip().lower(), cat_val)
            if inf_desc and str(inf_desc).strip():
                infra_cat_by_desc.setdefault(str(inf_desc).strip().lower(), cat_val)

        gbpa_rows = master_db.query(
            IndusCustomerGbpaInfra.item_name,
            IndusCustomerGbpaInfra.infra_category,
            IndusCustomerGbpaInfra.infra_description,
            IndusCustomerGbpaInfra.status,
        ).all()
        for g in gbpa_rows:
            if g.status and str(g.status).strip().lower() == "inactive":
                continue
            desc = str(g.infra_description or "").strip()
            gcat = str(g.infra_category or "").strip()
            if g.item_name:
                nk = str(g.item_name).strip().lower()
                if gcat:
                    gbpa_cat_by_name.setdefault(nk, gcat)
                if desc:
                    gbpa_desc_by_name.setdefault(nk, desc)
                    gbpa_valid_descs_by_key.setdefault(nk, set()).add(desc.lower())
            if gcat:
                ck = gcat.lower()
                if desc:
                    gbpa_desc_by_cat.setdefault(ck, desc)
                    gbpa_valid_descs_by_key.setdefault(ck, set()).add(desc.lower())
                    gbpa_cat_by_desc.setdefault(desc.lower(), gcat)

        for g_item_code, g_item_name, g_infra_type, g_status in master_db.query(
            IndusCustomerGbpa.item_code,
            IndusCustomerGbpa.item_name,
            IndusCustomerGbpa.infra_type,
            IndusCustomerGbpa.status,
        ).all():
            if g_status and str(g_status).strip().lower() == "inactive":
                continue
            nm_low = str(g_item_name or "").strip().lower()
            code_val = str(g_item_code or "").strip()
            dt_val = str(g_infra_type or "").strip()
            if nm_low and code_val:
                gbpa_code_by_name.setdefault(nm_low, code_val)
            if nm_low and dt_val:
                gbpa_doc_type_by_name.setdefault(nm_low, dt_val)
    except Exception:
        pass

    # Also build item_code lookup from telecom_indus_po for this PO/Site
    po_code_by_desc: Dict[str, str] = {}
    if po_no and str(po_no).strip():
        try:
            po_q = project_db.query(TelecomIndusPo.item_code, TelecomIndusPo.item_description).filter(
                TelecomIndusPo.po_no == str(po_no).strip()
            )
            if site_id and str(site_id).strip():
                po_q = po_q.filter(TelecomIndusPo.site_id == str(site_id).strip())
            for p_code, p_desc in po_q.all():
                if p_code and p_desc:
                    po_code_by_desc.setdefault(str(p_desc).strip().lower(), str(p_code).strip())
        except Exception:
            pass

    q = project_db.query(IndusProjectInfra)
    if po_no and str(po_no).strip():
        q = q.filter(IndusProjectInfra.po_no == str(po_no).strip())
    if site_id and str(site_id).strip():
        q = q.filter(IndusProjectInfra.site_id == str(site_id).strip())
    rows = q.order_by(IndusProjectInfra.infrastructure_management_id.asc()).all()
    data = []
    for r in rows:
        cat_str = str(r.infra_category or "").strip()
        cat_low = cat_str.lower()
        saved_desc = str(r.infra_description or "").strip()
        gbpa_desc = gbpa_desc_by_name.get(cat_low) or gbpa_desc_by_cat.get(cat_low) or ""
        valid_descs = gbpa_valid_descs_by_key.get(cat_low) or set()
        # Use GBPA infra_description if saved_desc is empty or is not a valid GBPA infra description (e.g. legacy item_description)
        if gbpa_desc and (not saved_desc or (valid_descs and saved_desc.lower() not in valid_descs) or saved_desc.lower() == cat_low):
            resolved_desc = gbpa_desc
        else:
            resolved_desc = saved_desc or gbpa_desc

        # Map Infra Category from GBPA -> Item Name -> Infra subpage first, then Master Customer -> Infra by item_code
        resolved_code = (
            (cat_str if cat_low in infra_cat_by_code else "")
            or gbpa_code_by_name.get(cat_low, "")
            or po_code_by_desc.get(cat_low, "")
            or po_code_by_desc.get(resolved_desc.lower(), "")
        )
        resolved_category = (
            gbpa_cat_by_name.get(cat_low, "")
            or (gbpa_cat_by_desc.get(resolved_desc.lower(), "") if resolved_desc else "")
            or (infra_cat_by_code.get(resolved_code.lower()) if resolved_code else "")
            or (infra_cat_by_desc.get(resolved_desc.lower(), "") if resolved_desc else "")
            or cat_str
        )

        raw_status = str(r.status or "").strip()
        if raw_status.lower() in ("", "active"):
            dt_up = str(r.document_type or "").strip().upper()
            if r.boq_number and str(r.boq_number).strip():
                raw_status = "Document Request Pending" if dt_up == "SRN" else "Dispatch Request Pending"
            else:
                raw_status = "BOQ Request Pending"
        elif raw_status == "Dispatch Pending":
            raw_status = "Dispatch Planned"
        data.append({
            "id": r.infrastructure_management_id,
            "po_no": r.po_no or "",
            "site_id": r.site_id or "",
            "itemCode": resolved_code,
            "itemName": cat_str,
            "category": resolved_category,
            "docType": str(r.document_type or "").strip() or gbpa_doc_type_by_name.get(cat_low, ""),
            "boqNo": r.boq_number or "",
            "boqDate": r.boq_date.isoformat() if r.boq_date else "",
            "infraDescription": resolved_desc,
            "installationType": r.installation_type or "",
            "qy": str(r.qty) if r.qty is not None and float(r.qty) != 0 else "",
            "status": raw_status,
        })
    return {"success": True, "count": len(data), "data": data}


@router.post("/projects/save-infra-item", summary="Upsert Projects -> Infra details into indus_project_infra")
def save_project_infra_item(
    payload: dict,
    project_db: Session = Depends(get_project_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    from decimal import Decimal
    from datetime import datetime
    from sqlalchemy import func
    from app.models.commercial_project import IndusProjectInfra

    po_no = str((payload or {}).get("po_no") or "").strip()
    site_id = str((payload or {}).get("site_id") or "").strip()
    customer_name = str((payload or {}).get("customer_name") or "Indus Tower Ltd").strip()
    category = str((payload or {}).get("category") or (payload or {}).get("infra_category") or "").strip()
    if not category:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="category is required.")

    doc_type = str((payload or {}).get("docType") or (payload or {}).get("document_type") or "").strip() or None
    boq_no = str((payload or {}).get("boqNo") or (payload or {}).get("boq_number") or "").strip() or None
    boq_date_raw = str((payload or {}).get("boqDate") or (payload or {}).get("boq_date") or "").strip()
    boq_date_val = None
    if boq_date_raw:
        for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y"):
            try:
                boq_date_val = datetime.strptime(boq_date_raw[:10], fmt).date()
                break
            except Exception:
                continue
    infra_desc = str((payload or {}).get("infraDescription") or (payload or {}).get("infra_description") or "").strip() or None
    install_type = str((payload or {}).get("installationType") or (payload or {}).get("installation_type") or "").strip() or None
    qty_raw = str((payload or {}).get("qy") or (payload or {}).get("qty") or "0").strip()
    try:
        qty_val = Decimal(qty_raw) if qty_raw else Decimal("0")
    except Exception:
        qty_val = Decimal("0")
    raw_status = str((payload or {}).get("status") or "").strip()
    dt_up = str(doc_type or "").strip().upper()
    if not raw_status or raw_status.lower() == "active":
        if boq_no:
            status_val = "Document Request Pending" if dt_up == "SRN" else "Dispatch Request Pending"
        else:
            status_val = "BOQ Request Pending"
    else:
        status_val = raw_status

    q = project_db.query(IndusProjectInfra).filter(
        func.lower(func.trim(IndusProjectInfra.infra_category)) == category.lower()
    )
    if po_no:
        q = q.filter(IndusProjectInfra.po_no == po_no)
    if site_id:
        q = q.filter(IndusProjectInfra.site_id == site_id)
    rec = q.first()

    if rec:
        rec.document_type = doc_type
        rec.boq_number = boq_no
        rec.boq_date = boq_date_val
        rec.infra_description = infra_desc
        rec.installation_type = install_type
        rec.qty = qty_val
        rec.status = status_val
    else:
        rec = IndusProjectInfra(
            company_name="Nexus",
            customer_name=customer_name,
            po_no=po_no or None,
            site_id=site_id or None,
            document_type=doc_type,
            boq_number=boq_no,
            boq_date=boq_date_val,
            infra_category=category,
            infra_description=infra_desc,
            installation_type=install_type,
            qty=qty_val,
            status=status_val,
        )
        project_db.add(rec)
    project_db.commit()
    project_db.refresh(rec)
    return {"success": True, "id": rec.infrastructure_management_id}


@router.post("/projects/export-pm-excel", summary="Export YTS/WIP/HOLD/NR worklist rows to Excel (.xlsx)")
def export_pm_worklist_excel(
    payload: dict,
    project_db: Session = Depends(get_project_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Generates an Excel (.xlsx) export for YTS/WIP/HOLD/NR pages with the exact 14 requested columns:
    Site Name, PO No, Project ID, Site ID, Project Type, STN, SRN, CAM, Materials,
    Project Status, Support Required, Pending With, Remarks, Ageing.
    """
    import io
    import re
    from datetime import date
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

    status_name = str((payload or {}).get("status_name") or "PM_Worklist").strip()
    safe_status = re.sub(r"[^A-Za-z0-9_-]+", "_", status_name).strip("_") or "PM_Worklist"
    exclude_cam = bool((payload or {}).get("exclude_cam")) or (safe_status.upper() == "ACTIVE_PROJECTS")
    headers = [
        "Site Name",
        "PO No",
        "Project ID",
        "Site ID",
        "Project Type",
        "STN",
        "SRN",
    ]
    if not exclude_cam:
        headers.append("CAM")
    headers.extend([
        "Materials",
        "Project Status",
        "Support Required",
        "Pending With",
        "Remarks",
        "Ageing",
    ])
    rows = (payload or {}).get("rows")
    if not isinstance(rows, list):
        rows = []

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = safe_status[:31]

    header_fill = PatternFill(start_color="8C9399", end_color="8C9399", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    cell_font = Font(name="Calibri", size=10, color="1E293B")
    thin_side = Side(style="thin", color="CBD5E1")
    border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border
    ws.row_dimensions[1].height = 24

    for r in rows:
        if not isinstance(r, dict):
            continue
        row_vals = [
            str(r.get("siteName") or r.get("site_name") or ""),
            str(r.get("poNo") or r.get("po_no") or ""),
            str(r.get("projectId") or r.get("project_id") or ""),
            str(r.get("siteId") or r.get("site_id") or ""),
            str(r.get("projectType") or r.get("project_type") or ""),
            str(r.get("stn") or ""),
            str(r.get("srn") or ""),
        ]
        if not exclude_cam:
            row_vals.append(str(r.get("cam") or ""))
        row_vals.extend([
            str(r.get("materials") or ""),
            str(r.get("projectStatus") or r.get("project_status") or r.get("status") or ""),
            str(r.get("supportRequired") or r.get("support_required") or ""),
            str(r.get("pendingWith") or r.get("pending_with") or ""),
            str(r.get("remarks") or ""),
            str(r.get("ageing") or ""),
        ])
        ws.append(row_vals)
        cur_row = ws.max_row
        for col_idx in range(1, len(headers) + 1):
            c = ws.cell(row=cur_row, column=col_idx)
            c.font = cell_font
            c.border = border
            c.alignment = Alignment(horizontal="left", vertical="center")

    for col_idx, h in enumerate(headers, start=1):
        col_letter = openpyxl.utils.get_column_letter(col_idx)
        max_len = len(h)
        for row_idx in range(2, ws.max_row + 1):
            val = ws.cell(row=row_idx, column=col_idx).value
            if val is not None:
                max_len = max(max_len, len(str(val)))
        ws.column_dimensions[col_letter].width = min(max(max_len + 4, 12), 80)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    filename = f"{safe_status}_Export_{date.today().isoformat()}.xlsx"
    return Response(
        content=buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/projects/export-styled-excel", summary="Export arbitrary tabular rows to styled Excel (.xlsx) with grey headers and auto-adjusted widths")
def export_styled_excel(
    payload: dict,
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    import io
    import re
    from datetime import date
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

    headers = (payload or {}).get("headers") or []
    rows = (payload or {}).get("rows") or []
    prefix_raw = str((payload or {}).get("filename_prefix") or "Export").strip()
    sheet_raw = str((payload or {}).get("sheet_name") or prefix_raw or "Export").strip()
    safe_prefix = re.sub(r"[^A-Za-z0-9_-]+", "_", prefix_raw).strip("_") or "Export"
    safe_sheet = (re.sub(r"[^A-Za-z0-9 _-]+", "", sheet_raw).strip() or "Export")[:31]

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = safe_sheet

    header_fill = PatternFill(start_color="8C9399", end_color="8C9399", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    cell_font = Font(name="Calibri", size=10, color="1E293B")
    thin_side = Side(style="thin", color="CBD5E1")
    border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    ws.append([str(h) for h in headers])
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border
    ws.row_dimensions[1].height = 24

    for r in rows:
        if not isinstance(r, list):
            continue
        vals = ["" if v is None else str(v) for v in r]
        ws.append(vals)
        cur_row = ws.max_row
        for col_idx in range(1, len(headers) + 1):
            c = ws.cell(row=cur_row, column=col_idx)
            c.font = cell_font
            c.border = border
            c.alignment = Alignment(horizontal="left", vertical="center")

    for col_idx, h in enumerate(headers, start=1):
        col_letter = openpyxl.utils.get_column_letter(col_idx)
        max_len = len(str(h))
        for row_idx in range(2, ws.max_row + 1):
            val = ws.cell(row=row_idx, column=col_idx).value
            if val is not None:
                max_len = max(max_len, len(str(val)))
        ws.column_dimensions[col_letter].width = min(max(max_len + 4, 12), 80)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    filename = f"{safe_prefix}_{date.today().isoformat()}.xlsx"
    return Response(
        content=buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/projects/expenses", summary="Create or Save Project Expense")
def create_project_expense(
    payload: dict,
    db: Session = Depends(get_project_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Saves a new expense record in project_expenses table.
    """
    service = CommercialProjectService(db)
    res = service.save_project_expense(payload)
    return {"success": True, "data": res}


@router.get("/projects/materials", summary="List Project Materials by PO Number")
def get_project_materials(
    po_no: Optional[str] = Query(None, description="PO Number to filter materials"),
    site_id: Optional[str] = Query(None, description="Site ID to filter materials"),
    db: Session = Depends(get_project_db),
    master_db: Session = Depends(get_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Returns materials from project_materials table mapped with telecom_indus_po,
    indus_customer_gbpa (Item Name), and indus_customer_gpba_materials (Material Description).
    """
    service = CommercialProjectService(db)
    items = service.get_project_materials(po_no=po_no, site_id=site_id, master_db=master_db)
    return {"success": True, "count": len(items), "data": items}


@router.post("/projects/materials", summary="Create or Save Project Material")
def create_project_material(
    payload: dict,
    db: Session = Depends(get_project_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Saves a new material record in project_materials table.
    """
    service = CommercialProjectService(db)
    res = service.save_project_material(payload)
    return {"success": True, "data": res}


@router.post("/projects/materials/submit-to-min", summary="Submit approved PM materials to Warehouse MIN")
def submit_pm_materials_to_min(
    payload: dict,
    db: Session = Depends(get_project_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    """
    Marks submitted project_materials rows with min_status='To Be Prepare' so they
    move out of Project Login -> Materials and appear persistently in Warehouse Login -> MIN.
    """
    from sqlalchemy import or_
    from app.models.commercial_project import ProjectMaterial

    po_no = str((payload or {}).get("poNo") or (payload or {}).get("po_no") or "").strip()
    site_id = str((payload or {}).get("siteId") or (payload or {}).get("site_id") or "").strip()
    mat_ids_raw = (payload or {}).get("materialManagementIds") or []
    target_status = str((payload or {}).get("status") or "To Be Prepare").strip() or "To Be Prepare"

    mat_ids = []
    for mid in mat_ids_raw:
        try:
            mat_ids.append(int(mid))
        except (ValueError, TypeError):
            pass

    q = db.query(ProjectMaterial)
    if mat_ids:
        q = q.filter(ProjectMaterial.material_management_id.in_(mat_ids))
    elif po_no and site_id:
        q = q.filter(or_(ProjectMaterial.po_no == po_no, ProjectMaterial.site_id == site_id))
    elif po_no:
        q = q.filter(ProjectMaterial.po_no == po_no)
    elif site_id:
        q = q.filter(ProjectMaterial.site_id == site_id)
    else:
        raise HTTPException(status_code=400, detail="poNo, siteId, or materialManagementIds is required")

    rows = q.all()
    updated = 0
    for r in rows:
        r.min_status = target_status
        if r.approved_qty is None or float(r.approved_qty or 0) == 0:
            r.approved_qty = r.request_qty
        updated += 1

    db.commit()
    return {"success": True, "updated": updated, "minStatus": target_status}


@router.put("/projects/materials/update-qty", summary="Update request_qty for selected PM material row(s)")
def update_pm_material_qty(
    payload: dict,
    db: Session = Depends(get_project_db),
    _auth: AuthenticatedUser = Depends(get_current_user)
):
    from decimal import Decimal
    from app.models.commercial_project import ProjectMaterial

    qty_raw = (payload or {}).get("qty")
    if qty_raw is None or str(qty_raw).strip() == "":
        raise HTTPException(status_code=400, detail="qty is required")
    try:
        new_qty = Decimal(str(qty_raw).replace(",", "").strip())
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid qty value")

    mat_ids_raw = (payload or {}).get("materialManagementIds") or []
    mat_ids = []
    for mid in mat_ids_raw:
        try:
            mat_ids.append(int(mid))
        except (ValueError, TypeError):
            pass

    po_no = str((payload or {}).get("poNo") or (payload or {}).get("po_no") or "").strip()
    site_id = str((payload or {}).get("siteId") or (payload or {}).get("site_id") or "").strip()
    desc = str((payload or {}).get("materialsDescription") or "").strip()

    rows = []
    if mat_ids:
        rows = db.query(ProjectMaterial).filter(ProjectMaterial.material_management_id.in_(mat_ids)).order_by(ProjectMaterial.material_management_id.asc()).all()
    elif po_no and desc:
        q = db.query(ProjectMaterial).filter(ProjectMaterial.po_no == po_no, ProjectMaterial.materials_description == desc)
        if site_id:
            q = q.filter(ProjectMaterial.site_id == site_id)
        rows = q.order_by(ProjectMaterial.material_management_id.asc()).all()

    if not rows:
        raise HTTPException(status_code=404, detail="Matching project material row not found")

    # Set first matching row to exact new_qty and zero out any consolidated duplicate siblings so summed Qty matches
    for idx, r in enumerate(rows):
        r.request_qty = new_qty if idx == 0 else Decimal("0")

    db.commit()
    return {"success": True, "updated": len(rows), "qty": float(new_qty)}


@router.get("/warehouse/min", summary="List Warehouse MIN site records from project_materials")
def list_warehouse_min_records(
    db: Session = Depends(get_project_db),
    master_db: Session = Depends(get_db),
):
    """
    Returns site-grouped MIN records whose project_materials rows were submitted to Warehouse
    (min_status IS NOT NULL), along with their aggregated items and persisted status.
    """
    from app.models.commercial_project import ProjectMaterial

    service = CommercialProjectService(db)
    all_mats = service.get_project_materials(master_db=master_db)
    submitted_mats = [m for m in all_mats if str(m.get("minStatus") or "").strip() != ""]

    grouped = {}
    for m in submitted_mats:
        site_key = str(m.get("siteId") or m.get("poNo") or m.get("id") or "").strip()
        if not site_key:
            continue
        min_id = f"wm-min-{''.join(c for c in site_key if c.isalnum() or c in '_-')}"
        if site_key not in grouped:
            grouped[site_key] = {
                "id": min_id,
                "selected": False,
                "isHighlighted": False,
                "siteId": m.get("siteId") or "",
                "siteName": m.get("siteName") or m.get("siteId") or "",
                "requestDate": m.get("requestDate") or "",
                "requestBy": m.get("requestBy") or "Project Manager",
                "projectId": m.get("projectId") or "",
                "projectType": m.get("projectType") or "",
                "subProjectType": m.get("subProjectType") or "",
                "poNo": m.get("poNo") or "",
                "status": str(m.get("minStatus") or "To Be Prepare").strip(),
                "ageing": m.get("ageing") or "1 Day",
                "isApprovedFromPm": True,
                "transport": {},
                "items": [],
            }
        # Prefer higher-stage MIN status (Ready to Dispatch > To Be Dispatch > To Be Prepare)
        row_st = str(m.get("minStatus") or "").strip()
        _min_prio = {"ready to dispatch": 3, "to be dispatch": 2, "to be prepare": 1}
        cur_st = str(grouped[site_key].get("status") or "").strip()
        if _min_prio.get(row_st.lower(), 0) > _min_prio.get(cur_st.lower(), 0):
            grouped[site_key]["status"] = row_st

        gbpa_list = m.get("gbpaMaterials") or []
        qty_val = float(m.get("raw_mir") or 0)
        rate_val = float(m.get("raw_rate") or 0)
        desc_val = str(m.get("materialsDescription") or m.get("materialName") or m.get("itemName") or "").strip()
        desc_low = desc_val.lower()
        matched_gm = next(
            (gm for gm in gbpa_list if str(gm.get("materialDescription") or "").strip().lower() == desc_low),
            None,
        ) if desc_low and gbpa_list else None
        raw_uom = str((matched_gm or {}).get("uom") or m.get("uom") or "Nos").strip()
        grouped[site_key]["items"].append({
            "id": m.get("id"),
            "itemCode": m.get("itemCode") or (matched_gm or {}).get("materialCode") or "",
            "materialDescription": desc_val or str((matched_gm or {}).get("materialDescription") or "").strip(),
            "uom": raw_uom or "Nos",
            "stockQty": 0,
            "mirQty": round(qty_val, 2),
            "minQty": round(float(m.get("raw_min") or 0), 2),
            "rate": rate_val,
            "amount": round(float(m.get("raw_amount") or 0), 2),
            "selected": False,
            "isTicked": False,
        })

    return {"success": True, "data": list(grouped.values())}


@router.post("/warehouse/min/status", summary="Update Warehouse MIN status in project_materials")
def update_warehouse_min_status(
    payload: dict,
    db: Session = Depends(get_project_db),
):
    from sqlalchemy import or_
    from app.models.commercial_project import ProjectMaterial

    po_no = str((payload or {}).get("poNo") or (payload or {}).get("po_no") or "").strip()
    site_id = str((payload or {}).get("siteId") or (payload or {}).get("site_id") or "").strip()
    new_status = str((payload or {}).get("status") or "").strip()
    if not new_status:
        raise HTTPException(status_code=400, detail="status is required")

    q = db.query(ProjectMaterial)
    if po_no and site_id:
        q = q.filter(or_(ProjectMaterial.po_no == po_no, ProjectMaterial.site_id == site_id))
    elif po_no:
        q = q.filter(ProjectMaterial.po_no == po_no)
    elif site_id:
        q = q.filter(ProjectMaterial.site_id == site_id)
    else:
        return {"success": False, "updated": 0}

    rows = q.all()
    for r in rows:
        r.min_status = new_status
    db.commit()
    return {"success": True, "updated": len(rows), "status": new_status}


@router.post("/warehouse/dispatch-tasks", summary="Create 'Goods To Be Delivered' and 'MIN/STN To Be Receive' tasks in task table on WH Transport Submit")
def create_warehouse_dispatch_tasks(
    payload: dict,
    db: Session = Depends(get_project_db),
):
    """
    On Warehouse Login MIN / STN Transport Details Submit:
    For each selected row, creates two rows in `task` table of Project DB:
      1. 'Goods To Be Delivered' assigned to Driver Name entered in Transport Details.
      2. 'MIN To Be Receive' (for MIN) / 'STN To Be Receive' (for STN) assigned to
         the person assigned in the 'MIR to be receive' task for that PO/Site.
    """
    from datetime import date as _date
    from sqlalchemy import func
    from app.models.commercial_project import ProjectTask

    doc_type = str((payload or {}).get("docType") or (payload or {}).get("doc_type") or "MIN").strip().upper()
    driver_name = str((payload or {}).get("driverName") or (payload or {}).get("driver_name") or "").strip()
    rows_in = (payload or {}).get("rows")
    if not isinstance(rows_in, list) or len(rows_in) == 0:
        rows_in = [payload]

    receive_task_name = "STN To Be Receive" if doc_type == "STN" else "MIN To Be Receive"
    created_tasks = []

    for r in rows_in:
        po_no = str((r or {}).get("poNo") or (r or {}).get("po_no") or "").strip()
        site_id = str((r or {}).get("siteId") or (r or {}).get("site_id") or "").strip()
        project_id = str((r or {}).get("projectId") or (r or {}).get("project_id") or "").strip()
        boq_no = str((r or {}).get("boqNo") or (r or {}).get("boq_no") or "").strip()
        infra_cat = str((r or {}).get("infraCategory") or (r or {}).get("infra_category") or "").strip()
        qty_raw = (r or {}).get("qty")
        qty_val = None
        if qty_raw is not None and str(qty_raw).strip() != "":
            try:
                qty_val = float(str(qty_raw).replace(",", "").strip())
            except Exception:
                qty_val = None

        # Lookup person assigned in 'MIR to be receive' task (fallback to any MIR task) for this PO / Site
        mir_assignee = ""
        mir_emp_id = ""
        try:
            q_mir = db.query(ProjectTask).filter(
                func.lower(func.trim(ProjectTask.task_name)).in_([
                    "mir to be receive",
                    "mir to be received",
                    "mir to be raise",
                    "mir to be raised",
                ])
            )
            if po_no and site_id:
                mir_rec = q_mir.filter(
                    func.lower(func.trim(ProjectTask.po_no)) == po_no.lower(),
                    func.lower(func.trim(ProjectTask.site_id)) == site_id.lower(),
                ).order_by(ProjectTask.id.desc()).first()
            else:
                mir_rec = None
            if not mir_rec and site_id:
                mir_rec = q_mir.filter(func.lower(func.trim(ProjectTask.site_id)) == site_id.lower()).order_by(ProjectTask.id.desc()).first()
            if not mir_rec and po_no:
                mir_rec = q_mir.filter(func.lower(func.trim(ProjectTask.po_no)) == po_no.lower()).order_by(ProjectTask.id.desc()).first()
            if mir_rec:
                mir_assignee = str(mir_rec.supervisor_name or mir_rec.responsible or "").strip()
                mir_emp_id = str(mir_rec.employee_id or "").strip()
        except Exception:
            pass

        # 1. Task: Goods To Be Delivered -> assigned to Driver Name
        t_goods = ProjectTask(
            task_name="Goods To Be Delivered",
            activity_date=_date.today(),
            site_visit_required=False,
            e_ptw=False,
            h_ptw=False,
            m_ptw=False,
            supervisor_name=driver_name or None,
            po_no=po_no or None,
            site_id=site_id or None,
            boq_no=boq_no or None,
            project_id=project_id or None,
            infra_category=infra_cat or None,
            status="Goods To Be Delivered",
            responsible=driver_name or None,
            qty=qty_val,
            doc_type=doc_type,
        )
        db.add(t_goods)

        # 2. Task: MIN/STN To Be Receive -> assigned to MIR to be receive assignee
        t_recv = ProjectTask(
            task_name=receive_task_name,
            activity_date=_date.today(),
            site_visit_required=False,
            e_ptw=False,
            h_ptw=False,
            m_ptw=False,
            supervisor_name=mir_assignee or None,
            employee_id=mir_emp_id or None,
            po_no=po_no or None,
            site_id=site_id or None,
            boq_no=boq_no or None,
            project_id=project_id or None,
            infra_category=infra_cat or None,
            status=receive_task_name,
            responsible=mir_assignee or None,
            qty=qty_val,
            doc_type=doc_type,
        )
        db.add(t_recv)
        db.flush()

        created_tasks.append({
            "goodsTaskId": t_goods.id,
            "goodsTaskName": t_goods.task_name,
            "goodsAssignee": t_goods.supervisor_name or "",
            "receiveTaskId": t_recv.id,
            "receiveTaskName": t_recv.task_name,
            "receiveAssignee": t_recv.supervisor_name or "",
            "poNo": po_no,
            "siteId": site_id,
            "docType": doc_type,
        })

    db.commit()
    return {"success": True, "createdCount": len(created_tasks) * 2, "tasks": created_tasks}


# ==========================================================================
# DPR, ATTENDANCE, MEMBERS, SURVEY, POLE MOUNT, AND CIVIL WORKS ENDPOINTS
# ==========================================================================

def _parse_date_val(val):
    from datetime import date, datetime
    if not val:
        return None
    if isinstance(val, date):
        return val
    s = str(val).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except Exception:
            pass
    return None


def _parse_time_val(val):
    from datetime import time, datetime
    if not val:
        return None
    if isinstance(val, time):
        return val
    s = str(val).strip()
    for fmt in ("%H:%M:%S", "%H:%M", "%I:%M %p", "%I:%M%p"):
        try:
            return datetime.strptime(s, fmt).time()
        except Exception:
            pass
    return None


def _parse_num_val(val, default=0.0):
    import re
    if val is None or val == "":
        return default
    try:
        return float(str(val).replace(",", "").strip())
    except Exception:
        m = re.search(r"[-+]?\d*\.?\d+", str(val))
        if m:
            try:
                return float(m.group(0))
            except Exception:
                pass
        return default


def _find_telecom_project(db: Session, project_id: Optional[str] = None, po_no: Optional[str] = None, site_id: Optional[str] = None):
    from app.models.commercial_project import TelecomProject
    q = db.query(TelecomProject)
    proj = None
    if project_id:
        pid_str = str(project_id).strip()
        pid_clean = pid_str
        if pid_clean.lower().startswith("prj-"):
            pid_clean = pid_clean[4:].strip()
        if pid_clean.isdigit():
            proj = q.filter(TelecomProject.project_id == int(pid_clean)).first()
        if not proj:
            proj = q.filter(TelecomProject.project_code == pid_str).first()
    if not proj and po_no and site_id:
        proj = q.filter(TelecomProject.po_no == str(po_no).strip(), TelecomProject.site_id == str(site_id).strip()).first()
    if not proj and po_no:
        proj = q.filter(TelecomProject.po_no == str(po_no).strip()).first()
    if not proj and site_id:
        proj = q.filter(TelecomProject.site_id == str(site_id).strip()).first()
    return proj


@router.get("/dpr", summary="List DPR records from dpr table in Project DB")
def list_dpr_records(
    po_no: Optional[str] = Query(None),
    site_id: Optional[str] = Query(None),
    project_code: Optional[str] = Query(None),
    db: Session = Depends(get_project_db)
):
    from app.models.commercial_project import DprRecord
    q = db.query(DprRecord)
    if po_no and po_no.strip():
        q = q.filter(DprRecord.po_no == po_no.strip())
    if site_id and site_id.strip():
        q = q.filter(DprRecord.site_id == site_id.strip())
    if project_code and project_code.strip():
        q = q.filter(DprRecord.project_code == project_code.strip())
    all_rows = q.order_by(DprRecord.activity_tracking_id.asc()).all()

    # Exclude rows auto-inserted from the Task tab (status='Assigned' with taskname set);
    # return real DPR records directly linked to the dpr table columns.
    rows = [
        r for r in all_rows
        if not (str(r.status or "").strip().lower() == "assigned" and str(r.taskname or "").strip())
    ]
    data = []
    for r in rows:
        # Expand each PTW Type into its own separate row
        ptw_entries = []
        if r.ptw_type and "," in str(r.ptw_type):
            t_parts = [p.strip() for p in str(r.ptw_type).split(",") if p.strip()]
            n_parts = [p.strip() for p in str(r.ptw_number or "").split(",")] if r.ptw_number else []
            s_parts = [p.strip() for p in str(r.ptw_status or "").split(",")] if r.ptw_status else []
            for idx_p, pt in enumerate(t_parts):
                p_num = n_parts[idx_p] if idx_p < len(n_parts) and n_parts[idx_p] else ""
                p_stat = s_parts[idx_p] if idx_p < len(s_parts) and s_parts[idx_p] else (r.ptw_status or "")
                ptw_entries.append((pt, p_num, p_stat))
        else:
            if r.e_ptw_number:
                ptw_entries.append(("E-PTW", r.e_ptw_number, r.e_ptw_status or ""))
            if r.h_ptw_number:
                ptw_entries.append(("H-PTW", r.h_ptw_number, r.h_ptw_status or ""))
            if r.m_ptw_number:
                ptw_entries.append(("M-PTW", r.m_ptw_number, r.m_ptw_status or ""))
            if r.c_ptw_number:
                ptw_entries.append(("C-PTW", r.c_ptw_number, r.c_ptw_status or ""))
            if not ptw_entries:
                p_num = r.ptw_number or ""
                p_type = r.ptw_type or ""
                p_stat = r.ptw_status or ""
                ptw_entries.append((p_type, p_num, p_stat))

        for pt_type, pt_num, pt_stat in ptw_entries:
            data.append({
                "id": r.activity_tracking_id,
                "poNo": r.po_no or "",
                "siteId": r.site_id or "",
                "siteName": r.site_name or "",
                "projectCode": r.project_code or "",
                "projectId": r.project_code or "",
                "date": r.date.strftime("%d/%m/%Y") if r.date else "",
                "ptwDate": r.date.strftime("%d/%m/%Y") if r.date else "",
                "requestDate": r.date.strftime("%d/%m/%Y") if r.date else "",
                "stage": r.stage or "",
                "activity": r.activity or "",
                "startPhoto": r.start_photo or "",
                "endPhoto": r.end_photo or "",
                "status": r.status or "",
                "ptwStatus": pt_stat,
                "ptwType": pt_type,
                "ptwNo": pt_num,
                "ptwNumber": pt_num,
                "updateBy": r.team_leader or r.e_stag_supervisor or r.h_stag_supervisor or r.c_ptw_supervisor or "",
                "photo": r.start_photo or r.end_photo or "",
                "projectType": r.project_type or "",
                "subProjectType": r.sub_project_type or "",
                "supervisor": r.team_leader or r.e_stag_supervisor or r.h_stag_supervisor or r.c_ptw_supervisor or "",
                "teamLeader": r.team_leader or r.e_stag_supervisor or r.h_stag_supervisor or r.c_ptw_supervisor or "",
                "auditEngineer": r.audit_engineer_name or "",
                "auditEngineerName": r.audit_engineer_name or "",
                "auditEngineerContactNumber": r.audit_engineer_contact_number or "",
                "mobileNumber": r.audit_engineer_contact_number or "",
                "imapOffer": r.imap_offer or "",
                "checkIn": r.i_map_check_in.strftime("%I:%M %p") if r.i_map_check_in else "",
                "checkOut": r.i_map_check_out.strftime("%I:%M %p") if r.i_map_check_out else "",
                "hPtwNo": r.h_ptw_number or "",
                "hPtwDocs": r.h_ptw_documents or "",
                "hPtwStatus": r.h_ptw_status or "",
                "ePtwNo": r.e_ptw_number or "",
                "ePtwDocs": r.e_ptw_documents or "",
                "ePtwStatus": r.e_ptw_status or "",
                "cPtwNo": r.c_ptw_number or "",
                "cPtwDocs": r.c_ptw_documents or "",
                "cPtwStatus": r.c_ptw_status or "",
                "mPtwNo": r.m_ptw_number or "",
                "mPtwDocs": r.m_ptw_documents or "",
                "mPtwStatus": r.m_ptw_status or "",
                "taskname": r.taskname or "",
                "siteVisitRequired": bool(r.site_visit_required),
                "eStagSupervisor": r.e_stag_supervisor or "",
                "hStagSupervisor": r.h_stag_supervisor or "",
                "cPtwSupervisor": r.c_ptw_supervisor or ""
            })

    # Include 'Project to be complete' tasks from `nexus_project.task` so DPR shows
    # Date, PTW Type, PTW No (from MIS PTW page), and Supervisor in Update column.
    if (po_no and po_no.strip()) or (site_id and site_id.strip()):
        from sqlalchemy import func
        from app.models.commercial_project import ProjectTask

        tq = db.query(ProjectTask).filter(
            func.lower(func.trim(ProjectTask.task_name)) == "project to be complete"
        )
        if po_no and po_no.strip():
            tq = tq.filter(func.lower(func.trim(ProjectTask.po_no)) == po_no.strip().lower())
        if site_id and site_id.strip():
            tq = tq.filter(func.lower(func.trim(ProjectTask.site_id)) == site_id.strip().lower())
        task_rows = tq.order_by(ProjectTask.id.asc()).all()

        existing_by_date_type = {}
        for d_item in data:
            key = (str(d_item.get("date") or "").strip(), str(d_item.get("ptwType") or "").strip().upper())
            if key[0] and key[1]:
                existing_by_date_type[key] = d_item

        for t in task_rows:
            date_str = t.activity_date.strftime("%d/%m/%Y") if t.activity_date else ""
            ptw_specs = [
                ("e", "E-PTW", bool(t.e_ptw), t.e_ptw_id, t.eptw_name),
                ("h", "H-PTW", bool(t.h_ptw), t.h_ptw_id, t.hptw_name),
                ("m", "M-PTW", bool(t.m_ptw), t.m_ptw_id, t.mptw_name),
            ]
            enabled_specs = [s for s in ptw_specs if s[2]]
            if not enabled_specs:
                enabled_specs = [("none", "", True, None, t.supervisor_name)]

            for ptw_key, ptw_label, _en, ptw_id_val, ptw_name_val in enabled_specs:
                clean_ptw_id = str(ptw_id_val or "").strip()
                clean_sup = str(ptw_name_val or "").strip() or str(t.supervisor_name or "").strip()
                ptw_stat = ("Issued" if clean_ptw_id else "Pending") if ptw_label else ""

                match_key = (date_str, ptw_label.upper())
                if ptw_label and match_key in existing_by_date_type:
                    target = existing_by_date_type[match_key]
                    if clean_ptw_id:
                        target["ptwNo"] = clean_ptw_id
                        target["ptwNumber"] = clean_ptw_id
                        target["ptwStatus"] = "Issued"
                    if clean_sup:
                        target["updateBy"] = clean_sup
                        target["supervisor"] = clean_sup
                        target["teamLeader"] = clean_sup
                    continue

                data.append({
                    "id": f"task-{t.id}-{ptw_key}",
                    "taskId": t.id,
                    "ptwKey": ptw_key,
                    "poNo": t.po_no or "",
                    "siteId": t.site_id or "",
                    "siteName": "",
                    "projectCode": project_code or "",
                    "projectId": project_code or "",
                    "date": date_str,
                    "ptwDate": date_str,
                    "requestDate": date_str,
                    "stage": "",
                    "activity": "",
                    "startPhoto": "",
                    "endPhoto": "",
                    "status": "",
                    "ptwStatus": ptw_stat,
                    "ptwType": ptw_label,
                    "ptwNo": clean_ptw_id,
                    "ptwNumber": clean_ptw_id,
                    "updateBy": clean_sup,
                    "photo": "",
                    "projectType": "",
                    "subProjectType": "",
                    "supervisor": clean_sup,
                    "teamLeader": clean_sup,
                    "auditEngineer": "",
                    "auditEngineerName": "",
                    "auditEngineerContactNumber": "",
                    "mobileNumber": "",
                    "imapOffer": "",
                    "checkIn": "",
                    "checkOut": "",
                    "taskname": "",
                })

    return {"success": True, "count": len(data), "data": data}


@router.post("/dpr", summary="Create DPR record in dpr table in Project DB")
def create_dpr_record(
    payload: dict,
    db: Session = Depends(get_project_db)
):
    from datetime import date
    from app.models.commercial_project import DprRecord
    rec = DprRecord(
        company_name=payload.get("companyName") or payload.get("company_name") or "Nexus",
        customer_name=payload.get("customerName") or payload.get("customer_name") or "Indus Towers Ltd",
        project_code=payload.get("projectCode") or payload.get("project_code"),
        po_no=payload.get("poNo") or payload.get("po_no"),
        site_id=payload.get("siteId") or payload.get("site_id"),
        site_name=payload.get("siteName") or payload.get("site_name"),
        date=_parse_date_val(payload.get("date")) or date.today(),
        stage=payload.get("stage") or "",
        activity=payload.get("activity") or "",
        start_photo=payload.get("startPhoto") or payload.get("start_photo") or "View",
        end_photo=payload.get("endPhoto") or payload.get("end_photo") or "View",
        status=payload.get("status") or "Pending",
        h_ptw_number=payload.get("hPtwNo") or payload.get("h_ptw_number"),
        h_ptw_documents=payload.get("hPtwDocs") or payload.get("h_ptw_documents"),
        h_ptw_status=payload.get("hPtwStatus") or payload.get("h_ptw_status"),
        e_ptw_number=payload.get("ePtwNo") or payload.get("e_ptw_number"),
        e_ptw_documents=payload.get("ePtwDocs") or payload.get("e_ptw_documents"),
        e_ptw_status=payload.get("ePtwStatus") or payload.get("e_ptw_status"),
        c_ptw_number=payload.get("cPtwNo") or payload.get("c_ptw_number"),
        c_ptw_documents=payload.get("cPtwDocs") or payload.get("c_ptw_documents"),
        c_ptw_status=payload.get("cPtwStatus") or payload.get("c_ptw_status"),
        m_ptw_number=payload.get("mPtwNo") or payload.get("m_ptw_number"),
        m_ptw_documents=payload.get("mPtwDocs") or payload.get("m_ptw_documents"),
        m_ptw_status=payload.get("mPtwStatus") or payload.get("m_ptw_status"),
        taskname=payload.get("taskname") or payload.get("taskName") or payload.get("taskType"),
        site_visit_required=bool(payload.get("siteVisitRequired") or payload.get("site_visit_required")),
        e_stag_supervisor=payload.get("eStagSupervisor") or payload.get("e_stag_supervisor") or payload.get("ePtwSupervisor") or payload.get("ePtw"),
        h_stag_supervisor=payload.get("hStagSupervisor") or payload.get("h_stag_supervisor") or payload.get("hPtwSupervisor") or payload.get("hPtw"),
        c_ptw_supervisor=payload.get("cPtwSupervisor") or payload.get("c_ptw_supervisor") or payload.get("mPtwSupervisor") or payload.get("mPtw"),
    )
    db.add(rec)
    db.commit()
    db.refresh(rec)
    return {
        "success": True,
        "data": {
            "id": rec.activity_tracking_id,
            "poNo": rec.po_no or "",
            "siteId": rec.site_id or "",
            "siteName": rec.site_name or "",
            "date": rec.date.strftime("%d/%m/%Y") if rec.date else "",
            "stage": rec.stage or "",
            "activity": rec.activity or "",
            "status": rec.status or "Pending"
        }
    }


@router.put("/dpr/{dpr_id}", summary="Update DPR record in dpr table in Project DB")
def update_dpr_record(
    dpr_id: int,
    payload: dict,
    db: Session = Depends(get_project_db)
):
    from app.models.commercial_project import DprRecord
    rec = db.query(DprRecord).filter(DprRecord.activity_tracking_id == dpr_id).first()
    if not rec:
        raise HTTPException(status_code=404, detail="DPR record not found")
    for k, attr in [
        ("stage", "stage"), ("activity", "activity"), ("status", "status"),
        ("poNo", "po_no"), ("po_no", "po_no"), ("siteId", "site_id"), ("site_id", "site_id"),
        ("siteName", "site_name"), ("site_name", "site_name"),
        ("projectCode", "project_code"), ("project_code", "project_code"),
        ("projectId", "project_code"), ("project_id", "project_code"),
        ("hPtwNo", "h_ptw_number"), ("hPtwStatus", "h_ptw_status"),
        ("ePtwNo", "e_ptw_number"), ("ePtwStatus", "e_ptw_status"),
        ("cPtwNo", "c_ptw_number"), ("cPtwStatus", "c_ptw_status"),
        ("mPtwNo", "m_ptw_number"), ("mPtwStatus", "m_ptw_status"),
        ("ptwNo", "ptw_number"), ("ptw_number", "ptw_number"), ("ptwNumber", "ptw_number"),
        ("ptwStatus", "ptw_status"), ("ptw_status", "ptw_status"),
        ("ptwType", "ptw_type"), ("ptw_type", "ptw_type"),
        ("projectType", "project_type"), ("project_type", "project_type"),
        ("subProjectType", "sub_project_type"), ("sub_project_type", "sub_project_type"),
        ("supervisor", "team_leader"), ("teamLeader", "team_leader"), ("team_leader", "team_leader"),
        ("auditEngineer", "audit_engineer_name"), ("auditEngineerName", "audit_engineer_name"), ("audit_engineer_name", "audit_engineer_name"),
        ("mobileNumber", "audit_engineer_contact_number"), ("auditEngineerContactNumber", "audit_engineer_contact_number"), ("audit_engineer_contact_number", "audit_engineer_contact_number"),
        ("imapOffer", "imap_offer"), ("i_map_offer", "imap_offer"),
        ("taskname", "taskname"), ("taskName", "taskname"), ("taskType", "taskname"),
        ("siteVisitRequired", "site_visit_required"), ("site_visit_required", "site_visit_required"),
        ("eStagSupervisor", "e_stag_supervisor"), ("e_stag_supervisor", "e_stag_supervisor"),
        ("hStagSupervisor", "h_stag_supervisor"), ("h_stag_supervisor", "h_stag_supervisor"),
        ("cPtwSupervisor", "c_ptw_supervisor"), ("c_ptw_supervisor", "c_ptw_supervisor"),
    ]:
        if k in payload and payload[k] is not None:
            setattr(rec, attr, payload[k])
    
    # Sync PTW number & document to specific PTW type columns if relevant
    if "ptwNo" in payload or "ptw_number" in payload:
        new_ptw = payload.get("ptwNo") if "ptwNo" in payload else payload.get("ptw_number")
        rec.ptw_number = new_ptw
        ptw_t = str(rec.ptw_type or "").upper()
        if "H-PTW" in ptw_t:
            rec.h_ptw_number = new_ptw
        elif "E-PTW" in ptw_t:
            rec.e_ptw_number = new_ptw
        elif "C-PTW" in ptw_t:
            rec.c_ptw_number = new_ptw
        elif "M-PTW" in ptw_t:
            rec.m_ptw_number = new_ptw

    if "docUrl" in payload or "doc_url" in payload:
        doc_val = payload.get("docUrl") or payload.get("doc_url")
        ptw_t = str(rec.ptw_type or "").upper()
        if "H-PTW" in ptw_t:
            rec.h_ptw_documents = doc_val
        elif "E-PTW" in ptw_t:
            rec.e_ptw_documents = doc_val
        elif "C-PTW" in ptw_t:
            rec.c_ptw_documents = doc_val
        elif "M-PTW" in ptw_t:
            rec.m_ptw_documents = doc_val

    if "date" in payload and payload["date"]:
        d = _parse_date_val(payload["date"])
        if d:
            rec.date = d
    db.commit()
    db.refresh(rec)
    return {"success": True, "id": rec.activity_tracking_id}


@router.delete("/dpr/{dpr_id}", summary="Delete DPR record from dpr table in Project DB")
def delete_dpr_record(
    dpr_id: int,
    db: Session = Depends(get_project_db)
):
    from app.models.commercial_project import DprRecord
    rec = db.query(DprRecord).filter(DprRecord.activity_tracking_id == dpr_id).first()
    if not rec:
        raise HTTPException(status_code=404, detail="DPR record not found")
    db.delete(rec)
    db.commit()
    return {"success": True, "deletedId": dpr_id}


# --------------------------------------------------------------------------
# ATTENDANCE ENDPOINTS (nexus_admin.attendance table in Master DB)
# --------------------------------------------------------------------------

@router.get("/dpr/attendance", summary="List Attendance records from nexus_admin.attendance table")
def list_dpr_attendance(
    site_id: Optional[str] = Query(None),
    master_db: Session = Depends(get_db)
):
    from sqlalchemy import text
    import calendar

    month_map = {
        "jan": 1, "january": 1,
        "feb": 2, "february": 2,
        "mar": 3, "march": 3,
        "apr": 4, "april": 4,
        "may": 5,
        "jun": 6, "june": 6,
        "jul": 7, "july": 7,
        "aug": 8, "august": 8,
        "sep": 9, "sept": 9, "september": 9,
        "oct": 10, "october": 10,
        "nov": 11, "november": 11,
        "dec": 12, "december": 12,
    }

    rows = master_db.execute(
        text("SELECT * FROM nexus_admin.attendance ORDER BY attendance_id ASC")
    ).mappings().all()

    all_entries = []
    site_entries = []
    site_filter = (site_id or "").strip().lower()

    for r in rows:
        att_id = r.get("attendance_id")
        emp_id = str(r.get("employee_id") or "").strip()
        emp_name = str(r.get("employee_name") or "").strip()
        yr = r.get("year")
        mo_raw = str(r.get("month") or "").strip()
        mo_num = month_map.get(mo_raw.lower())
        if mo_num is None:
            try:
                mo_num = int(mo_raw)
            except Exception:
                mo_num = 1
        try:
            yr_num = int(yr) if yr else 2026
        except Exception:
            yr_num = 2026
        max_day = calendar.monthrange(yr_num, max(1, min(12, mo_num)))[1]

        for d in range(1, max_day + 1):
            day_code = str(r.get(f"day_{d}") or "").strip().upper()
            day_status = str(r.get(f"day_{d}_status") or "").strip()
            day_loc = str(r.get(f"day_{d}_location") or "").strip()
            ci = r.get(f"day_{d}_check_in_time")
            co = r.get(f"day_{d}_check_out_time")
            hrs_raw = r.get(f"day_{d}_total_hrs")
            hrs = float(hrs_raw or 0) if hrs_raw is not None else 0.0

            is_present = (
                day_code == "P"
                or day_status.lower() == "present"
                or ci is not None
                or co is not None
                or hrs > 0
            )
            if not is_present:
                continue

            ci_str = ci.strftime("%H:%M") if hasattr(ci, "strftime") else (str(ci)[:5] if ci else "")
            co_str = co.strftime("%H:%M") if hasattr(co, "strftime") else (str(co)[:5] if co else "")
            date_str = f"{d:02d}/{mo_num:02d}/{yr_num}"

            entry = {
                "id": f"{att_id}-{d}",
                "attendanceId": att_id,
                "siteId": site_id or "",
                "location": day_loc,
                "status": day_status or ("Present" if day_code == "P" else day_code),
                "employeeId": emp_id,
                "employeeName": emp_name,
                "date": date_str,
                "checkInTime": ci_str,
                "checkOutTime": co_str,
                "totalHours": round(hrs, 2),
                "salaryPerDay": 0.0,
                "salaryAmount": 0.0,
            }
            all_entries.append(entry)
            if site_filter and site_filter in day_loc.lower():
                site_entries.append(entry)

    data = site_entries if site_filter else []
    total_salary = sum(float(e.get("salaryAmount") or 0) for e in data)
    return {
        "success": True,
        "count": len(data),
        "totalSalary": round(total_salary, 2),
        "data": data
    }


@router.post("/dpr/attendance", summary="Create Attendance record in attendance table in Project DB")
def create_dpr_attendance(
    payload: dict,
    db: Session = Depends(get_project_db)
):
    from datetime import date, time
    from decimal import Decimal
    from app.models.commercial_project import ProjectAttendance

    sal_day = _parse_num_val(payload.get("salaryPerDay") or payload.get("salary_per_day"), 0.0)
    sal_amt = _parse_num_val(payload.get("salaryAmount") or payload.get("salary_amount") or payload.get("salary"), sal_day)
    hrs = _parse_num_val(payload.get("totalHours") or payload.get("total_hours") or payload.get("hours"), 8.0)

    rec = ProjectAttendance(
        site_id=(payload.get("siteId") or payload.get("site_id") or "").strip() or None,
        employee_id=(payload.get("employeeId") or payload.get("employee_id") or "").strip() or None,
        employee_name=(payload.get("employeeName") or payload.get("employee_name") or payload.get("name") or "").strip(),
        date=_parse_date_val(payload.get("date")) or date.today(),
        check_in_time=_parse_time_val(payload.get("checkInTime") or payload.get("check_in_time") or payload.get("checkIn")) or time(9, 0),
        check_out_time=_parse_time_val(payload.get("checkOutTime") or payload.get("check_out_time") or payload.get("checkOut")) or time(18, 0),
        total_hours=Decimal(str(hrs)),
        salary_per_day=Decimal(str(sal_day)),
        salary_amount=Decimal(str(sal_amt))
    )
    db.add(rec)
    db.commit()
    db.refresh(rec)
    return {
        "success": True,
        "data": {
            "id": rec.attendance_id,
            "siteId": rec.site_id or "",
            "employeeId": rec.employee_id or "",
            "employeeName": rec.employee_name or "",
            "date": rec.date.strftime("%d/%m/%Y") if rec.date else "",
            "checkInTime": rec.check_in_time.strftime("%H:%M") if rec.check_in_time else "",
            "checkOutTime": rec.check_out_time.strftime("%H:%M") if rec.check_out_time else "",
            "totalHours": float(rec.total_hours or 0),
            "salaryPerDay": float(rec.salary_per_day or 0),
            "salaryAmount": float(rec.salary_amount or 0)
        }
    }


@router.put("/dpr/attendance/{attendance_id}", summary="Update Attendance record in attendance table in Project DB")
def update_dpr_attendance(
    attendance_id: int,
    payload: dict,
    db: Session = Depends(get_project_db)
):
    from decimal import Decimal
    from app.models.commercial_project import ProjectAttendance
    rec = db.query(ProjectAttendance).filter(ProjectAttendance.attendance_id == attendance_id).first()
    if not rec:
        raise HTTPException(status_code=404, detail="Attendance record not found")
    if "siteId" in payload or "site_id" in payload:
        rec.site_id = payload.get("siteId") or payload.get("site_id")
    if "employeeId" in payload or "employee_id" in payload:
        rec.employee_id = payload.get("employeeId") or payload.get("employee_id")
    if "employeeName" in payload or "employee_name" in payload or "name" in payload:
        rec.employee_name = payload.get("employeeName") or payload.get("employee_name") or payload.get("name")
    if "date" in payload and payload["date"]:
        d = _parse_date_val(payload["date"])
        if d:
            rec.date = d
    if "checkInTime" in payload or "check_in_time" in payload:
        t = _parse_time_val(payload.get("checkInTime") or payload.get("check_in_time"))
        if t:
            rec.check_in_time = t
    if "checkOutTime" in payload or "check_out_time" in payload:
        t = _parse_time_val(payload.get("checkOutTime") or payload.get("check_out_time"))
        if t:
            rec.check_out_time = t
    if "totalHours" in payload or "total_hours" in payload:
        rec.total_hours = Decimal(str(_parse_num_val(payload.get("totalHours") if "totalHours" in payload else payload.get("total_hours"))))
    if "salaryPerDay" in payload or "salary_per_day" in payload:
        rec.salary_per_day = Decimal(str(_parse_num_val(payload.get("salaryPerDay") if "salaryPerDay" in payload else payload.get("salary_per_day"))))
    if "salaryAmount" in payload or "salary_amount" in payload or "salary" in payload:
        val = payload.get("salaryAmount") if "salaryAmount" in payload else (payload.get("salary_amount") if "salary_amount" in payload else payload.get("salary"))
        rec.salary_amount = Decimal(str(_parse_num_val(val)))
    db.commit()
    db.refresh(rec)
    return {"success": True, "id": rec.attendance_id}


@router.delete("/dpr/attendance/{attendance_id}", summary="Delete Attendance record from attendance table in Project DB")
def delete_dpr_attendance(
    attendance_id: int,
    db: Session = Depends(get_project_db)
):
    from app.models.commercial_project import ProjectAttendance
    rec = db.query(ProjectAttendance).filter(ProjectAttendance.attendance_id == attendance_id).first()
    if not rec:
        raise HTTPException(status_code=404, detail="Attendance record not found")
    db.delete(rec)
    db.commit()
    return {"success": True, "deletedId": attendance_id}


# --------------------------------------------------------------------------
# MEMBERS ENDPOINTS (members table in Project DB)
# --------------------------------------------------------------------------

@router.get("/dpr/members", summary="List active Members from members table in Project DB")
def list_dpr_members(
    po_no: Optional[str] = Query(None),
    site_id: Optional[str] = Query(None),
    db: Session = Depends(get_project_db),
    master_db: Session = Depends(get_db)
):
    from sqlalchemy import text
    from app.models.commercial_project import ProjectMember

    q = db.query(ProjectMember).filter(
        or_(ProjectMember.status == "Active", ProjectMember.status.is_(None))
    )
    if po_no and po_no.strip():
        q_scoped = q.filter(ProjectMember.po_no == po_no.strip())
        rows = q_scoped.order_by(ProjectMember.member_id.asc()).all()
        if not rows and site_id and site_id.strip():
            rows = q.filter(ProjectMember.site_id == site_id.strip()).order_by(ProjectMember.member_id.asc()).all()
        if not rows:
            # Also include members with null/empty po_no if any were inserted directly into DB
            rows = q.filter(or_(ProjectMember.po_no == po_no.strip(), ProjectMember.po_no.is_(None), ProjectMember.po_no == "")).order_by(ProjectMember.member_id.asc()).all()
    elif site_id and site_id.strip():
        rows = q.filter(or_(ProjectMember.site_id == site_id.strip(), ProjectMember.site_id.is_(None), ProjectMember.site_id == "")).order_by(ProjectMember.member_id.asc()).all()
    else:
        rows = q.order_by(ProjectMember.member_id.asc()).all()

    # Build lookup of employee mobile numbers only if any returned member is missing contact_number
    emp_contacts = {}
    if rows and any(not (r.contact_number or "").strip() for r in rows):
        try:
            emp_rows = master_db.execute(
                text("SELECT employee_id, employee_code, employee_name, mobile_number FROM company_employee_details")
            ).fetchall()
            for er in emp_rows:
                mob = str(er[3]).strip() if er[3] else ""
                if not mob:
                    continue
                if er[2]:
                    emp_contacts[str(er[2]).strip().lower()] = mob
                if er[1]:
                    emp_contacts[str(er[1]).strip().lower()] = mob
                if er[0]:
                    emp_contacts[str(er[0]).strip().lower()] = mob
        except Exception:
            pass

    data = []
    for r in rows:
        if r.status and r.status.strip().lower() in ("inactive", "in-active", "deactivated"):
            continue
        c_num = r.contact_number or ""
        if not c_num and r.employee_name:
            c_num = emp_contacts.get(r.employee_name.strip().lower(), "")
        if not c_num and r.employee_id:
            c_num = emp_contacts.get(r.employee_id.strip().lower(), "")
        data.append({
            "id": r.member_id,
            "poNo": r.po_no or "",
            "siteId": r.site_id or "",
            "employeeId": r.employee_id or "",
            "name": r.employee_name or "",
            "employeeName": r.employee_name or "",
            "designation": r.designation or "Supervisor",
            "contact": c_num,
            "contactNumber": c_num,
            "status": r.status or "Active"
        })
    return {"success": True, "count": len(data), "data": data}


@router.post("/dpr/members", summary="Add Member in members table in Project DB")
def create_dpr_member(
    payload: dict,
    db: Session = Depends(get_project_db),
    master_db: Session = Depends(get_db)
):
    from sqlalchemy import text
    from app.models.commercial_project import ProjectMember

    emp_name = (payload.get("name") or payload.get("employeeName") or payload.get("employee_name") or "").strip()
    emp_id = (payload.get("employeeId") or payload.get("employee_id") or "").strip()
    c_num = (payload.get("contact") or payload.get("contactNumber") or payload.get("contact_number") or "").strip()

    if emp_name and (not emp_id or not c_num):
        try:
            row = master_db.execute(
                text("SELECT employee_id, employee_code, mobile_number FROM company_employee_details WHERE LOWER(TRIM(employee_name)) = LOWER(TRIM(:n)) LIMIT 1"),
                {"n": emp_name}
            ).fetchone()
            if row:
                if not emp_id:
                    emp_id = str(row[1]).strip() if row[1] and str(row[1]).strip() else (str(row[0]) if row[0] else "")
                if not c_num and row[2]:
                    c_num = str(row[2]).strip()
        except Exception:
            pass

    rec = ProjectMember(
        company_name=payload.get("companyName") or payload.get("company_name") or "Nexus",
        po_no=(payload.get("poNo") or payload.get("po_no") or "").strip() or None,
        site_id=(payload.get("siteId") or payload.get("site_id") or "").strip() or None,
        employee_id=emp_id or None,
        employee_name=emp_name,
        designation=(payload.get("designation") or "Supervisor").strip(),
        contact_number=c_num or None,
        status=payload.get("status") or "Active"
    )
    db.add(rec)
    db.commit()
    db.refresh(rec)
    return {
        "success": True,
        "data": {
            "id": rec.member_id,
            "poNo": rec.po_no or "",
            "siteId": rec.site_id or "",
            "employeeId": rec.employee_id or "",
            "name": rec.employee_name or "",
            "employeeName": rec.employee_name or "",
            "designation": rec.designation or "Supervisor",
            "contact": rec.contact_number or "",
            "contactNumber": rec.contact_number or "",
            "status": rec.status or "Active"
        }
    }


@router.put("/dpr/members/{member_id}", summary="Update Member in members table in Project DB")
def update_dpr_member(
    member_id: int,
    payload: dict,
    db: Session = Depends(get_project_db)
):
    from app.models.commercial_project import ProjectMember
    rec = db.query(ProjectMember).filter(ProjectMember.member_id == member_id).first()
    if not rec:
        raise HTTPException(status_code=404, detail="Member not found")

    new_status = payload.get("status")
    if new_status and str(new_status).strip().lower() in ("inactive", "in-active", "deactivated"):
        # Deactivated member must be removed from table and UI
        db.delete(rec)
        db.commit()
        return {"success": True, "deactivated": True, "deletedId": member_id}

    if "name" in payload or "employeeName" in payload or "employee_name" in payload:
        rec.employee_name = (payload.get("name") or payload.get("employeeName") or payload.get("employee_name") or "").strip()
    if "designation" in payload and payload["designation"] is not None:
        rec.designation = str(payload["designation"]).strip()
    if "contact" in payload or "contactNumber" in payload or "contact_number" in payload:
        rec.contact_number = (payload.get("contact") or payload.get("contactNumber") or payload.get("contact_number") or "").strip()
    if "poNo" in payload or "po_no" in payload:
        rec.po_no = payload.get("poNo") or payload.get("po_no")
    if "siteId" in payload or "site_id" in payload:
        rec.site_id = payload.get("siteId") or payload.get("site_id")
    if new_status:
        rec.status = new_status

    db.commit()
    db.refresh(rec)
    return {
        "success": True,
        "data": {
            "id": rec.member_id,
            "name": rec.employee_name or "",
            "designation": rec.designation or "",
            "contact": rec.contact_number or "",
            "status": rec.status or "Active"
        }
    }


@router.delete("/dpr/members/{member_id}", summary="Deactivate/Remove Member from members table in Project DB")
def delete_dpr_member(
    member_id: int,
    db: Session = Depends(get_project_db)
):
    from app.models.commercial_project import ProjectMember
    rec = db.query(ProjectMember).filter(ProjectMember.member_id == member_id).first()
    if not rec:
        raise HTTPException(status_code=404, detail="Member not found")
    db.delete(rec)
    db.commit()
    return {"success": True, "deletedId": member_id}


@router.post("/dpr/members/deactivate", summary="Bulk deactivate and remove Members from members table in Project DB")
def deactivate_dpr_members(
    payload: dict,
    db: Session = Depends(get_project_db)
):
    from app.models.commercial_project import ProjectMember
    ids = payload.get("memberIds") or payload.get("ids") or []
    deleted = []
    for raw_id in ids:
        try:
            mid = int(str(raw_id).replace("mem-", ""))
            rec = db.query(ProjectMember).filter(ProjectMember.member_id == mid).first()
            if rec:
                db.delete(rec)
                deleted.append(mid)
        except Exception:
            pass
    db.commit()
    return {"success": True, "deletedIds": deleted}


# --------------------------------------------------------------------------
# PROJECT TASK ASSIGNMENT ENDPOINTS (`task` table in Project DB)
# --------------------------------------------------------------------------

def _parse_task_date(raw_val):
    from datetime import date as _date, datetime as _datetime
    if not raw_val:
        return None
    if isinstance(raw_val, _date) and not isinstance(raw_val, _datetime):
        return raw_val
    if isinstance(raw_val, _datetime):
        return raw_val.date()
    s = str(raw_val).strip()
    if not s:
        return None
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%Y/%m/%d"):
        try:
            return _datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _parse_bool_flag(raw_val) -> bool:
    if isinstance(raw_val, bool):
        return raw_val
    if isinstance(raw_val, (int, float)):
        return bool(raw_val)
    if isinstance(raw_val, str):
        return raw_val.strip().lower() in ("true", "1", "yes", "y", "on")
    return False


@router.get("/dpr/tasks", summary="List Task Assignments from task table in Project DB")
def list_dpr_tasks(
    po_no: Optional[str] = Query(None),
    site_id: Optional[str] = Query(None),
    db: Session = Depends(get_project_db),
):
    from app.models.commercial_project import ProjectTask
    q = db.query(ProjectTask)
    if po_no and po_no.strip():
        q = q.filter(ProjectTask.po_no == po_no.strip())
    if site_id and site_id.strip():
        q = q.filter(ProjectTask.site_id == site_id.strip())
    rows = q.order_by(ProjectTask.id.desc()).all()
    data = [
        {
            "id": r.id,
            "taskName": r.task_name or "",
            "activityDate": r.activity_date.isoformat() if r.activity_date else None,
            "siteVisitRequired": bool(r.site_visit_required),
            "ePtw": bool(r.e_ptw),
            "hPtw": bool(r.h_ptw),
            "mPtw": bool(r.m_ptw),
            "ePtwId": r.e_ptw_id,
            "hPtwId": r.h_ptw_id,
            "mPtwId": r.m_ptw_id,
            "eptwName": r.eptw_name,
            "hptwName": r.hptw_name,
            "mptwName": r.mptw_name,
            "supervisorName": r.supervisor_name or "",
            "employeeId": r.employee_id or "",
            "poNo": r.po_no or "",
            "siteId": r.site_id or "",
        }
        for r in rows
    ]
    return {"success": True, "count": len(data), "data": data}


@router.post("/dpr/tasks", summary="Create Task Assignment(s) in task table of Project DB")
def create_dpr_tasks(
    payload: dict,
    db: Session = Depends(get_project_db),
    master_db: Session = Depends(get_db),
):
    from sqlalchemy import text
    from app.models.commercial_project import ProjectTask

    task_name = str(payload.get("taskName") or payload.get("task_name") or "").strip()
    if not task_name:
        raise HTTPException(status_code=400, detail="task_name is required")

    raw_date = payload.get("activityDate") or payload.get("activity_date") or payload.get("taskDate") or payload.get("task_date")
    activity_date = _parse_task_date(raw_date)

    is_project_complete = task_name.lower() == "project to be complete"
    site_visit_required = False if is_project_complete else _parse_bool_flag(
        payload.get("siteVisitRequired") if "siteVisitRequired" in payload else payload.get("site_visit_required", False)
    )

    e_ptw = _parse_bool_flag(payload.get("ePtw") if "ePtw" in payload else payload.get("e_ptw", False)) if is_project_complete else False
    h_ptw = _parse_bool_flag(payload.get("hPtw") if "hPtw" in payload else payload.get("h_ptw", False)) if is_project_complete else False
    m_ptw = _parse_bool_flag(payload.get("mPtw") if "mPtw" in payload else payload.get("m_ptw", False)) if is_project_complete else False

    e_ptw_id = str(payload.get("ePtwId") or payload.get("e_ptw_id") or "").strip() or None if e_ptw else None
    h_ptw_id = str(payload.get("hPtwId") or payload.get("h_ptw_id") or "").strip() or None if h_ptw else None
    m_ptw_id = str(payload.get("mPtwId") or payload.get("m_ptw_id") or "").strip() or None if m_ptw else None

    eptw_name = str(payload.get("eptwName") or payload.get("eptw_name") or payload.get("ePtwName") or "").strip() or None if e_ptw else None
    hptw_name = str(payload.get("hptwName") or payload.get("hptw_name") or payload.get("hPtwName") or "").strip() or None if h_ptw else None
    mptw_name = str(payload.get("mptwName") or payload.get("mptw_name") or payload.get("mPtwName") or "").strip() or None if m_ptw else None

    po_no = str(payload.get("poNo") or payload.get("po_no") or "").strip() or None
    site_id = str(payload.get("siteId") or payload.get("site_id") or "").strip() or None

    members_input = payload.get("members") or []
    if not members_input:
        sup = str(payload.get("supervisorName") or payload.get("supervisor_name") or "").strip()
        if sup:
            members_input = [{"name": sup, "employeeId": payload.get("employeeId") or payload.get("employee_id") or ""}]

    if not members_input:
        raise HTTPException(status_code=400, detail="At least one assigned member (supervisor_name) is required")

    # Build lookup from company_employee_details in Master DB (employee_name -> employee_code / employee_id)
    emp_id_by_name = {}
    try:
        emp_rows = master_db.execute(
            text("SELECT employee_id, employee_code, employee_name FROM company_employee_details")
        ).fetchall()
        for er in emp_rows:
            if er[2]:
                emp_code = str(er[1]).strip() if er[1] and str(er[1]).strip() else str(er[0])
                emp_id_by_name[str(er[2]).strip().lower()] = emp_code
    except Exception:
        pass

    created_rows = []
    for m in members_input:
        if isinstance(m, str):
            sup_name = m.strip()
            fallback_emp_id = ""
        else:
            sup_name = str(m.get("name") or m.get("employeeName") or m.get("supervisor_name") or "").strip()
            fallback_emp_id = str(m.get("employeeId") or m.get("employee_id") or "").strip()

        if not sup_name:
            continue

        resolved_emp_id = emp_id_by_name.get(sup_name.lower()) or fallback_emp_id or None

        rec = ProjectTask(
            task_name=task_name,
            task_type="To Be Raise" if (e_ptw or h_ptw or m_ptw or is_project_complete) else None,
            activity_date=activity_date,
            site_visit_required=site_visit_required,
            e_ptw=e_ptw,
            h_ptw=h_ptw,
            m_ptw=m_ptw,
            e_ptw_id=e_ptw_id,
            h_ptw_id=h_ptw_id,
            m_ptw_id=m_ptw_id,
            eptw_name=eptw_name,
            hptw_name=hptw_name,
            mptw_name=mptw_name,
            supervisor_name=sup_name,
            employee_id=resolved_emp_id,
            po_no=po_no,
            site_id=site_id,
        )
        db.add(rec)
        created_rows.append(rec)

    db.commit()
    for rec in created_rows:
        db.refresh(rec)

    return {
        "success": True,
        "count": len(created_rows),
        "data": [
            {
                "id": r.id,
                "taskName": r.task_name,
                "taskType": r.task_type,
                "activityDate": r.activity_date.isoformat() if r.activity_date else None,
                "siteVisitRequired": bool(r.site_visit_required),
                "ePtw": bool(r.e_ptw),
                "hPtw": bool(r.h_ptw),
                "mPtw": bool(r.m_ptw),
                "ePtwId": r.e_ptw_id,
                "hPtwId": r.h_ptw_id,
                "mPtwId": r.m_ptw_id,
                "eptwName": r.eptw_name,
                "hptwName": r.hptw_name,
                "mptwName": r.mptw_name,
                "supervisorName": r.supervisor_name,
                "employeeId": r.employee_id,
                "poNo": r.po_no,
                "siteId": r.site_id,
            }
            for r in created_rows
        ],
    }


@router.get("/mis/ptw", summary="List PTW tasks for MIS login from nexus_project.task")
def list_mis_ptw_tasks(
    db: Session = Depends(get_project_db),
):
    from sqlalchemy import or_
    from app.models.commercial_project import ProjectTask, TelecomProject

    rows = (
        db.query(ProjectTask)
        .filter(
            or_(
                ProjectTask.e_ptw.is_(True),
                ProjectTask.h_ptw.is_(True),
                ProjectTask.m_ptw.is_(True),
            )
        )
        .order_by(ProjectTask.id.desc())
        .all()
    )

    # Build lookup from telecom_project for site_name, project_type, sub_project_type
    proj_by_pair = {}
    proj_by_site = {}
    proj_by_po = {}
    try:
        po_set = {str(r.po_no).strip() for r in rows if r.po_no and str(r.po_no).strip()}
        site_set = {str(r.site_id).strip() for r in rows if r.site_id and str(r.site_id).strip()}
        if po_set or site_set:
            q_proj = db.query(TelecomProject)
            conds = []
            if po_set:
                conds.append(TelecomProject.po_no.in_(list(po_set)))
            if site_set:
                conds.append(TelecomProject.site_id.in_(list(site_set)))
            for p in q_proj.filter(or_(*conds)).all():
                p_po = str(p.po_no or "").strip().lower()
                p_site = str(p.site_id or "").strip().lower()
                info = {
                    "siteName": p.site_name or "",
                    "projectType": p.project_type or "",
                    "subProjectType": p.sub_project_type or "",
                    "projectId": p.project_id or "",
                    "projectStatus": str(p.project_status or "").strip(),
                }
                if p_po and p_site:
                    proj_by_pair[(p_po, p_site)] = info
                if p_site and p_site not in proj_by_site:
                    proj_by_site[p_site] = info
                if p_po and p_po not in proj_by_po:
                    proj_by_po[p_po] = info
    except Exception:
        pass

    from datetime import datetime as _dt, timezone as _tz, timedelta as _td
    ist_tz = _tz(_td(hours=5, minutes=30))
    now_ist = _dt.now(ist_tz)

    data = []
    dirty_commit = False
    for r in rows:
        r_po = str(r.po_no or "").strip()
        r_site = str(r.site_id or "").strip()
        pinfo = (
            proj_by_pair.get((r_po.lower(), r_site.lower()))
            or proj_by_site.get(r_site.lower())
            or proj_by_po.get(r_po.lower())
            or {}
        )
        date_str = r.activity_date.strftime("%d-%m-%Y") if r.activity_date else ""
        is_proj_completed = str(pinfo.get("projectStatus") or "").strip().lower() == "completed"

        # Determine timestamp when PTW was assigned (stored in updated_at UTC -> IST)
        ts_raw = r.updated_at or r.created_at
        if ts_raw is not None:
            if ts_raw.tzinfo is None:
                assigned_ist = ts_raw.replace(tzinfo=_tz.utc).astimezone(ist_tz)
            else:
                assigned_ist = ts_raw.astimezone(ist_tz)
        elif r.activity_date is not None:
            assigned_ist = _dt(r.activity_date.year, r.activity_date.month, r.activity_date.day, 9, 0, tzinfo=ist_tz)
        else:
            assigned_ist = now_ist

        # 6:00 PM IST cutoff for the day PTW was assigned (if assigned at/after 6 PM, cutoff is next day 6 PM)
        cutoff_ist = assigned_ist.replace(hour=18, minute=0, second=0, microsecond=0)
        if assigned_ist >= cutoff_ist:
            cutoff_ist = cutoff_ist + _td(days=1)

        ptw_specs = [
            ("e", "E-PTW", bool(r.e_ptw), r.e_ptw_id, r.eptw_name),
            ("h", "H-PTW", bool(r.h_ptw), r.h_ptw_id, r.hptw_name),
            ("m", "M-PTW", bool(r.m_ptw), r.m_ptw_id, r.mptw_name),
        ]
        row_task_types = []
        for ptw_key, ptw_label, enabled, ptw_id_val, ptw_name_val in ptw_specs:
            if not enabled:
                continue
            clean_ptw_id = str(ptw_id_val or "").strip()
            clean_name = str(ptw_name_val or "").strip() or str(r.supervisor_name or "").strip()

            if is_proj_completed:
                ptw_task_label = "Document To Be Upload"
            elif not clean_ptw_id:
                ptw_task_label = "To Be Raise"
            elif now_ist >= cutoff_ist:
                ptw_task_label = "To Be Cancel"
            else:
                # PTW No assigned and before 6 PM cutoff (not yet Completed) -> row leaves the MIS PTW table
                continue

            row_task_types.append(ptw_task_label)
            data.append({
                "id": f"{r.id}-{ptw_key}",
                "taskId": r.id,
                "ptwKey": ptw_key,
                "date": date_str,
                "siteName": pinfo.get("siteName") or "",
                "siteId": r_site,
                "poNo": r_po,
                "projectType": pinfo.get("projectType") or "",
                "subProjectType": pinfo.get("subProjectType") or "",
                "ptwType": ptw_label,
                "ptwNumber": clean_ptw_id,
                "ptwStatus": "Issued" if clean_ptw_id else "Pending",
                "task": ptw_task_label,
                "taskType": ptw_task_label,
                "supervisor": clean_name,
            })

        # Persist resolved task_type on `nexus_project.task`
        if is_proj_completed:
            target_task_type = "Document To Be Upload"
        elif "To Be Cancel" in row_task_types:
            target_task_type = "To Be Cancel"
        elif "To Be Raise" in row_task_types:
            target_task_type = "To Be Raise"
        else:
            target_task_type = None
        if getattr(r, "task_type", None) != target_task_type:
            r.task_type = target_task_type
            dirty_commit = True

    if dirty_commit:
        try:
            db.commit()
        except Exception:
            db.rollback()

    return {"success": True, "count": len(data), "data": data}


@router.patch("/mis/ptw/{task_id}", summary="Update PTW ID on task table from MIS PTW page")
@router.post("/mis/ptw/{task_id}", summary="Update PTW ID on task table from MIS PTW page (POST alias)", include_in_schema=False)
def update_mis_ptw_id(
    task_id: int,
    payload: dict,
    db: Session = Depends(get_project_db),
):
    from datetime import datetime as _dt, timezone as _tz
    from app.models.commercial_project import ProjectTask

    rec = db.query(ProjectTask).filter(ProjectTask.id == task_id).first()
    if not rec:
        raise HTTPException(status_code=404, detail=f"Task {task_id} not found")

    raw_key = str(payload.get("ptwKey") or payload.get("ptw_key") or payload.get("ptwType") or payload.get("ptw_type") or "").strip().lower()
    raw_id = payload.get("ptwId") if "ptwId" in payload else (payload.get("ptw_id") if "ptw_id" in payload else payload.get("ptwNumber", ""))
    clean_id = str(raw_id or "").strip() or None

    if raw_key in ("e", "e-ptw", "eptw"):
        rec.e_ptw_id = clean_id
        ptw_key, ptw_type = "e", "E-PTW"
    elif raw_key in ("h", "h-ptw", "hptw"):
        rec.h_ptw_id = clean_id
        ptw_key, ptw_type = "h", "H-PTW"
    elif raw_key in ("m", "m-ptw", "mptw"):
        rec.m_ptw_id = clean_id
        ptw_key, ptw_type = "m", "M-PTW"
    else:
        raise HTTPException(status_code=400, detail="Valid ptwType/ptwKey (E-PTW, H-PTW, or M-PTW) is required")

    rec.updated_at = _dt.now(_tz.utc).replace(tzinfo=None)
    # Keep task_type in sync when PTW ID is saved/cleared
    has_pending_ptw = (
        (bool(rec.e_ptw) and not str(rec.e_ptw_id or "").strip())
        or (bool(rec.h_ptw) and not str(rec.h_ptw_id or "").strip())
        or (bool(rec.m_ptw) and not str(rec.m_ptw_id or "").strip())
    )
    if str(getattr(rec, "task_type", "") or "").strip().lower() != "document to be upload":
        rec.task_type = "To Be Raise" if has_pending_ptw else None
    db.commit()
    db.refresh(rec)

    return {
        "success": True,
        "taskId": rec.id,
        "ptwKey": ptw_key,
        "ptwType": ptw_type,
        "ptwNumber": clean_id or "",
        "ptwStatus": "Issued" if clean_id else "Pending",
        "taskType": rec.task_type or "",
    }


# --------------------------------------------------------------------------
# SURVEY DETAILS ENDPOINTS (indus_customer_project_type_supply / indus_customer_survey in Master DB)
# --------------------------------------------------------------------------

def _ensure_project_survey_reports_table(db: Session):
    from sqlalchemy import text
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS project_survey_reports (
            id SERIAL PRIMARY KEY,
            project_id BIGINT,
            po_no VARCHAR(100),
            site_id VARCHAR(100),
            sub_project_type VARCHAR(150),
            description TEXT,
            observation TEXT,
            remarks TEXT,
            photo_data TEXT,
            photo_name VARCHAR(255),
            created_at TIMESTAMPTZ DEFAULT NOW()
        )
    """))
    db.commit()


def _resolve_survey_customer_scope(master_db: Session, raw_cust: str, pno: str):
    """Resolve authoritative (customer_id, customer_name) using Master Customer + PO prefix fallback."""
    from sqlalchemy import text
    from app.core.customer_scope import resolve_customer_scope

    resolved_cid, resolved_cname = (None, None)
    clean_cust = (raw_cust or "").strip()
    if clean_cust:
        try:
            resolved_cid, resolved_cname = resolve_customer_scope(
                master_db, customer_name=clean_cust, require_customer=False
            )
        except Exception:
            resolved_cid, resolved_cname = None, clean_cust

    if resolved_cid is None and pno:
        try:
            pref_rows = master_db.execute(text("""
                SELECT customer_id, TRIM(customer_name), TRIM(po_stating_3_digits)
                FROM customer
                WHERE COALESCE(TRIM(po_stating_3_digits), '') <> ''
            """)).fetchall()
            po_clean = pno.replace(" ", "")
            for cid_r, cname_r, pref_r in sorted(pref_rows, key=lambda x: len(str(x[2] or "")), reverse=True):
                if pref_r and po_clean.startswith(str(pref_r)):
                    resolved_cid, resolved_cname = int(cid_r), str(cname_r)
                    break
        except Exception:
            pass
    return resolved_cid, (resolved_cname or clean_cust or None)


def _normalize_survey_photo_src(raw_val) -> str:
    import base64
    if raw_val is None:
        return ""
    if isinstance(raw_val, (bytes, bytearray, memoryview)):
        raw_str = base64.b64encode(bytes(raw_val)).decode("ascii")
    else:
        raw_str = str(raw_val).strip()
    if not raw_str:
        return ""
    if raw_str.startswith("data:image/"):
        return raw_str
    if raw_str.startswith(("http://", "https://", "/")):
        return raw_str
    if raw_str.startswith("/9j/"):
        return f"data:image/jpeg;base64,{raw_str}"
    if raw_str.startswith("iVBOR"):
        return f"data:image/png;base64,{raw_str}"
    if raw_str.startswith("R0lGOD"):
        return f"data:image/gif;base64,{raw_str}"
    if raw_str.startswith("UklGR"):
        return f"data:image/webp;base64,{raw_str}"
    if len(raw_str) > 64 and not raw_str.lower().endswith((".jpg", ".jpeg", ".png", ".gif", ".webp", ".pdf")):
        return f"data:image/jpeg;base64,{raw_str}"
    return ""


def _norm_survey_sub_pt(val: Optional[str]) -> str:
    import re
    return re.sub(r"[^a-z0-9]", "", str(val or "").strip().lower())


@router.get("/dpr/survey", summary="List Survey Details from unified Master table strictly isolated per customer, sub-project type, and site")
def list_dpr_survey(
    project_id: Optional[str] = Query(None),
    po_no: Optional[str] = Query(None),
    site_id: Optional[str] = Query(None),
    sub_project_type: Optional[str] = Query(None),
    db: Session = Depends(get_project_db),
    master_db: Session = Depends(get_db),
):
    from sqlalchemy import func, or_, and_
    from app.core.customer_scope import apply_customer_filter
    from app.models.indus_project import IndusCustomerProjectTypeSupply

    proj = _find_telecom_project(db, project_id=project_id, po_no=po_no, site_id=site_id)

    pid = proj.project_id if proj else None
    pno = (proj.po_no if proj else (po_no or "")).strip()
    sid = (proj.site_id if proj else (site_id or "")).strip()
    sname = (proj.site_name if proj and proj.site_name else "").strip()
    resolved_sub_pt = (
        (proj.sub_project_type if proj and proj.sub_project_type else "")
        or (sub_project_type or "")
    ).strip()

    if pid is None and not (pno and sid):
        return {"success": True, "count": 0, "data": []}

    raw_cust = (proj.customer_name if proj and proj.customer_name else "").strip()
    resolved_cid, resolved_cname = _resolve_survey_customer_scope(master_db, raw_cust, pno)

    def _fetch_site_rows():
        q = master_db.query(IndusCustomerProjectTypeSupply)
        if pid is not None and pno and sid:
            q = q.filter(
                or_(
                    IndusCustomerProjectTypeSupply.project_id == pid,
                    and_(
                        IndusCustomerProjectTypeSupply.po_no == pno,
                        IndusCustomerProjectTypeSupply.site_id == sid,
                    ),
                )
            )
        elif pid is not None:
            q = q.filter(IndusCustomerProjectTypeSupply.project_id == pid)
        else:
            q = q.filter(
                IndusCustomerProjectTypeSupply.po_no == pno,
                IndusCustomerProjectTypeSupply.site_id == sid,
            )
        if resolved_cid is not None:
            q = q.filter(
                or_(
                    IndusCustomerProjectTypeSupply.customer_id == resolved_cid,
                    IndusCustomerProjectTypeSupply.customer_id.is_(None),
                )
            )
        return q.order_by(IndusCustomerProjectTypeSupply.sub_project_type_detail_id.asc()).all()

    site_rows = _fetch_site_rows()

    # Sync master template descriptions (site_id IS NULL) from Customer -> Projects -> Survey Report
    # into site-scoped rows in the SAME table (`indus_customer_project_type_supply`),
    # strictly isolated by (customer_id/customer_name AND normalized sub_project_type).
    sub_norm = _norm_survey_sub_pt(resolved_sub_pt)
    if (resolved_cid is not None or resolved_cname) and sub_norm:
        try:
            mq = master_db.query(IndusCustomerProjectTypeSupply).filter(
                IndusCustomerProjectTypeSupply.project_id.is_(None),
                IndusCustomerProjectTypeSupply.po_no.is_(None),
                IndusCustomerProjectTypeSupply.site_id.is_(None),
            )
            mq = apply_customer_filter(
                mq,
                IndusCustomerProjectTypeSupply,
                master_db,
                customer_id=resolved_cid,
                customer_name=resolved_cname,
            )
            mq = mq.filter(
                func.regexp_replace(
                    func.lower(func.coalesce(IndusCustomerProjectTypeSupply.sub_project_type, "")),
                    "[^a-z0-9]",
                    "",
                    "g",
                ) == sub_norm
            ).order_by(IndusCustomerProjectTypeSupply.sub_project_type_detail_id.asc())
            template_items = mq.all()

            existing_descs = {str(r.description or "").strip().lower() for r in site_rows if r.description}
            inserted_any = False
            for mi in template_items:
                m_desc = str(mi.description or "").strip()
                if not m_desc or m_desc.lower() in existing_descs:
                    continue
                master_db.add(IndusCustomerProjectTypeSupply(
                    customer_id=resolved_cid,
                    company_name="Nexus",
                    customer_name=resolved_cname,
                    sub_project_type=resolved_sub_pt,
                    project_id=pid,
                    po_no=pno or None,
                    site_id=sid or None,
                    site_name=sname or None,
                    description=m_desc,
                    observation=str(mi.observation or "").strip(),
                    remarks=str(mi.remarks or "").strip(),
                ))
                existing_descs.add(m_desc.lower())
                inserted_any = True
            if inserted_any:
                master_db.commit()
                site_rows = _fetch_site_rows()
        except Exception as sync_err:
            master_db.rollback()
            print(f"[DPR Survey] Master template sync skipped: {sync_err}")

    # Check DPR table (`start_photo` / `end_photo`) once for this PO/Site as fallback photo source
    dpr_fallback_photo = ""
    if pno or sid:
        try:
            from app.models.commercial_project import DprRecord
            dq = db.query(DprRecord)
            if pno:
                dq = dq.filter(DprRecord.po_no == pno)
            if sid:
                dq = dq.filter(DprRecord.site_id == sid)
            for drec in dq.order_by(DprRecord.activity_tracking_id.desc()).limit(10).all():
                cand = _normalize_survey_photo_src(drec.start_photo) or _normalize_survey_photo_src(drec.end_photo)
                if cand:
                    dpr_fallback_photo = cand
                    break
        except Exception:
            pass

    data = []
    for r in site_rows:
        row_photo = _normalize_survey_photo_src(r.photo_data) or dpr_fallback_photo
        data.append({
            "id": r.sub_project_type_detail_id,
            "subProjectType": r.sub_project_type or "",
            "description": r.description or "",
            "observation": r.observation or "",
            "remarks": r.remarks or "",
            "hasPhoto": bool(row_photo),
            "photoData": row_photo,
            "photoName": r.photo_name or ""
        })
    return {"success": True, "count": len(data), "data": data}


@router.get("/dpr/survey/{item_id}/photo", summary="Get Survey Photo from unified Master DB table")
def get_dpr_survey_photo(
    item_id: int,
    po_no: Optional[str] = Query(None),
    site_id: Optional[str] = Query(None),
    master_db: Session = Depends(get_db),
    project_db: Session = Depends(get_project_db)
):
    import base64
    from app.models.indus_project import IndusCustomerProjectTypeSupply

    def _normalize_image_src(raw_val) -> str:
        if raw_val is None:
            return ""
        if isinstance(raw_val, (bytes, bytearray, memoryview)):
            raw_str = base64.b64encode(bytes(raw_val)).decode("ascii")
        else:
            raw_str = str(raw_val).strip()
        if not raw_str:
            return ""
        if raw_str.startswith("data:image/"):
            return raw_str
        if raw_str.startswith(("http://", "https://", "/")):
            return raw_str
        if raw_str.startswith("/9j/"):
            return f"data:image/jpeg;base64,{raw_str}"
        if raw_str.startswith("iVBOR"):
            return f"data:image/png;base64,{raw_str}"
        if raw_str.startswith("R0lGOD"):
            return f"data:image/gif;base64,{raw_str}"
        if raw_str.startswith("UklGR"):
            return f"data:image/webp;base64,{raw_str}"
        if len(raw_str) > 64 and not raw_str.lower().endswith((".jpg", ".jpeg", ".png", ".gif", ".webp", ".pdf")):
            return f"data:image/jpeg;base64,{raw_str}"
        return ""

    photo_src = ""
    photo_name = f"survey_photo_{item_id}.png"

    rec = master_db.query(IndusCustomerProjectTypeSupply).filter(
        IndusCustomerProjectTypeSupply.sub_project_type_detail_id == item_id
    ).first()
    if rec:
        if rec.photo_name:
            photo_name = rec.photo_name
        photo_src = _normalize_image_src(rec.photo_data)

    # Fallback: check project_db dpr start_photo / end_photo for this PO/Site
    if not photo_src and (po_no or site_id):
        try:
            from app.models.commercial_project import DprRecord
            dq = project_db.query(DprRecord)
            if po_no and po_no.strip():
                dq = dq.filter(DprRecord.po_no == po_no.strip())
            if site_id and site_id.strip():
                dq = dq.filter(DprRecord.site_id == site_id.strip())
            for drec in dq.order_by(DprRecord.activity_tracking_id.desc()).limit(10).all():
                cand = _normalize_image_src(drec.start_photo) or _normalize_image_src(drec.end_photo)
                if cand:
                    photo_src = cand
                    break
        except Exception:
            pass

    if not rec and not photo_src:
        raise HTTPException(status_code=404, detail="Survey item not found")

    return {
        "success": True,
        "id": item_id,
        "hasPhoto": bool(photo_src),
        "photoData": photo_src,
        "photoName": photo_name
    }


@router.post("/dpr/survey", summary="Create Survey Detail in unified Master table (site-scoped + customer template)")
def create_dpr_survey(
    payload: dict,
    db: Session = Depends(get_project_db),
    master_db: Session = Depends(get_db),
):
    from sqlalchemy import func
    from app.core.customer_scope import apply_customer_filter
    from app.models.indus_project import IndusCustomerProjectTypeSupply

    proj = _find_telecom_project(
        db,
        project_id=payload.get("projectId") or payload.get("project_id"),
        po_no=payload.get("poNo") or payload.get("po_no"),
        site_id=payload.get("siteId") or payload.get("site_id"),
    )
    pid = proj.project_id if proj else None
    pno = (proj.po_no if proj else (payload.get("poNo") or payload.get("po_no") or "")).strip()
    sid = (proj.site_id if proj else (payload.get("siteId") or payload.get("site_id") or "")).strip()
    sname = (proj.site_name if proj and proj.site_name else (payload.get("siteName") or payload.get("site_name") or "")).strip()
    sub_pt = (
        (proj.sub_project_type if proj and proj.sub_project_type else "")
        or (payload.get("subProjectType") or payload.get("sub_project_type") or "")
    ).strip() or "Civil"
    desc = (payload.get("description") or "").strip()
    obs = (payload.get("observation") or "").strip()
    rem = (payload.get("remarks") or "").strip()
    photo_data = payload.get("photoData") or payload.get("photo_data") or None
    photo_name = (payload.get("photoName") or payload.get("photo_name") or "").strip() or None

    raw_cust = (proj.customer_name if proj and proj.customer_name else (payload.get("customerName") or payload.get("customer_name") or "")).strip()
    resolved_cid, resolved_cname = _resolve_survey_customer_scope(master_db, raw_cust, pno)

    site_rec = IndusCustomerProjectTypeSupply(
        customer_id=resolved_cid,
        company_name="Nexus",
        customer_name=resolved_cname,
        sub_project_type=sub_pt,
        project_id=pid,
        po_no=pno or None,
        site_id=sid or None,
        site_name=sname or None,
        description=desc,
        observation=obs,
        remarks=rem,
        photo_data=photo_data,
        photo_name=photo_name,
    )
    master_db.add(site_rec)

    # Also ensure a template row (project_id/po_no/site_id IS NULL) exists in the SAME table
    # so Customer -> Projects -> Survey Report displays it for this (customer, sub_project_type).
    sub_norm = _norm_survey_sub_pt(sub_pt)
    if desc and sub_norm and (resolved_cid is not None or resolved_cname):
        try:
            chk_q = master_db.query(IndusCustomerProjectTypeSupply).filter(
                IndusCustomerProjectTypeSupply.project_id.is_(None),
                IndusCustomerProjectTypeSupply.po_no.is_(None),
                IndusCustomerProjectTypeSupply.site_id.is_(None),
            )
            chk_q = apply_customer_filter(
                chk_q,
                IndusCustomerProjectTypeSupply,
                master_db,
                customer_id=resolved_cid,
                customer_name=resolved_cname,
            )
            exists = chk_q.filter(
                func.regexp_replace(
                    func.lower(func.coalesce(IndusCustomerProjectTypeSupply.sub_project_type, "")),
                    "[^a-z0-9]",
                    "",
                    "g",
                ) == sub_norm,
                func.lower(func.trim(func.coalesce(IndusCustomerProjectTypeSupply.description, ""))) == desc.lower(),
            ).first()
            if not exists:
                master_db.add(IndusCustomerProjectTypeSupply(
                    customer_id=resolved_cid,
                    company_name="Nexus",
                    customer_name=resolved_cname,
                    sub_project_type=sub_pt,
                    project_id=None,
                    po_no=None,
                    site_id=None,
                    site_name=None,
                    description=desc,
                    observation="",
                    remarks="",
                ))
        except Exception as sync_err:
            print(f"[DPR Survey] Template upsert skipped: {sync_err}")

    master_db.commit()
    master_db.refresh(site_rec)

    return {
        "success": True,
        "data": {
            "id": site_rec.sub_project_type_detail_id,
            "subProjectType": site_rec.sub_project_type or "",
            "description": site_rec.description or "",
            "observation": site_rec.observation or "",
            "remarks": site_rec.remarks or "",
            "hasPhoto": bool(site_rec.photo_data and str(site_rec.photo_data).strip()),
            "photoName": site_rec.photo_name or ""
        }
    }


@router.put("/dpr/survey/{item_id}", summary="Update Survey Detail in unified Master table")
def update_dpr_survey(
    item_id: int,
    payload: dict,
    master_db: Session = Depends(get_db),
):
    from app.models.indus_project import IndusCustomerProjectTypeSupply

    rec = master_db.query(IndusCustomerProjectTypeSupply).filter(
        IndusCustomerProjectTypeSupply.sub_project_type_detail_id == item_id
    ).first()
    if not rec:
        raise HTTPException(status_code=404, detail="Survey item not found")

    if "description" in payload and payload["description"] is not None:
        rec.description = str(payload["description"]).strip()
    if "observation" in payload and payload["observation"] is not None:
        rec.observation = str(payload["observation"]).strip()
    if "remarks" in payload and payload["remarks"] is not None:
        rec.remarks = str(payload["remarks"]).strip()
    if payload.get("photoData") or payload.get("photo_data"):
        rec.photo_data = payload.get("photoData") or payload.get("photo_data")
    if payload.get("photoName") or payload.get("photo_name"):
        rec.photo_name = str(payload.get("photoName") or payload.get("photo_name")).strip()

    master_db.commit()
    master_db.refresh(rec)
    return {
        "success": True,
        "data": {
            "id": rec.sub_project_type_detail_id,
            "subProjectType": rec.sub_project_type or "",
            "description": rec.description or "",
            "observation": rec.observation or "",
            "remarks": rec.remarks or "",
            "hasPhoto": bool(rec.photo_data and str(rec.photo_data).strip()),
            "photoName": rec.photo_name or ""
        }
    }


@router.delete("/dpr/survey/{item_id}", summary="Delete Survey Detail from unified Master table")
def delete_dpr_survey(
    item_id: int,
    master_db: Session = Depends(get_db),
):
    from app.models.indus_project import IndusCustomerProjectTypeSupply

    rec = master_db.query(IndusCustomerProjectTypeSupply).filter(
        IndusCustomerProjectTypeSupply.sub_project_type_detail_id == item_id
    ).first()
    if not rec:
        raise HTTPException(status_code=404, detail="Survey item not found")
    master_db.delete(rec)
    master_db.commit()
    return {"success": True, "deletedId": item_id}


# --------------------------------------------------------------------------
# POLE MOUNT ENDPOINTS (telecom_project / indus_project in Project DB by project_id & po_no)
# --------------------------------------------------------------------------

def _normalize_pole_mount_sector(raw_val) -> str:
    """Normalize sector strictly to 'A', 'B', 'C', 'D', or ''."""
    if raw_val is None:
        return ""
    s = str(raw_val).strip()
    if not s:
        return ""
    import re
    s = re.sub(r"^sector\s*", "", s, flags=re.IGNORECASE).strip()
    try:
        num = float(s)
        if num.is_integer():
            return {1: "A", 2: "B", 3: "C", 4: "D"}.get(int(num), "")
    except (ValueError, TypeError):
        pass
    up = s.upper()
    return up if up in ("A", "B", "C", "D") else ""


def _normalize_pole_mount_height(raw_val) -> str:
    """Return trimmed height (appending 'm' for bare numbers) or '' if blank. Never defaults to 30m."""
    if raw_val is None:
        return ""
    s = str(raw_val).strip()
    if not s:
        return ""
    if s.lower().endswith("m"):
        return s
    try:
        num = float(s)
        return f"{int(num)}m" if num.is_integer() else f"{s}m"
    except (ValueError, TypeError):
        return s


def _ensure_project_pole_mounts_table(db: Session) -> None:
    from sqlalchemy import text
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS project_pole_mounts (
            id SERIAL PRIMARY KEY,
            project_id INTEGER,
            po_no VARCHAR(100),
            site_id VARCHAR(100),
            mount_type VARCHAR(100) NOT NULL,
            sector VARCHAR(50),
            height VARCHAR(50),
            azimuth VARCHAR(50),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """))
    db.commit()


@router.get("/dpr/pole-mounts", summary="Get Pole Mount details from Project DB")
def list_dpr_pole_mounts(
    project_id: Optional[str] = Query(None),
    po_no: Optional[str] = Query(None),
    site_id: Optional[str] = Query(None),
    db: Session = Depends(get_project_db)
):
    from sqlalchemy import text
    proj = _find_telecom_project(db, project_id=project_id, po_no=po_no, site_id=site_id)
    _ensure_project_pole_mounts_table(db)

    items = []
    if proj:
        pno = (proj.po_no or "").strip()
        sid = (proj.site_id or "").strip()
        if pno and sid:
            rows = db.execute(
                text("""
                    SELECT id, project_id, po_no, site_id, mount_type, sector, height, azimuth
                    FROM project_pole_mounts
                    WHERE project_id = :pid
                       OR (po_no = :pno AND site_id = :sid)
                    ORDER BY id ASC
                """),
                {"pid": proj.project_id, "pno": pno, "sid": sid},
            ).fetchall()
        else:
            rows = db.execute(
                text("""
                    SELECT id, project_id, po_no, site_id, mount_type, sector, height, azimuth
                    FROM project_pole_mounts
                    WHERE project_id = :pid
                    ORDER BY id ASC
                """),
                {"pid": proj.project_id},
            ).fetchall()
        for r in rows:
            items.append({
                "id": f"pm-mount-{r[0]}",
                "mountId": r[0],
                "projectId": r[1] or proj.project_id,
                "poNo": r[2] or proj.po_no or "",
                "siteId": r[3] or proj.site_id or "",
                "mountType": r[4] or "",
                "sector": _normalize_pole_mount_sector(r[5]),
                "height": (r[6] or "").strip(),
                "azimuth": (r[7] or "").strip(),
            })

    if not items and proj and proj.mount_type:
        sec_val = _normalize_pole_mount_sector(proj.sector)
        h_val = (f"{int(proj.height)}m" if float(proj.height).is_integer() else f"{proj.height}m") if proj.height is not None else ""
        az_val = (str(int(proj.azimuth)) if float(proj.azimuth).is_integer() else str(proj.azimuth)) if proj.azimuth is not None else ""

        items.append({
            "id": f"pm-mount-legacy-{proj.project_id}",
            "projectId": proj.project_id,
            "poNo": proj.po_no or "",
            "siteId": proj.site_id or "",
            "mountType": proj.mount_type,
            "sector": sec_val,
            "height": h_val,
            "azimuth": az_val
        })
    return {"success": True, "count": len(items), "data": items}


@router.post("/dpr/pole-mounts", summary="Add Pole Mount entry in Project DB (supports multiple rows per project)")
def save_dpr_pole_mount(
    payload: dict,
    db: Session = Depends(get_project_db)
):
    from decimal import Decimal
    from sqlalchemy import text
    project_id = payload.get("projectId") or payload.get("project_id")
    po_no = payload.get("poNo") or payload.get("po_no")
    site_id = payload.get("siteId") or payload.get("site_id")

    proj = _find_telecom_project(db, project_id=project_id, po_no=po_no, site_id=site_id)
    if not proj:
        from app.models.commercial_project import TelecomProject
        proj = db.query(TelecomProject).order_by(TelecomProject.project_id.asc()).first()
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found in telecom_project table")

    _ensure_project_pole_mounts_table(db)

    mount_type = (payload.get("mountType") or payload.get("mount_type") or "").strip()
    sector_raw = payload.get("sector")
    height_raw = payload.get("height")
    azimuth_raw = payload.get("azimuth")

    sec_str = _normalize_pole_mount_sector(sector_raw)
    h_str = _normalize_pole_mount_height(height_raw)
    az_str = str(azimuth_raw).strip() if azimuth_raw is not None else ""

    sec_num_map = {"A": 1, "B": 2, "C": 3, "D": 4}
    sec_num = sec_num_map.get(sec_str)
    h_num = _parse_num_val(h_str, None) if h_str else None
    az_num = _parse_num_val(az_str, None) if az_str else None

    # Preserve any legacy single pole mount on telecom_project before appending new rows
    existing_cnt = db.execute(
        text("""
            SELECT COUNT(*) FROM project_pole_mounts
            WHERE project_id = :pid OR (po_no = :pno AND site_id = :sid)
        """),
        {"pid": proj.project_id, "pno": proj.po_no or "", "sid": proj.site_id or ""},
    ).scalar() or 0
    if existing_cnt == 0 and proj.mount_type:
        leg_sec = _normalize_pole_mount_sector(proj.sector)
        leg_h = (f"{int(proj.height)}m" if float(proj.height).is_integer() else f"{proj.height}m") if proj.height is not None else ""
        leg_az = (str(int(proj.azimuth)) if float(proj.azimuth).is_integer() else str(proj.azimuth)) if proj.azimuth is not None else ""
        db.execute(
            text("""
                INSERT INTO project_pole_mounts (project_id, po_no, site_id, mount_type, sector, height, azimuth)
                VALUES (:pid, :pno, :sid, :mtype, :sec, :h, :az)
            """),
            {
                "pid": proj.project_id,
                "pno": proj.po_no or "",
                "sid": proj.site_id or "",
                "mtype": proj.mount_type,
                "sec": leg_sec,
                "h": leg_h,
                "az": leg_az,
            },
        )

    new_id = db.execute(
        text("""
            INSERT INTO project_pole_mounts (project_id, po_no, site_id, mount_type, sector, height, azimuth)
            VALUES (:pid, :pno, :sid, :mtype, :sec, :h, :az)
            RETURNING id
        """),
        {
            "pid": proj.project_id,
            "pno": proj.po_no or "",
            "sid": proj.site_id or "",
            "mtype": mount_type,
            "sec": sec_str,
            "h": h_str,
            "az": az_str,
        },
    ).scalar()

    proj.pole_mounts = True
    proj.mount_type = mount_type
    proj.sector = Decimal(str(sec_num)) if sec_num is not None else None
    proj.height = Decimal(str(h_num)) if h_num is not None else None
    proj.azimuth = Decimal(str(az_num)) if az_num is not None else None

    db.commit()
    db.refresh(proj)

    return {
        "success": True,
        "data": {
            "id": f"pm-mount-{new_id}",
            "mountId": new_id,
            "projectId": proj.project_id,
            "poNo": proj.po_no or "",
            "siteId": proj.site_id or "",
            "mountType": mount_type,
            "sector": sec_str,
            "height": h_str,
            "azimuth": az_str
        }
    }


@router.delete("/dpr/pole-mounts", summary="Delete Pole Mount details from Project DB")
def delete_dpr_pole_mount(
    project_id: Optional[str] = Query(None),
    po_no: Optional[str] = Query(None),
    site_id: Optional[str] = Query(None),
    mount_id: Optional[int] = Query(None),
    db: Session = Depends(get_project_db)
):
    from sqlalchemy import text
    proj = _find_telecom_project(db, project_id=project_id, po_no=po_no, site_id=site_id)
    _ensure_project_pole_mounts_table(db)

    if mount_id is not None:
        db.execute(text("DELETE FROM project_pole_mounts WHERE id = :mid"), {"mid": mount_id})
        db.commit()
    elif proj:
        db.execute(
            text("DELETE FROM project_pole_mounts WHERE project_id = :pid OR (po_no = :pno AND site_id = :sid)"),
            {"pid": proj.project_id, "pno": proj.po_no or "", "sid": proj.site_id or ""},
        )
        proj.mount_type = None
        proj.sector = None
        proj.height = None
        proj.azimuth = None
        db.commit()
    return {"success": True}


# --------------------------------------------------------------------------
# CIVIL WORKS ENDPOINTS (telecom_project / indus_project in Project DB by project_id & po_no)
# --------------------------------------------------------------------------

def _ensure_project_civil_works_table(db: Session) -> None:
    from sqlalchemy import text
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS project_civil_works (
            id SERIAL PRIMARY KEY,
            project_id INTEGER,
            po_no VARCHAR(100),
            site_id VARCHAR(100),
            drawing_name VARCHAR(255) NOT NULL,
            file_name VARCHAR(255),
            drawing_documents TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """))
    db.commit()


@router.get("/dpr/civil-works", summary="Get Civil Works details from Project DB (supports multiple rows)")
def list_dpr_civil_works(
    project_id: Optional[str] = Query(None),
    po_no: Optional[str] = Query(None),
    site_id: Optional[str] = Query(None),
    db: Session = Depends(get_project_db)
):
    from sqlalchemy import text
    proj = _find_telecom_project(db, project_id=project_id, po_no=po_no, site_id=site_id)
    _ensure_project_civil_works_table(db)

    items = []
    if proj:
        pno = (proj.po_no or "").strip()
        sid = (proj.site_id or "").strip()
        if pno and sid:
            rows = db.execute(
                text("""
                    SELECT id, project_id, po_no, site_id, drawing_name, file_name,
                           (drawing_documents IS NOT NULL AND drawing_documents <> '') AS has_doc
                    FROM project_civil_works
                    WHERE project_id = :pid
                       OR (po_no = :pno AND site_id = :sid)
                    ORDER BY id ASC
                """),
                {"pid": proj.project_id, "pno": pno, "sid": sid},
            ).fetchall()
        else:
            rows = db.execute(
                text("""
                    SELECT id, project_id, po_no, site_id, drawing_name, file_name,
                           (drawing_documents IS NOT NULL AND drawing_documents <> '') AS has_doc
                    FROM project_civil_works
                    WHERE project_id = :pid
                    ORDER BY id ASC
                """),
                {"pid": proj.project_id},
            ).fetchall()
        for r in rows:
            dname = r[4] or ""
            items.append({
                "id": f"pm-cw-{r[0]}",
                "civilWorkId": r[0],
                "projectId": r[1] or proj.project_id,
                "poNo": r[2] or proj.po_no or "",
                "siteId": r[3] or proj.site_id or "",
                "drawingName": dname,
                "fileName": r[5] or f"{dname.replace(' ', '_')}.pdf",
                "hasDocument": bool(r[6]),
            })

    if not items and proj and proj.drawing_name:
        items.append({
            "id": f"pm-cw-legacy-{proj.project_id}",
            "projectId": proj.project_id,
            "poNo": proj.po_no or "",
            "siteId": proj.site_id or "",
            "drawingName": proj.drawing_name,
            "fileName": f"{proj.drawing_name.replace(' ', '_')}.pdf",
            "hasDocument": bool(proj.drawing_documents)
        })
    return {"success": True, "count": len(items), "data": items}


@router.post("/dpr/civil-works", summary="Add Civil Works entry in Project DB (supports multiple rows per project)")
def save_dpr_civil_works(
    payload: dict,
    db: Session = Depends(get_project_db)
):
    import base64
    from sqlalchemy import text
    project_id = payload.get("projectId") or payload.get("project_id")
    po_no = payload.get("poNo") or payload.get("po_no")
    site_id = payload.get("siteId") or payload.get("site_id")

    proj = _find_telecom_project(db, project_id=project_id, po_no=po_no, site_id=site_id)
    if not proj:
        from app.models.commercial_project import TelecomProject
        proj = db.query(TelecomProject).order_by(TelecomProject.project_id.asc()).first()
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found in telecom_project table")

    _ensure_project_civil_works_table(db)

    drawing_name = (payload.get("drawingName") or payload.get("drawing_name") or "").strip()
    file_name = (payload.get("fileName") or payload.get("file_name") or "").strip() or f"{drawing_name.replace(' ', '_')}.pdf"
    doc_data = payload.get("drawingDocuments") or payload.get("drawing_documents") or payload.get("fileData")
    if not doc_data:
        minimal_pdf = b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj 2 0 obj<</Type/Pages/Count 1/Kids[3 0 R]>>endobj 3 0 obj<</Type/Page/MediaBox[0 0 612 792]/Parent 2 0 R>>endobj\nxref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n0000000052 00000 n \n0000000101 00000 n \ntrailer<</Size 4/Root 1 0 R>>\nstartxref\n164\n%%EOF"
        doc_data = "data:application/pdf;base64," + base64.b64encode(minimal_pdf).decode("utf-8")

    # Preserve any legacy single civil work on telecom_project before appending new rows
    existing_cnt = db.execute(
        text("""
            SELECT COUNT(*) FROM project_civil_works
            WHERE project_id = :pid OR (po_no = :pno AND site_id = :sid)
        """),
        {"pid": proj.project_id, "pno": proj.po_no or "", "sid": proj.site_id or ""},
    ).scalar() or 0
    if existing_cnt == 0 and proj.drawing_name:
        db.execute(
            text("""
                INSERT INTO project_civil_works (project_id, po_no, site_id, drawing_name, file_name, drawing_documents)
                VALUES (:pid, :pno, :sid, :dname, :fname, :docs)
            """),
            {
                "pid": proj.project_id,
                "pno": proj.po_no or "",
                "sid": proj.site_id or "",
                "dname": proj.drawing_name,
                "fname": f"{proj.drawing_name.replace(' ', '_')}.pdf",
                "docs": proj.drawing_documents,
            },
        )

    new_id = db.execute(
        text("""
            INSERT INTO project_civil_works (project_id, po_no, site_id, drawing_name, file_name, drawing_documents)
            VALUES (:pid, :pno, :sid, :dname, :fname, :docs)
            RETURNING id
        """),
        {
            "pid": proj.project_id,
            "pno": proj.po_no or "",
            "sid": proj.site_id or "",
            "dname": drawing_name,
            "fname": file_name,
            "docs": doc_data,
        },
    ).scalar()

    proj.civil_works = True
    proj.drawing_name = drawing_name
    proj.drawing_documents = doc_data

    db.commit()
    db.refresh(proj)

    return {
        "success": True,
        "data": {
            "id": f"pm-cw-{new_id}",
            "civilWorkId": new_id,
            "projectId": proj.project_id,
            "poNo": proj.po_no or "",
            "siteId": proj.site_id or "",
            "drawingName": drawing_name,
            "fileName": file_name,
            "hasDocument": True
        }
    }


@router.delete("/dpr/civil-works", summary="Delete Civil Works details from Project DB")
def delete_dpr_civil_works(
    project_id: Optional[str] = Query(None),
    po_no: Optional[str] = Query(None),
    site_id: Optional[str] = Query(None),
    civil_work_ids: Optional[str] = Query(None),
    db: Session = Depends(get_project_db)
):
    from sqlalchemy import text
    proj = _find_telecom_project(db, project_id=project_id, po_no=po_no, site_id=site_id)
    _ensure_project_civil_works_table(db)

    id_list = []
    if civil_work_ids:
        for tok in str(civil_work_ids).split(","):
            tok = tok.strip()
            if tok.isdigit():
                id_list.append(int(tok))

    if id_list:
        for cid in id_list:
            db.execute(text("DELETE FROM project_civil_works WHERE id = :cid"), {"cid": cid})
        if proj:
            rem = db.execute(
                text("SELECT COUNT(*) FROM project_civil_works WHERE project_id = :pid OR (po_no = :pno AND site_id = :sid)"),
                {"pid": proj.project_id, "pno": proj.po_no or "", "sid": proj.site_id or ""},
            ).scalar() or 0
            if rem == 0:
                proj.drawing_name = None
                proj.drawing_documents = None
        db.commit()
    elif proj:
        db.execute(
            text("DELETE FROM project_civil_works WHERE project_id = :pid OR (po_no = :pno AND site_id = :sid)"),
            {"pid": proj.project_id, "pno": proj.po_no or "", "sid": proj.site_id or ""},
        )
        proj.drawing_name = None
        proj.drawing_documents = None
        db.commit()
    return {"success": True}


@router.get("/dpr/civil-works/download", summary="Download Civil Works PDF from Project DB")
def download_dpr_civil_works_pdf(
    project_id: Optional[str] = Query(None),
    po_no: Optional[str] = Query(None),
    site_id: Optional[str] = Query(None),
    drawing_name: Optional[str] = Query(None),
    civil_work_id: Optional[int] = Query(None),
    db: Session = Depends(get_project_db)
):
    import base64
    from sqlalchemy import text
    _ensure_project_civil_works_table(db)

    content = None
    fname = f"{(drawing_name or 'Civil_Works_Drawing').replace(' ', '_')}.pdf"

    if civil_work_id is not None:
        row = db.execute(
            text("SELECT drawing_name, file_name, drawing_documents FROM project_civil_works WHERE id = :cid"),
            {"cid": civil_work_id},
        ).fetchone()
        if row and row[2]:
            content = row[2]
            fname = row[1] or f"{(row[0] or drawing_name or 'Civil_Works_Drawing').replace(' ', '_')}.pdf"

    proj = _find_telecom_project(db, project_id=project_id, po_no=po_no, site_id=site_id)
    if not content and proj and drawing_name:
        row = db.execute(
            text("""
                SELECT drawing_name, file_name, drawing_documents FROM project_civil_works
                WHERE (project_id = :pid OR (po_no = :pno AND site_id = :sid))
                  AND LOWER(TRIM(drawing_name)) = LOWER(TRIM(:dname))
                ORDER BY id DESC LIMIT 1
            """),
            {"pid": proj.project_id, "pno": proj.po_no or "", "sid": proj.site_id or "", "dname": drawing_name},
        ).fetchone()
        if row and row[2]:
            content = row[2]
            fname = row[1] or f"{(row[0] or drawing_name).replace(' ', '_')}.pdf"

    if not content:
        if not proj and drawing_name:
            from app.models.commercial_project import TelecomProject
            proj = db.query(TelecomProject).filter(TelecomProject.drawing_name == drawing_name).first()
        if proj and proj.drawing_documents:
            content = proj.drawing_documents
            fname = f"{(proj.drawing_name or drawing_name or 'Civil_Works_Drawing').replace(' ', '_')}.pdf"

    if not content:
        minimal_pdf = b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj 2 0 obj<</Type/Pages/Count 1/Kids[3 0 R]>>endobj 3 0 obj<</Type/Page/MediaBox[0 0 612 792]/Parent 2 0 R>>endobj\nxref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n0000000052 00000 n \n0000000101 00000 n \ntrailer<</Size 4/Root 1 0 R>>\nstartxref\n164\n%%EOF"
        raw_bytes = minimal_pdf
    else:
        if content.startswith("data:application/pdf;base64,"):
            raw_bytes = base64.b64decode(content.split(",", 1)[1])
        else:
            try:
                raw_bytes = base64.b64decode(content)
            except Exception:
                raw_bytes = content.encode("utf-8")

    return Response(
        content=raw_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{fname}"',
            "Access-Control-Expose-Headers": "Content-Disposition"
        }
    )


# --------------------------------------------------------------------------
# STN & SRN INFRASTRUCTURE MANAGEMENT ENDPOINTS (indus_project_infra in Project DB)
# --------------------------------------------------------------------------

def _sync_gbpa_infra_items_for_doc_type(
    target_doc_type: str,
    db: Session,
    master_db: Session,
) -> None:
    """
    1. Removes legacy seeded dummy rows (PRJ-2026-*) from indus_project_infra.
    2. Syncs active GBPA items with infra_enabled=True and infra_type == target_doc_type
       into indus_project_infra with status='BOQ Request Pending' (preserving existing
       progress/status/BOQ/remarks for already-tracked rows).
    """
    from decimal import Decimal
    from sqlalchemy import func
    from app.models.commercial_project import IndusProjectInfra, TelecomIndusPo
    from app.models.indus_gbpa import IndusCustomerGbpa

    target_upper = target_doc_type.strip().upper()

    # Remove legacy hardcoded seed rows (PRJ-2026-001..009)
    try:
        db.query(IndusProjectInfra).filter(
            IndusProjectInfra.po_no.like("PRJ-2026-%")
        ).delete(synchronize_session=False)
        db.commit()
    except Exception:
        db.rollback()

    gbpa_items = (
        master_db.query(IndusCustomerGbpa)
        .filter(
            IndusCustomerGbpa.infra_enabled.is_(True),
            func.upper(func.trim(IndusCustomerGbpa.infra_type)) == target_upper,
            ~func.lower(func.coalesce(IndusCustomerGbpa.status, "Active")).like("%in%"),
        )
        .order_by(IndusCustomerGbpa.item_id.asc())
        .all()
    )
    if not gbpa_items:
        return

    # Deduplicate GBPA items by normalized (item_code or item_name)
    unique_gbpa = []
    seen_gbpa_keys = set()
    for g in gbpa_items:
        name = str(g.item_name or "").strip()
        code = str(g.item_code or "").strip()
        if not name:
            continue
        gkey = code.lower() if code else name.lower()
        if gkey in seen_gbpa_keys:
            continue
        seen_gbpa_keys.add(gkey)
        unique_gbpa.append((name, code, g))

    all_codes = [c.lower() for _, c, _ in unique_gbpa if c]
    po_lines_by_code = {}
    if all_codes:
        po_lines = (
            db.query(TelecomIndusPo)
            .filter(func.lower(func.trim(TelecomIndusPo.item_code)).in_(all_codes))
            .all()
        )
        for pl in po_lines:
            ck = str(pl.item_code or "").strip().lower()
            po_lines_by_code.setdefault(ck, []).append(pl)

    existing_infra_rows = db.query(IndusProjectInfra).all()
    existing_by_key = {}
    existing_by_cat = {}
    for er in existing_infra_rows:
        cat_k = str(er.infra_category or "").strip().lower()
        po_k = str(er.po_no or "").strip().lower()
        site_k = str(er.site_id or "").strip().lower()
        existing_by_key[(po_k, site_k, cat_k)] = er
        existing_by_cat.setdefault(cat_k, []).append(er)

    # Map GBPA item_name -> user's actual Master infra_category from indus_customer_gbpa_infra
    from app.models.indus_gbpa_infra import IndusCustomerGbpaInfra
    gbpa_cat_by_item_name: Dict[str, str] = {}
    try:
        for gi_nm, gi_cat in master_db.query(
            IndusCustomerGbpaInfra.item_name,
            IndusCustomerGbpaInfra.infra_category,
        ).all():
            if gi_nm and gi_cat and str(gi_nm).strip() and str(gi_cat).strip():
                gbpa_cat_by_item_name.setdefault(str(gi_nm).strip().lower(), str(gi_cat).strip())
    except Exception:
        pass

    changed = False
    for name, code, g in unique_gbpa:
        resolved_cat = gbpa_cat_by_item_name.get(name.lower())
        if not resolved_cat:
            resolved_cat = name.split(" - ", 1)[0].strip() if " - " in name else name
        cat_k = resolved_cat.lower()
        matched_po = po_lines_by_code.get(code.lower(), []) if code else []

        # Ensure any existing rows for this category have document_type synced to GBPA infra_type
        for er in existing_by_cat.get(cat_k, []) + existing_by_cat.get(name.lower(), []):
            if str(er.document_type or "").strip().upper() != target_upper:
                er.document_type = target_upper
                er.infra_type = target_upper
                changed = True
            if str(er.infra_category or "").strip() != resolved_cat:
                er.infra_category = resolved_cat
                changed = True

        if matched_po:
            for pl in matched_po:
                key = (
                    str(pl.po_no or "").strip().lower(),
                    str(pl.site_id or "").strip().lower(),
                    cat_k,
                )
                if key not in existing_by_key:
                    new_rec = IndusProjectInfra(
                        company_name="Nexus",
                        customer_name=pl.customer_name or g.customer_name or "Indus Tower Ltd",
                        po_no=pl.po_no,
                        site_id=pl.site_id,
                        document_type=target_upper,
                        infra_category=resolved_cat,
                        infra_description=None if target_upper in ("STN", "SRN") else (g.item_description or resolved_cat),
                        infra_type=target_upper,
                        uom=None if target_upper in ("STN", "SRN") else (g.uom or pl.uom or "Nos"),
                        qty=None if target_upper in ("STN", "SRN") else Decimal(str(pl.po_qty or 0)),
                        status="BOQ Request Pending",
                    )
                    db.add(new_rec)
                    existing_by_key[key] = new_rec
                    changed = True

    if changed:
        db.commit()


def _build_project_lookup_maps(db: Session, master_db: Optional[Session] = None):
    from app.models.commercial_project import TelecomProject
    pm_by_sub_type: Dict[str, str] = {}
    master_site_name_by_code: Dict[str, str] = {}
    if master_db is not None:
        try:
            from app.models.indus_project import IndusCustomerProjectType
            pt_rows = master_db.query(
                IndusCustomerProjectType.sub_project_type,
                IndusCustomerProjectType.pm,
            ).all()
            for sub_pt, pm_name in pt_rows:
                k = str(sub_pt or "").strip().lower()
                v = str(pm_name or "").strip()
                if k and v:
                    pm_by_sub_type[k] = v
        except Exception:
            pass
        try:
            from sqlalchemy import text as _text
            s_rows = master_db.execute(
                _text("SELECT site_code, site_name FROM indus_site_details WHERE site_code IS NOT NULL AND site_name IS NOT NULL")
            ).fetchall()
            for sc, sn in s_rows:
                ck = str(sc or "").strip().lower()
                sv = str(sn or "").strip()
                if ck and sv and sv.lower() != ck:
                    master_site_name_by_code[ck] = sv
        except Exception:
            pass

    projs = db.query(
        TelecomProject.po_no,
        TelecomProject.site_id,
        TelecomProject.site_name,
        TelecomProject.project_code,
        TelecomProject.sub_project_type,
    ).all()
    by_po_site = {}
    by_po = {}
    for po_no, site_id, site_name, project_code, sub_project_type in projs:
        pk = str(po_no or "").strip().lower()
        sk = str(site_id or "").strip().lower()
        sub_k = str(sub_project_type or "").strip().lower()
        assigned_pm = pm_by_sub_type.get(sub_k, "")
        if not assigned_pm and sub_k:
            # Fuzzy fallback matching normalized spaces/hyphens
            norm_sub = sub_k.replace("-", " ").replace("  ", " ").strip()
            for mk, mv in pm_by_sub_type.items():
                if mk.replace("-", " ").replace("  ", " ").strip() == norm_sub:
                    assigned_pm = mv
                    break
        raw_sn = str(site_name or "").strip()
        if not raw_sn or (sk and raw_sn.lower() == sk):
            resolved_sn = master_site_name_by_code.get(sk, "")
        else:
            resolved_sn = raw_sn
        info = {
            "site_name": resolved_sn,
            "project_code": project_code or "",
            "sub_project_type": sub_project_type or "",
            "project_manager": assigned_pm,
        }
        if pk and sk:
            by_po_site[(pk, sk)] = info
        if pk and pk not in by_po:
            by_po[pk] = info
    return by_po_site, by_po


def _build_stn_role_name_map(master_db: Optional[Session]) -> Dict[str, str]:
    """
    Looks up employee names from Master `company_employee_details` by designation
    for STN / SRN Responsible column resolution (preferring Active employees first).
    """
    role_names: Dict[str, str] = {}
    fallback_names: Dict[str, str] = {}
    if master_db is None:
        return role_names
    try:
        import re as _re
        from app.models.employee import CompanyEmployee
        emps = master_db.query(
            CompanyEmployee.employee_name,
            CompanyEmployee.designation,
            CompanyEmployee.status,
        ).order_by(CompanyEmployee.employee_id.desc()).all()
        for e in emps:
            name = str(e.employee_name or "").strip()
            if not name:
                continue
            stat_compact = _re.sub(r"[\s\-_]+", "", str(e.status or "").strip().lower())
            is_active = (not stat_compact) or (stat_compact in ("active", "enabled"))
            desig_raw = str(e.designation or "").strip().lower()
            desig_compact = _re.sub(r"[\s\-_]+", "", desig_raw)
            role_key = None
            if "iwh" in desig_compact or "iwarehouse" in desig_compact or "induswarehouse" in desig_compact:
                role_key = "i_warehouse_manager"
            elif "warehousemanager" in desig_compact or "whmanager" in desig_compact:
                role_key = "warehouse_manager"
            elif "projectmanager" in desig_compact:
                role_key = "project_manager"
            elif "supervisor" in desig_compact:
                role_key = "supervisor"
            if role_key:
                if is_active and role_key not in role_names:
                    role_names[role_key] = name
                if role_key not in fallback_names:
                    fallback_names[role_key] = name
        for k, v in fallback_names.items():
            if k not in role_names:
                role_names[k] = v
    except Exception:
        pass
    return role_names


def _resolve_stn_responsible(
    status_val: Optional[str],
    role_names: Optional[Dict[str, str]] = None,
    project_manager_name: Optional[str] = None,
    has_ship_to: bool = False,
    received_location: Optional[str] = None,
) -> str:
    """
    Resolves the STN Responsible column value strictly to a single name according to status rules:
      - BOQ Request Pending / BOQ Pending / Dispatch Pending / Dispatch Request Pending (before Ship To) -> Project Manager name or 'Project Manager'
      - Dispatch Request Pending (after Ship To) / Dispatch Approval Pending / Dispatch Planned -> I-Warehouse Manager name or 'I-Warehouse Manager'
      - To be receive -> Warehouse Manager (when Ship To is Warehouse) or Supervisor (when Ship To is Site)
      - Taken -> Warehouse Manager name or 'Warehouse Manager'
      - I-map pending -> Supervisor name or 'Supervisor'
    """
    st = str(status_val or "").strip().lower()
    rn = role_names or {}
    pm_name = str(project_manager_name or "").strip() or rn.get("project_manager") or ""
    iwh_name = rn.get("i_warehouse_manager") or ""
    wh_name = rn.get("warehouse_manager") or ""
    sup_name = rn.get("supervisor") or ""

    if st in ("boq request pending", "boq pending", "dispatch pending"):
        return pm_name or "Project Manager"
    if st == "dispatch request pending":
        if has_ship_to:
            return iwh_name or "I-Warehouse Manager"
        return pm_name or "Project Manager"
    if st in ("dispatch approval pending", "dispatch planned"):
        return iwh_name or "I-Warehouse Manager"
    if st in ("to be receive", "to be received"):
        loc_low = str(received_location or "").strip().lower()
        if loc_low == "warehouse" or "warehouse" in loc_low:
            return wh_name or sup_name or "Warehouse Manager"
        return sup_name or wh_name or "Supervisor"
    if st == "taken":
        return wh_name or "Warehouse Manager"
    if st in ("i-map pending", "imap pending", "i map pending"):
        return sup_name or "Supervisor"
    return ""


def _build_infra_category_resolver(project_db: Session, master_db: Session):
    """
    Build a fast bulk resolver mapping any `IndusProjectInfra` row to its authoritative
    `infra_category` (by item_code -> GBPA Infra / Master Customer Infra), matching
    the Project Module -> Infra page.
    """
    from app.models.commercial_project import TelecomIndusPo
    from app.models.indus_gbpa import IndusCustomerGbpa
    from app.models.indus_gbpa_infra import IndusCustomerGbpaInfra
    from app.models.indus_infra import IndusCustomerInfra

    gbpa_cat_by_name: Dict[str, str] = {}
    gbpa_cat_by_desc: Dict[str, str] = {}
    gbpa_descs_by_name: Dict[str, List[str]] = {}
    gbpa_descs_by_cat: Dict[str, List[str]] = {}
    gbpa_code_by_name: Dict[str, str] = {}
    gbpa_code_by_desc: Dict[str, str] = {}
    gbpa_names_by_code: Dict[str, List[str]] = {}
    infra_cat_by_code: Dict[str, str] = {}
    infra_cat_by_desc: Dict[str, str] = {}
    infra_descs_by_code: Dict[str, List[str]] = {}
    infra_descs_by_cat: Dict[str, List[str]] = {}
    po_code_by_po_site_desc: Dict[tuple, str] = {}
    po_code_by_desc: Dict[str, str] = {}

    try:
        for gi_name, gi_cat, gi_desc, gi_st in master_db.query(
            IndusCustomerGbpaInfra.item_name,
            IndusCustomerGbpaInfra.infra_category,
            IndusCustomerGbpaInfra.infra_description,
            IndusCustomerGbpaInfra.status,
        ).all():
            if gi_st and str(gi_st).strip().lower() == "inactive":
                continue
            gcat = str(gi_cat or "").strip()
            gdesc = str(gi_desc or "").strip()
            if gi_name and str(gi_name).strip():
                nk = str(gi_name).strip().lower()
                if gcat:
                    gbpa_cat_by_name.setdefault(nk, gcat)
                if gdesc:
                    lst = gbpa_descs_by_name.setdefault(nk, [])
                    if gdesc not in lst:
                        lst.append(gdesc)
            if gcat and gdesc:
                gbpa_cat_by_desc.setdefault(gdesc.lower(), gcat)
                lst = gbpa_descs_by_cat.setdefault(gcat.lower(), [])
                if gdesc not in lst:
                    lst.append(gdesc)

        for g_code, g_name, g_desc, g_st in master_db.query(
            IndusCustomerGbpa.item_code,
            IndusCustomerGbpa.item_name,
            IndusCustomerGbpa.item_description,
            IndusCustomerGbpa.status,
        ).all():
            if g_st and str(g_st).strip().lower() == "inactive":
                continue
            cd = str(g_code or "").strip()
            nm = str(g_name or "").strip()
            ds = str(g_desc or "").strip()
            if cd:
                cd_low = cd.lower()
                if nm:
                    gbpa_code_by_name.setdefault(nm.lower(), cd)
                    nm_l = nm.lower()
                    lst = gbpa_names_by_code.setdefault(cd_low, [])
                    if nm_l not in lst:
                        lst.append(nm_l)
                if ds:
                    gbpa_code_by_desc.setdefault(ds.lower(), cd)

        imap_enabled_by_desc: Dict[str, bool] = {}
        imap_enabled_by_code: Dict[str, bool] = {}
        imap_enabled_by_cat: Dict[str, bool] = {}

        for ci_code, ci_cat, ci_desc, ci_imap, ci_st in master_db.query(
            IndusCustomerInfra.item_code,
            IndusCustomerInfra.infra_category,
            IndusCustomerInfra.infra_description,
            IndusCustomerInfra.i_map,
            IndusCustomerInfra.status,
        ).all():
            if ci_st and str(ci_st).strip().lower() == "inactive":
                continue
            ccat = str(ci_cat or "").strip()
            cdesc = str(ci_desc or "").strip()
            is_imap_yes = str(ci_imap or "").strip().lower() in ("yes", "true", "1", "enabled")
            if ci_code and str(ci_code).strip():
                ck = str(ci_code).strip().lower()
                if ccat:
                    infra_cat_by_code.setdefault(ck, ccat)
                if cdesc:
                    lst = infra_descs_by_code.setdefault(ck, [])
                    if cdesc not in lst:
                        lst.append(cdesc)
                if is_imap_yes or ck not in imap_enabled_by_code:
                    imap_enabled_by_code[ck] = bool(imap_enabled_by_code.get(ck) or is_imap_yes)
            if cdesc:
                dl = cdesc.lower()
                if is_imap_yes or dl not in imap_enabled_by_desc:
                    imap_enabled_by_desc[dl] = bool(imap_enabled_by_desc.get(dl) or is_imap_yes)
            if ccat and cdesc:
                infra_cat_by_desc.setdefault(cdesc.lower(), ccat)
                lst = infra_descs_by_cat.setdefault(ccat.lower(), [])
                if cdesc not in lst:
                    lst.append(cdesc)
            if ccat:
                cl = ccat.lower()
                if is_imap_yes or cl not in imap_enabled_by_cat:
                    imap_enabled_by_cat[cl] = bool(imap_enabled_by_cat.get(cl) or is_imap_yes)

        for p_po, p_sid, p_code, p_desc in project_db.query(
            TelecomIndusPo.po_no,
            TelecomIndusPo.site_id,
            TelecomIndusPo.item_code,
            TelecomIndusPo.item_description,
        ).all():
            cd = str(p_code or "").strip()
            ds = str(p_desc or "").strip().lower()
            if not cd or not ds:
                continue
            pk = str(p_po or "").strip().lower()
            sk = str(p_sid or "").strip().lower()
            if pk and sk:
                po_code_by_po_site_desc.setdefault((pk, sk, ds), cd)
            po_code_by_desc.setdefault(ds, cd)
    except Exception:
        pass

    def _resolve_meta(r) -> dict:
        cat_str = str(r.infra_category or "").strip()
        cat_low = cat_str.lower()
        desc_low = str(r.infra_description or "").strip().lower()
        pk = str(r.po_no or "").strip().lower()
        sk = str(r.site_id or "").strip().lower()

        code = (
            (cat_str if (cat_low in infra_cat_by_code or cat_low in gbpa_names_by_code) else "")
            or gbpa_code_by_name.get(cat_low, "")
            or gbpa_code_by_desc.get(cat_low, "")
            or po_code_by_po_site_desc.get((pk, sk, cat_low), "")
            or po_code_by_desc.get(cat_low, "")
            or (po_code_by_po_site_desc.get((pk, sk, desc_low), "") if desc_low else "")
            or (po_code_by_desc.get(desc_low, "") if desc_low else "")
        )
        code_low = code.lower() if code else ""
        gbpa_cat_from_code = ""
        desc_options: List[str] = []
        seen_d = set()
        def _add_descs(lst):
            for d in lst or []:
                dl = d.lower()
                if dl not in seen_d:
                    seen_d.add(dl)
                    desc_options.append(d)

        if code_low:
            _add_descs(infra_descs_by_code.get(code_low))
            for cand_nm in gbpa_names_by_code.get(code_low, []):
                _add_descs(gbpa_descs_by_name.get(cand_nm))
                if not gbpa_cat_from_code and cand_nm in gbpa_cat_by_name:
                    gbpa_cat_from_code = gbpa_cat_by_name[cand_nm]

        resolved_cat = (
            gbpa_cat_from_code
            or gbpa_cat_by_name.get(cat_low, "")
            or (infra_cat_by_code.get(code_low, "") if code_low else "")
            or (gbpa_cat_by_desc.get(desc_low, "") if desc_low else "")
            or (infra_cat_by_desc.get(desc_low, "") if desc_low else "")
            or cat_str
        )
        if not desc_options:
            _add_descs(gbpa_descs_by_name.get(cat_low))
        if not desc_options and resolved_cat:
            _add_descs(gbpa_descs_by_cat.get(resolved_cat.lower()))
            _add_descs(infra_descs_by_cat.get(resolved_cat.lower()))
        if r.infra_description and str(r.infra_description).strip():
            _add_descs([str(r.infra_description).strip()])

        if desc_low and desc_low in imap_enabled_by_desc:
            is_imap_enabled = imap_enabled_by_desc[desc_low]
        elif code_low and code_low in imap_enabled_by_code:
            is_imap_enabled = imap_enabled_by_code[code_low]
        elif resolved_cat and resolved_cat.lower() in imap_enabled_by_cat:
            is_imap_enabled = imap_enabled_by_cat[resolved_cat.lower()]
        else:
            is_imap_enabled = False

        return {
            "category": resolved_cat,
            "itemCode": code,
            "descOptions": desc_options,
            "iMapEnabled": is_imap_enabled,
        }

    return _resolve_meta


@router.get("/stn", summary="List STN items from indus_project_infra synced with GBPA infra_type=STN")
def list_stn_infra_items(
    po_no: Optional[str] = Query(None),
    site_id: Optional[str] = Query(None),
    db: Session = Depends(get_project_db),
    master_db: Session = Depends(get_db),
):
    from sqlalchemy import func
    from app.models.commercial_project import IndusProjectInfra

    _sync_gbpa_infra_items_for_doc_type("STN", db, master_db)

    q = db.query(IndusProjectInfra).filter(
        func.upper(func.trim(IndusProjectInfra.document_type)) == "STN"
    )
    if po_no and po_no.strip():
        q = q.filter(IndusProjectInfra.po_no == po_no.strip())
    if site_id and site_id.strip():
        q = q.filter(IndusProjectInfra.site_id == site_id.strip())

    rows = q.order_by(IndusProjectInfra.infrastructure_management_id.desc()).all()
    by_po_site, by_po = _build_project_lookup_maps(db, master_db)
    role_names = _build_stn_role_name_map(master_db)
    resolve_infra_cat = _build_infra_category_resolver(db, master_db)

    # Build assigned member lookup by (po_no, site_id) / po_no / site_id from Project DB `members` table
    from app.models.commercial_project import ProjectMember
    _mock_recipient_names = {
        "karthik raja", "priya sharma", "suresh kumar", "deepa venkat", "arun prasath", "meena kumari"
    }
    member_by_po_site: Dict[tuple, str] = {}
    member_by_po: Dict[str, str] = {}
    member_by_site: Dict[str, str] = {}
    try:
        m_rows = db.query(
            ProjectMember.po_no,
            ProjectMember.site_id,
            ProjectMember.employee_name,
            ProjectMember.status,
        ).order_by(ProjectMember.member_id.desc()).all()
        for mp, ms, mname, mstat in m_rows:
            if mstat and str(mstat).strip().lower() in ("inactive", "in-active", "deactivated"):
                continue
            mn = str(mname or "").strip()
            if not mn:
                continue
            mpk = str(mp or "").strip().lower()
            msk = str(ms or "").strip().lower()
            if mpk and msk and (mpk, msk) not in member_by_po_site:
                member_by_po_site[(mpk, msk)] = mn
            if mpk and mpk not in member_by_po:
                member_by_po[mpk] = mn
            if msk and msk not in member_by_site:
                member_by_site[msk] = mn
    except Exception:
        pass

    dirty_commit = False
    result = []
    for r in rows:
        pk = str(r.po_no or "").strip().lower()
        sk = str(r.site_id or "").strip().lower()
        # Only show real STN rows linked to an actual project/PO in telecom_project
        if not pk and not sk:
            continue
        pinfo = by_po_site.get((pk, sk)) or by_po.get(pk)
        if not pinfo:
            continue
        # Rule: when row contains no boq no and boq date and no set status, status is BOQ Request Pending
        has_no_boq = (not r.boq_number or not str(r.boq_number).strip()) and not r.boq_date
        if has_no_boq:
            st = r.status if r.status in ("BOQ Pending", "BOQ Request Pending") else "BOQ Request Pending"
        else:
            st = r.status or "Dispatch Request Pending"
        st_low = str(st or "").strip().lower()
        pm_name_for_row = str(pinfo.get("project_manager") or role_names.get("project_manager") or "").strip()
        saved_db_resp = str(r.responsible or "").strip()
        pm_candidates = {
            n.lower()
            for n in (pm_name_for_row, role_names.get("project_manager") or "", "Project Manager")
            if n and str(n).strip()
        }
        is_resp_pm_or_empty = (not saved_db_resp) or (saved_db_resp.lower() in pm_candidates)
        if st_low == "dispatch request pending" and is_resp_pm_or_empty:
            # Fresh or reverted Dispatch Request Pending (Responsible = Project Manager):
            # keep PM name in Responsible and clear stale Recipient / Ship To so PM can run Ship To flow.
            resolved_resp = pm_name_for_row or "Project Manager"
            rec_by_val = ""
            rec_loc_val = ""
            if (
                saved_db_resp != resolved_resp
                or (r.received_by and str(r.received_by).strip())
                or (r.received_location and str(r.received_location).strip())
            ):
                r.responsible = resolved_resp
                r.received_by = None
                r.received_location = None
                dirty_commit = True
        else:
            has_ship_to = bool(r.received_location and str(r.received_location).strip())
            if saved_db_resp:
                resolved_resp = saved_db_resp
            else:
                resolved_resp = _resolve_stn_responsible(
                    st,
                    role_names,
                    pinfo.get("project_manager"),
                    has_ship_to=has_ship_to,
                    received_location=r.received_location,
                )
                if resolved_resp:
                    r.responsible = resolved_resp
                    dirty_commit = True
            # Replace any legacy mock recipient name with the actual assigned member for this project/site
            rec_by_val = str(r.received_by or "").strip()
            if rec_by_val.lower() in _mock_recipient_names:
                assigned_mem = member_by_po_site.get((pk, sk)) or member_by_po.get(pk) or member_by_site.get(sk) or ""
                rec_by_val = assigned_mem
                r.received_by = assigned_mem or None
                dirty_commit = True
            rec_loc_val = r.received_location or ""
        inf_meta = resolve_infra_cat(r)
        # Rule: Completed STN rows move out of STN page; I-Map Pending rows move out if I-Map is enabled for that infra item
        if st_low == "completed":
            continue
        if st_low in ("i-map pending", "imap pending", "i map pending") and inf_meta.get("iMapEnabled"):
            continue
        ageing_str = ""
        if r.boq_date:
            from datetime import date as _date
            days_diff = max(0, (_date.today() - r.boq_date).days)
            ageing_str = f"{days_diff} Days"
        result.append({
            "id": r.infrastructure_management_id,
            "stnNo": r.document_number or "",
            "boqNo": r.boq_number or "",
            "boqDate": r.boq_date.strftime("%Y-%m-%d") if r.boq_date else "",
            "poNo": r.po_no or "",
            "siteId": r.site_id or "",
            "projectId": pinfo.get("project_code") or r.po_no or "",
            "siteName": pinfo.get("site_name") or "",
            "itemCode": inf_meta["itemCode"],
            "infraCategory": inf_meta["category"],
            "infraDescription": r.infra_description or "",
            "infraDescriptionOptions": inf_meta["descOptions"],
            "installationType": r.installation_type or "",
            "qty": f"{float(r.qty):.2f}" if r.qty is not None else "",
            "status": st,
            "responsible": resolved_resp or r.responsible or "",
            "projectManagerName": pm_name_for_row,
            "ageing": ageing_str,
            "remarks": r.remarks or "",
            "hasDocuments": bool(r.documents),
            "receivedLocation": rec_loc_val,
            "receivedBy": rec_by_val
        })
    if dirty_commit:
        try:
            db.commit()
        except Exception:
            db.rollback()
    return {"success": True, "data": result, "roleNames": role_names}


def _resolve_srn_responsible(
    status_val: Optional[str],
    role_names: Optional[Dict[str, str]] = None,
    project_manager_name: Optional[str] = None,
    saved_responsible: Optional[str] = None,
    active_supervisors: Optional[set] = None,
) -> str:
    """
    Resolves the SRN Responsible column value strictly to active employee names:
      - BOQ Request Pending / BOQ Pending / Document Request Pending -> Project Manager name
      - Document Pending / Document To Be Process / E-Way Bill To Be Process -> I-Warehouse Manager name
      - To Be Complete -> Assigned Supervisor name (if selected via Member tab), otherwise Project Manager name
      - To Be Return -> Warehouse Manager name
    """
    st = str(status_val or "").strip().lower()
    rn = role_names or {}
    pm_name = str(project_manager_name or "").strip() or rn.get("project_manager") or ""
    iwh_name = rn.get("i_warehouse_manager") or ""
    wh_name = rn.get("warehouse_manager") or ""

    if st in ("boq request pending", "boq pending", "document request pending", "document req pending"):
        return pm_name or "Project Manager"
    if st in (
        "document pending",
        "document to be process",
        "document to be processed",
        "e-way bill to be process",
        "eway bill to be process",
        "e-way bill to be processed",
        "e-e-way bill to be process",
    ):
        return iwh_name or "I-Warehouse Manager"
    if st in ("to be complete", "to be completed"):
        saved_clean = str(saved_responsible or "").strip()
        if saved_clean and active_supervisors and saved_clean.lower() in active_supervisors:
            return saved_clean
        return pm_name or "Project Manager"
    if st in ("to be return", "to be returned"):
        return wh_name or "Warehouse Manager"
    return ""


def _get_active_supervisor_names(master_db: Optional[Session]) -> List[str]:
    """Return active Supervisor employee names from Master `company_employee_details`."""
    if master_db is None:
        return []
    names: List[str] = []
    seen = set()
    try:
        import re as _re
        from app.models.employee import CompanyEmployee
        emps = master_db.query(
            CompanyEmployee.employee_name,
            CompanyEmployee.designation,
            CompanyEmployee.status,
        ).order_by(CompanyEmployee.employee_name.asc()).all()
        for e in emps:
            name = str(e.employee_name or "").strip()
            if not name:
                continue
            stat_compact = _re.sub(r"[\s\-_]+", "", str(e.status or "").strip().lower())
            is_active = (not stat_compact) or (stat_compact in ("active", "enabled"))
            if not is_active:
                continue
            desig_compact = _re.sub(r"[\s\-_]+", "", str(e.designation or "").strip().lower())
            if "supervisor" in desig_compact and name.lower() not in seen:
                seen.add(name.lower())
                names.append(name)
    except Exception:
        pass
    return names


@router.get("/srn/supervisors", summary="List active Supervisor employee names from Master DB")
def list_active_srn_supervisors(master_db: Session = Depends(get_db)):
    names = _get_active_supervisor_names(master_db)
    return {"success": True, "data": names}


@router.get("/srn", summary="List SRN items from indus_project_infra synced with GBPA infra_type=SRN")
def list_srn_infra_items(
    po_no: Optional[str] = Query(None),
    site_id: Optional[str] = Query(None),
    db: Session = Depends(get_project_db),
    master_db: Session = Depends(get_db),
):
    from sqlalchemy import func
    from app.models.commercial_project import IndusProjectInfra

    _sync_gbpa_infra_items_for_doc_type("SRN", db, master_db)

    q = db.query(IndusProjectInfra).filter(
        func.upper(func.trim(IndusProjectInfra.document_type)) == "SRN"
    )
    if po_no and po_no.strip():
        q = q.filter(IndusProjectInfra.po_no == po_no.strip())
    if site_id and site_id.strip():
        q = q.filter(IndusProjectInfra.site_id == site_id.strip())

    rows = q.order_by(IndusProjectInfra.infrastructure_management_id.desc()).all()
    by_po_site, by_po = _build_project_lookup_maps(db, master_db)
    role_names = _build_stn_role_name_map(master_db)
    active_supervisors = {n.lower() for n in _get_active_supervisor_names(master_db)}
    resolve_infra_cat = _build_infra_category_resolver(db, master_db)

    dirty_commit = False
    result = []
    for r in rows:
        pk = str(r.po_no or "").strip().lower()
        sk = str(r.site_id or "").strip().lower()
        # Only show real SRN rows linked to an actual project/PO in telecom_project
        if not pk and not sk:
            continue
        pinfo = by_po_site.get((pk, sk)) or by_po.get(pk)
        if not pinfo:
            continue
        has_no_boq = (not r.boq_number or not str(r.boq_number).strip()) and not r.boq_date
        if has_no_boq:
            st = r.status if r.status in ("BOQ Pending", "BOQ Request Pending") else "BOQ Request Pending"
        else:
            st = r.status or "Document Request Pending"
        pm_name_for_row = str(pinfo.get("project_manager") or role_names.get("project_manager") or "").strip()
        st_low = str(st or "").strip().lower()
        # Rule: Completed SRN rows exit from SRN page
        if st_low == "completed":
            continue
        saved_db_resp = str(r.responsible or "").strip()
        if st_low in ("to be complete", "to be completed"):
            # When status becomes To be Complete, Responsible must show the assigned Project Manager
            # until PM assigns an active supervisor via the Member modal.
            if saved_db_resp and saved_db_resp.lower() in active_supervisors:
                resolved_resp = saved_db_resp
            else:
                resolved_resp = pm_name_for_row or "Project Manager"
                if saved_db_resp != resolved_resp:
                    r.responsible = resolved_resp
                    dirty_commit = True
        elif saved_db_resp:
            resolved_resp = saved_db_resp
        else:
            resolved_resp = _resolve_srn_responsible(
                st,
                role_names,
                pinfo.get("project_manager"),
                saved_responsible=r.responsible,
                active_supervisors=active_supervisors,
            )
            if resolved_resp:
                r.responsible = resolved_resp
                dirty_commit = True
        is_resp_pm = st_low in ("boq request pending", "boq pending", "document request pending", "document req pending") or (
            bool(pm_name_for_row) and str(resolved_resp or "").strip().lower() == pm_name_for_row.lower()
        )
        inf_meta = resolve_infra_cat(r)
        result.append({
            "id": r.infrastructure_management_id,
            "srnNo": r.document_number or "",
            "boqNo": r.boq_number or "",
            "boqDate": r.boq_date.strftime("%Y-%m-%d") if r.boq_date else "",
            "poNo": r.po_no or "",
            "siteId": r.site_id or pinfo.get("site_id") or "",
            "projectId": pinfo.get("project_code") or r.po_no or "",
            "siteName": pinfo.get("site_name") or "",
            "itemCode": inf_meta["itemCode"],
            "infraCategory": inf_meta["category"],
            "infraDescription": r.infra_description or "",
            "infraDescriptionOptions": inf_meta["descOptions"],
            "qty": f"{float(r.qty):.2f}" if r.qty is not None else "",
            "status": st,
            "responsible": resolved_resp or r.responsible or "",
            "projectManagerName": pm_name_for_row,
            "isResponsibleProjectManager": is_resp_pm,
            "ageing": f"{r.boq_ageing} Days" if r.boq_ageing is not None else "",
            "remarks": r.remarks or "",
            "hasDocuments": bool(r.documents),
            "receivedLocation": r.received_location or "",
            "receivedBy": r.received_by or "",
            "materialDispatchDate": r.document_date.strftime("%Y-%m-%d") if r.document_date else "",
            "dispatchDate": r.document_date.strftime("%Y-%m-%d") if r.document_date else ""
        })
    if dirty_commit:
        try:
            db.commit()
        except Exception:
            db.rollback()
    return {"success": True, "data": result, "roleNames": role_names}


@router.get("/stn-srn/options", summary="Cascading dropdown options (PO No -> Site ID -> Infra Category -> Infra Description) for Add STN/SRN")
def get_stn_srn_add_options(
    doc_type: Optional[str] = Query(None, description="Optional document type: STN or SRN"),
    db: Session = Depends(get_project_db),
    master_db: Session = Depends(get_db),
):
    from app.models.commercial_project import IndusProjectInfra, TelecomProject, TelecomIndusPo
    from app.models.indus_gbpa import IndusCustomerGbpa
    from app.models.indus_gbpa_infra import IndusCustomerGbpaInfra
    from app.models.indus_infra import IndusCustomerInfra

    # 1. PO No -> allocated Site IDs from telecom_project (and telecom_indus_po fallback)
    sites_by_po: Dict[str, List[Dict[str, str]]] = {}
    seen_po_site = set()

    for tp_po, tp_sid, tp_sname, tp_code in db.query(
        TelecomProject.po_no,
        TelecomProject.site_id,
        TelecomProject.site_name,
        TelecomProject.project_code,
    ).all():
        po_s = str(tp_po or "").strip()
        sid_s = str(tp_sid or "").strip()
        if not po_s:
            continue
        sites_by_po.setdefault(po_s, [])
        if sid_s:
            k = (po_s.lower(), sid_s.lower())
            if k not in seen_po_site:
                seen_po_site.add(k)
                sites_by_po[po_s].append({
                    "siteId": sid_s,
                    "siteName": str(tp_sname or "").strip(),
                    "projectCode": str(tp_code or "").strip(),
                })

    # Also include any PO/Site pairs present in telecom_indus_po that might not have been added yet
    po_item_codes_by_po_site: Dict[tuple, set] = {}
    for p_po, p_sid, p_code in db.query(
        TelecomIndusPo.po_no,
        TelecomIndusPo.site_id,
        TelecomIndusPo.item_code,
    ).all():
        po_s = str(p_po or "").strip()
        sid_s = str(p_sid or "").strip()
        if not po_s:
            continue
        sites_by_po.setdefault(po_s, [])
        if sid_s:
            k = (po_s.lower(), sid_s.lower())
            if k not in seen_po_site:
                seen_po_site.add(k)
                sites_by_po[po_s].append({"siteId": sid_s, "siteName": "", "projectCode": ""})
            if p_code and str(p_code).strip():
                po_item_codes_by_po_site.setdefault(k, set()).add(str(p_code).strip().lower())

    po_list = sorted(sites_by_po.keys())
    for po_k in sites_by_po:
        sites_by_po[po_k].sort(key=lambda x: x["siteId"])

    # 2. Build Master DB item_code -> (infra_category, [infra_descriptions]) lookups
    gbpa_names_by_code: Dict[str, List[str]] = {}
    gbpa_infra_by_name: Dict[str, List[tuple]] = {}
    cust_infra_by_code: Dict[str, List[tuple]] = {}

    try:
        for g_code, g_name, g_st in master_db.query(
            IndusCustomerGbpa.item_code,
            IndusCustomerGbpa.item_name,
            IndusCustomerGbpa.status,
        ).all():
            if g_st and str(g_st).strip().lower() == "inactive":
                continue
            cd = str(g_code or "").strip().lower()
            nm = str(g_name or "").strip().lower()
            if cd and nm:
                lst = gbpa_names_by_code.setdefault(cd, [])
                if nm not in lst:
                    lst.append(nm)

        for gi_name, gi_cat, gi_desc, gi_st in master_db.query(
            IndusCustomerGbpaInfra.item_name,
            IndusCustomerGbpaInfra.infra_category,
            IndusCustomerGbpaInfra.infra_description,
            IndusCustomerGbpaInfra.status,
        ).all():
            if gi_st and str(gi_st).strip().lower() == "inactive":
                continue
            nm = str(gi_name or "").strip().lower()
            cat = str(gi_cat or "").strip()
            desc = str(gi_desc or "").strip()
            if nm and (cat or desc):
                gbpa_infra_by_name.setdefault(nm, []).append((cat, desc))

        for ci_code, ci_cat, ci_desc, ci_st in master_db.query(
            IndusCustomerInfra.item_code,
            IndusCustomerInfra.infra_category,
            IndusCustomerInfra.infra_description,
            IndusCustomerInfra.status,
        ).all():
            if ci_st and str(ci_st).strip().lower() == "inactive":
                continue
            cd = str(ci_code or "").strip().lower()
            cat = str(ci_cat or "").strip()
            desc = str(ci_desc or "").strip()
            if cd and (cat or desc):
                cust_infra_by_code.setdefault(cd, []).append((cat, desc))
    except Exception:
        pass

    # 3. Collect per-(po_no, site_id) infra categories and their respective descriptions
    resolve_infra_cat = _build_infra_category_resolver(db, master_db)
    # key: (po_lower, site_lower) -> { cat_lower: { "category": display_cat, "descriptions": [str], "_seen_d": set } }
    site_cat_map: Dict[tuple, Dict[str, Dict[str, Any]]] = {}

    def _add_cat_desc(po_l: str, sid_l: str, cat_val: str, descs: List[str]):
        c_clean = str(cat_val or "").strip()
        if not c_clean:
            return
        c_low = c_clean.lower()
        per_site = site_cat_map.setdefault((po_l, sid_l), {})
        entry = per_site.get(c_low)
        if not entry:
            entry = {"category": c_clean, "descriptions": [], "_seen_d": set()}
            per_site[c_low] = entry
        for d in descs or []:
            d_clean = str(d or "").strip()
            if d_clean and d_clean.lower() not in entry["_seen_d"]:
                entry["_seen_d"].add(d_clean.lower())
                entry["descriptions"].append(d_clean)

    # 3a. From existing indus_project_infra rows for each site
    for r in db.query(IndusProjectInfra).all():
        po_l = str(r.po_no or "").strip().lower()
        sid_l = str(r.site_id or "").strip().lower()
        if not po_l or not sid_l:
            continue
        meta = resolve_infra_cat(r)
        descs = list(meta.get("descOptions") or [])
        if r.infra_description and str(r.infra_description).strip():
            descs.append(str(r.infra_description).strip())
        _add_cat_desc(po_l, sid_l, meta.get("category") or r.infra_category or "", descs)

    # 3b. From telecom_indus_po item codes allocated to each site mapped to Master Infra/GBPA Infra
    for (po_l, sid_l), code_set in po_item_codes_by_po_site.items():
        for cd in code_set:
            for ci_cat, ci_desc in cust_infra_by_code.get(cd, []):
                _add_cat_desc(po_l, sid_l, ci_cat, [ci_desc] if ci_desc else [])
            for nm in gbpa_names_by_code.get(cd, []):
                for gi_cat, gi_desc in gbpa_infra_by_name.get(nm, []):
                    _add_cat_desc(po_l, sid_l, gi_cat, [gi_desc] if gi_desc else [])

    # Serialize keyed by exact "poNo||siteId" strings present in sites_by_po
    infra_by_po_site: Dict[str, Dict[str, Any]] = {}
    for po_s, s_list in sites_by_po.items():
        for s_obj in s_list:
            sid_s = s_obj["siteId"]
            per_site = site_cat_map.get((po_s.lower(), sid_s.lower()), {})
            cats_out = []
            for entry in sorted(per_site.values(), key=lambda x: x["category"].lower()):
                cats_out.append({
                    "category": entry["category"],
                    "descriptions": sorted(entry["descriptions"], key=lambda s: s.lower()),
                })
            infra_by_po_site[f"{po_s}||{sid_s}"] = {"categories": cats_out}

    return {
        "success": True,
        "poList": po_list,
        "sitesByPo": sites_by_po,
        "infraByPoSite": infra_by_po_site,
    }


@router.post("/stn-srn/add", summary="Add a new STN or SRN row in indus_project_infra with status BOQ Request Pending")
def add_stn_srn_infra_item(
    payload: dict,
    db: Session = Depends(get_project_db),
    master_db: Session = Depends(get_db),
):
    from app.models.commercial_project import IndusProjectInfra, TelecomProject
    from sqlalchemy import func

    doc_type = str(payload.get("docType") or payload.get("doc_type") or "").strip().upper()
    if doc_type not in ("STN", "SRN"):
        raise HTTPException(status_code=400, detail="docType must be STN or SRN.")

    po_no = str(payload.get("poNo") or payload.get("po_no") or "").strip()
    site_id = str(payload.get("siteId") or payload.get("site_id") or "").strip()
    infra_category = str(payload.get("infraCategory") or payload.get("infra_category") or "").strip()
    infra_description = str(payload.get("infraDescription") or payload.get("infra_description") or "").strip()
    qty_raw = payload.get("qty")

    if not po_no or not site_id or not infra_category or not infra_description:
        raise HTTPException(status_code=400, detail="PO No, Site ID, Infra Category, and Infra Description are required.")

    try:
        qty_val = float(qty_raw)
        if qty_val <= 0:
            raise ValueError("Qty must be greater than 0")
    except Exception:
        raise HTTPException(status_code=400, detail="Valid positive Qty is required.")

    # Lookup project metadata for customer_name and project_manager
    proj = (
        db.query(TelecomProject)
        .filter(
            func.lower(func.trim(TelecomProject.po_no)) == po_no.lower(),
            func.lower(func.trim(TelecomProject.site_id)) == site_id.lower(),
        )
        .first()
    )
    if not proj:
        proj = (
            db.query(TelecomProject)
            .filter(func.lower(func.trim(TelecomProject.po_no)) == po_no.lower())
            .first()
        )

    role_names = _build_stn_role_name_map(master_db)
    pm_name = getattr(proj, "project_manager", None) if proj else None
    initial_status = "BOQ Request Pending"
    if doc_type == "STN":
        resolved_resp = _resolve_stn_responsible(initial_status, role_names, pm_name, has_ship_to=False)
    else:
        resolved_resp = _resolve_srn_responsible(initial_status, role_names, pm_name)

    new_row = IndusProjectInfra(
        company_name="Nexus",
        customer_name=(proj.customer_name if proj and proj.customer_name else "Indus Towers Ltd"),
        po_no=po_no,
        site_id=site_id,
        document_type=doc_type,
        infra_type=doc_type,
        infra_category=infra_category,
        infra_description=infra_description,
        qty=qty_val,
        status=initial_status,
        responsible=resolved_resp,
        boq_number=None,
        boq_date=None,
    )
    db.add(new_row)
    db.commit()
    db.refresh(new_row)

    return {
        "success": True,
        "id": new_row.infrastructure_management_id,
        "docType": doc_type,
        "status": initial_status,
    }


@router.post("/srn/boq", summary="Update BOQ details for SRN row in indus_project_infra")
def update_srn_boq_details(
    payload: dict,
    db: Session = Depends(get_project_db),
    master_db: Session = Depends(get_db),
):
    from app.models.commercial_project import IndusProjectInfra
    from datetime import datetime

    row_id = payload.get("id")
    srn_no = payload.get("srnNo") or payload.get("srn_no")
    boq_no = payload.get("boqNo") or payload.get("boq_no") or payload.get("boq_number")
    boq_date_str = payload.get("boqDate") or payload.get("boq_date")
    infra_desc = payload.get("infraDescription") or payload.get("infra_description")
    qty_raw = payload.get("qty")
    qty_val = None
    if qty_raw is not None and str(qty_raw).strip() != "":
        try:
            qty_val = float(str(qty_raw).replace(",", "").strip())
        except Exception:
            qty_val = None

    if not boq_no:
        raise HTTPException(status_code=400, detail="BOQ No is required")

    boq_date = None
    if boq_date_str:
        for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d"):
            try:
                boq_date = datetime.strptime(str(boq_date_str).strip(), fmt).date()
                break
            except Exception:
                pass

    record = None
    if row_id is not None:
        try:
            record = db.query(IndusProjectInfra).filter(IndusProjectInfra.infrastructure_management_id == int(row_id)).first()
        except (ValueError, TypeError):
            pass
    if not record and srn_no:
        record = db.query(IndusProjectInfra).filter(IndusProjectInfra.document_number == str(srn_no).strip()).first()

    role_names = _build_stn_role_name_map(master_db)
    resolved_resp = _resolve_srn_responsible("Document Request Pending", role_names)

    if not record:
        record = IndusProjectInfra(
            company_name="Nexus",
            document_type="SRN",
            document_number=str(srn_no).strip() if srn_no else None,
            boq_number=str(boq_no).strip(),
            boq_date=boq_date,
            infra_description=str(infra_desc).strip() if infra_desc else None,
            qty=qty_val,
            status="Document Request Pending",
            responsible=resolved_resp,
        )
        db.add(record)
    else:
        record.boq_number = str(boq_no).strip()
        record.boq_date = boq_date
        if infra_desc is not None and str(infra_desc).strip() != "":
            record.infra_description = str(infra_desc).strip()
        if qty_val is not None:
            record.qty = qty_val
        record.status = "Document Request Pending"
        record.responsible = resolved_resp

    db.commit()
    db.refresh(record)

    return {
        "success": True,
        "data": {
            "id": record.infrastructure_management_id,
            "srnNo": record.document_number or "",
            "boqNo": record.boq_number,
            "boqDate": record.boq_date.strftime("%Y-%m-%d") if record.boq_date else "",
            "infraDescription": record.infra_description or "",
            "qty": f"{float(record.qty):.2f}" if record.qty is not None else "",
            "status": record.status,
            "responsible": record.responsible or resolved_resp,
        }
    }


@router.post("/srn/status", summary="Update status for SRN row in indus_project_infra")
def update_srn_status(
    payload: dict,
    db: Session = Depends(get_project_db),
    master_db: Session = Depends(get_db),
):
    from app.models.commercial_project import IndusProjectInfra

    row_id = payload.get("id")
    srn_no = payload.get("srnNo") or payload.get("srn_no")
    req_status = payload.get("status")
    explicit_resp = payload.get("responsible") or payload.get("supervisorName")
    received_by = payload.get("receivedBy") or payload.get("received_by") or payload.get("memberName")
    received_location = payload.get("receivedLocation") or payload.get("received_location") or payload.get("shipTo")

    if not req_status:
        raise HTTPException(status_code=400, detail="Status is required")

    record = None
    if row_id is not None:
        try:
            record = db.query(IndusProjectInfra).filter(IndusProjectInfra.infrastructure_management_id == int(row_id)).first()
        except (ValueError, TypeError):
            pass
    if not record and srn_no:
        record = db.query(IndusProjectInfra).filter(IndusProjectInfra.document_number == str(srn_no).strip()).first()

    role_names = _build_stn_role_name_map(master_db)
    active_supervisors = {n.lower() for n in _get_active_supervisor_names(master_db)}
    pm_name_for_row = None
    if record and (record.po_no or record.site_id):
        by_po_site, by_po = _build_project_lookup_maps(db, master_db)
        pk = str(record.po_no or "").strip().lower()
        sk = str(record.site_id or "").strip().lower()
        pinfo = by_po_site.get((pk, sk)) or by_po.get(pk) or {}
        pm_name_for_row = pinfo.get("project_manager")

    if explicit_resp and str(explicit_resp).strip():
        resolved_resp = str(explicit_resp).strip()
    else:
        resolved_resp = _resolve_srn_responsible(
            req_status,
            role_names,
            pm_name_for_row,
            saved_responsible=(record.responsible if record else None),
            active_supervisors=active_supervisors,
        )

    if not record:
        record = IndusProjectInfra(
            company_name="Nexus",
            document_type="SRN",
            document_number=str(srn_no or "SRN-2026-001").strip(),
            status=str(req_status).strip(),
            responsible=resolved_resp,
        )
        if received_by is not None:
            record.received_by = str(received_by).strip()
        if received_location is not None:
            record.received_location = str(received_location).strip()
        db.add(record)
    else:
        record.status = str(req_status).strip()
        if resolved_resp:
            record.responsible = resolved_resp
        if received_by is not None:
            record.received_by = str(received_by).strip()
        if received_location is not None:
            record.received_location = str(received_location).strip()

    db.commit()
    db.refresh(record)
    operational_data_cache.invalidate("commercial:projects:list")

    return {
        "success": True,
        "data": {
            "id": record.infrastructure_management_id,
            "srnNo": record.document_number or "",
            "status": record.status,
            "responsible": record.responsible or resolved_resp,
            "receivedBy": record.received_by or "",
            "receivedLocation": record.received_location or "",
        }
    }


@router.post("/infra-task", summary="Add STN/SRN row details to Project DB task table")
def create_infra_task_record(
    payload: dict,
    db: Session = Depends(get_project_db),
    master_db: Session = Depends(get_db),
):
    """
    Inserts STN or SRN row data (boq_no, project_id, infra_category, site_id, po_no,
    status, responsible, qty, doc_type) into `nexus_project.task` in Project DB.
    If `updateInfraStatus` is true (e.g. SRN Document Request Pending -> Document To Be Process),
    also updates the corresponding `indus_project_infra` row's status and responsible.
    """
    from datetime import date as _date
    from app.models.commercial_project import IndusProjectInfra, ProjectTask

    row_id = payload.get("id")
    doc_type = str(payload.get("docType") or payload.get("doc_type") or "STN").strip().upper()
    new_status = str(payload.get("status") or "").strip()
    update_infra = bool(payload.get("updateInfraStatus"))

    infra_rec = None
    if row_id is not None:
        try:
            infra_rec = db.query(IndusProjectInfra).filter(
                IndusProjectInfra.infrastructure_management_id == int(row_id)
            ).first()
        except (ValueError, TypeError):
            pass

    boq_no = str(payload.get("boqNo") or payload.get("boq_no") or (infra_rec.boq_number if infra_rec else "") or "").strip()
    po_no = str(payload.get("poNo") or payload.get("po_no") or (infra_rec.po_no if infra_rec else "") or "").strip()
    site_id = str(payload.get("siteId") or payload.get("site_id") or (infra_rec.site_id if infra_rec else "") or "").strip()
    project_id = str(payload.get("projectId") or payload.get("project_id") or po_no or "").strip()
    infra_category = str(payload.get("infraCategory") or payload.get("infra_category") or (infra_rec.infra_category if infra_rec else "") or "").strip()

    qty_raw = payload.get("qty")
    qty_val = None
    if qty_raw is not None and str(qty_raw).strip() != "":
        try:
            qty_val = float(str(qty_raw).replace(",", "").strip())
        except Exception:
            qty_val = None
    if qty_val is None and infra_rec and infra_rec.qty is not None:
        qty_val = float(infra_rec.qty)

    final_status = new_status or (infra_rec.status if infra_rec else "") or ""
    role_names = _build_stn_role_name_map(master_db)
    resp_input = str(payload.get("responsible") or "").strip()
    if doc_type == "SRN":
        resolved_resp = _resolve_srn_responsible(final_status, role_names) or resp_input or (infra_rec.responsible if infra_rec else "") or ""
    else:
        resolved_resp = resp_input or _resolve_stn_responsible(final_status, role_names) or (infra_rec.responsible if infra_rec else "") or ""

    if update_infra and infra_rec is not None and final_status:
        infra_rec.status = final_status
        if resolved_resp:
            infra_rec.responsible = resolved_resp

    task_rec = ProjectTask(
        task_name=f"{doc_type} - {infra_category}" if infra_category else doc_type,
        activity_date=_date.today(),
        po_no=po_no or None,
        site_id=site_id or None,
        boq_no=boq_no or None,
        project_id=project_id or None,
        infra_category=infra_category or None,
        status=final_status or None,
        responsible=resolved_resp or None,
        qty=qty_val,
        doc_type=doc_type,
    )
    db.add(task_rec)
    db.commit()
    db.refresh(task_rec)

    return {
        "success": True,
        "data": {
            "taskId": task_rec.id,
            "boqNo": task_rec.boq_no or "",
            "projectId": task_rec.project_id or "",
            "infraCategory": task_rec.infra_category or "",
            "siteId": task_rec.site_id or "",
            "poNo": task_rec.po_no or "",
            "status": task_rec.status or "",
            "responsible": task_rec.responsible or "",
            "qty": float(task_rec.qty) if task_rec.qty is not None else None,
            "docType": task_rec.doc_type or doc_type,
        }
    }


@router.post("/stn/boq", summary="Update BOQ details for STN row in indus_project_infra")
def update_stn_boq_details(
    payload: dict,
    db: Session = Depends(get_project_db),
    master_db: Session = Depends(get_db),
):
    from app.models.commercial_project import IndusProjectInfra
    from datetime import datetime

    row_id = payload.get("id")
    stn_no = payload.get("stnNo") or payload.get("stn_no")
    boq_no = payload.get("boqNo") or payload.get("boq_no") or payload.get("boq_number")
    boq_date_str = payload.get("boqDate") or payload.get("boq_date")
    infra_desc = payload.get("infraDescription") or payload.get("infra_description")
    install_type = payload.get("installationType") or payload.get("installation_type")
    qty_raw = payload.get("qty")
    qty_val = None
    if qty_raw is not None and str(qty_raw).strip() != "":
        try:
            qty_val = float(str(qty_raw).replace(",", "").strip())
        except Exception:
            qty_val = None

    if not boq_no:
        raise HTTPException(status_code=400, detail="BOQ No is required")

    boq_date = None
    if boq_date_str:
        for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d"):
            try:
                boq_date = datetime.strptime(str(boq_date_str).strip(), fmt).date()
                break
            except Exception:
                pass

    record = None
    if row_id is not None:
        try:
            record = db.query(IndusProjectInfra).filter(IndusProjectInfra.infrastructure_management_id == int(row_id)).first()
        except (ValueError, TypeError):
            pass
    if not record and stn_no:
        record = db.query(IndusProjectInfra).filter(IndusProjectInfra.document_number == str(stn_no).strip()).first()

    role_names = _build_stn_role_name_map(master_db)
    resolved_resp = _resolve_stn_responsible("Dispatch Request Pending", role_names, has_ship_to=False)

    if not record:
        record = IndusProjectInfra(
            company_name="Nexus",
            document_type="STN",
            document_number=str(stn_no).strip() if stn_no else None,
            boq_number=str(boq_no).strip(),
            boq_date=boq_date,
            infra_description=str(infra_desc).strip() if infra_desc else None,
            installation_type=str(install_type).strip() if install_type else None,
            qty=qty_val,
            status="Dispatch Request Pending",
            responsible=resolved_resp,
        )
        db.add(record)
    else:
        record.boq_number = str(boq_no).strip()
        record.boq_date = boq_date
        if infra_desc is not None and str(infra_desc).strip() != "":
            record.infra_description = str(infra_desc).strip()
        if install_type is not None and str(install_type).strip() != "":
            record.installation_type = str(install_type).strip()
        if qty_val is not None:
            record.qty = qty_val
        record.status = "Dispatch Request Pending"
        record.responsible = resolved_resp

    db.commit()
    db.refresh(record)

    return {
        "success": True,
        "data": {
            "id": record.infrastructure_management_id,
            "stnNo": record.document_number or "",
            "boqNo": record.boq_number,
            "boqDate": record.boq_date.strftime("%Y-%m-%d") if record.boq_date else "",
            "infraDescription": record.infra_description or "",
            "installationType": record.installation_type or "",
            "qty": f"{float(record.qty):.2f}" if record.qty is not None else "",
            "status": record.status,
            "responsible": record.responsible or resolved_resp,
        }
    }


@router.post("/stn/dispatch", summary="Update dispatch details for STN row in indus_project_infra")
def update_stn_dispatch_details(
    payload: dict,
    db: Session = Depends(get_project_db),
    master_db: Session = Depends(get_db),
):
    from app.models.commercial_project import IndusProjectInfra

    row_id = payload.get("id")
    stn_no = payload.get("stnNo") or payload.get("stn_no")
    dispatch_location = payload.get("dispatchLocation") or payload.get("receivedLocation") or payload.get("received_location") or payload.get("location") or ""
    warehouse_location = payload.get("warehouseLocation") or payload.get("warehouse_location") or ""
    receipt_name = payload.get("receivedBy") or payload.get("received_by") or payload.get("receiptName") or ""

    is_warehouse = str(dispatch_location).strip().lower() == "warehouse"
    final_location = "Warehouse" if is_warehouse else str(dispatch_location).strip()
    final_receipt_name = (str(warehouse_location or receipt_name).strip() or None) if is_warehouse else (str(receipt_name).strip() or None)

    req_status = payload.get("status")
    final_status = str(req_status).strip() if req_status else "Dispatch Approval Pending"

    record = None
    if row_id is not None:
        try:
            record = db.query(IndusProjectInfra).filter(IndusProjectInfra.infrastructure_management_id == int(row_id)).first()
        except (ValueError, TypeError):
            pass
    if not record and stn_no:
        record = db.query(IndusProjectInfra).filter(IndusProjectInfra.document_number == str(stn_no).strip()).first()

    role_names = _build_stn_role_name_map(master_db)
    has_ship_to = bool(final_location)
    resolved_resp = _resolve_stn_responsible(
        final_status,
        role_names,
        has_ship_to=has_ship_to,
        received_location=final_location,
    )

    if not record:
        record = IndusProjectInfra(
            company_name="Nexus",
            document_type="STN",
            document_number=str(stn_no or "STN-2026-001").strip(),
            received_location=final_location,
            received_by=final_receipt_name,
            status=final_status,
            responsible=resolved_resp,
        )
        db.add(record)
    else:
        if dispatch_location:
            record.received_location = final_location
            record.received_by = final_receipt_name
        record.status = final_status
        record.responsible = resolved_resp

    db.commit()
    db.refresh(record)

    # When STN row is Dispatch Request Pending with Ship To set (responsible = Warehouse / I-Warehouse Manager),
    # persist the row details into Project DB `task` table (update if already exists for this STN item).
    if final_status.lower() == "dispatch request pending" and has_ship_to:
        from datetime import date as _date
        from app.models.commercial_project import ProjectTask, TelecomProject
        proj_code = None
        if record.po_no or record.site_id:
            pq = db.query(TelecomProject)
            if record.po_no and record.site_id:
                p_match = pq.filter(TelecomProject.po_no == record.po_no, TelecomProject.site_id == record.site_id).first()
            elif record.po_no:
                p_match = pq.filter(TelecomProject.po_no == record.po_no).first()
            else:
                p_match = pq.filter(TelecomProject.site_id == record.site_id).first()
            if p_match and p_match.project_code:
                proj_code = p_match.project_code

        task_proj_id = str(payload.get("projectId") or payload.get("project_id") or proj_code or record.po_no or "").strip() or None
        task_resp = (record.responsible or resolved_resp or "").strip() or None
        existing_task = db.query(ProjectTask).filter(
            ProjectTask.doc_type == "STN",
            ProjectTask.po_no == record.po_no,
            ProjectTask.site_id == record.site_id,
            ProjectTask.infra_category == record.infra_category,
            ProjectTask.boq_no == record.boq_number,
        ).first()
        if existing_task:
            existing_task.status = final_status
            existing_task.responsible = task_resp
            existing_task.project_id = task_proj_id or existing_task.project_id
            existing_task.qty = float(record.qty) if record.qty is not None else existing_task.qty
            existing_task.activity_date = _date.today()
        else:
            task_rec = ProjectTask(
                task_name=f"STN - {record.infra_category}" if record.infra_category else "STN",
                activity_date=_date.today(),
                po_no=record.po_no or None,
                site_id=record.site_id or None,
                boq_no=record.boq_number or None,
                project_id=task_proj_id,
                infra_category=record.infra_category or None,
                status=final_status,
                responsible=task_resp,
                qty=float(record.qty) if record.qty is not None else None,
                doc_type="STN",
            )
            db.add(task_rec)
        db.commit()

    return {
        "success": True,
        "data": {
            "id": record.infrastructure_management_id,
            "stnNo": record.document_number,
            "receivedLocation": record.received_location,
            "receivedBy": record.received_by or "",
            "status": record.status,
            "responsible": record.responsible or resolved_resp,
        }
    }




# ==============================================================================
# WAREHOUSE LOGIN: STN & SRN FROM indus_project_infra (Project DB)
# ==============================================================================

from pydantic import BaseModel
from datetime import date
from sqlalchemy import or_, func

class InfraReceiveRequest(BaseModel):
    received_by: Optional[str] = "Warehouse Manager"

class InfraDispatchRequest(BaseModel):
    transport_name: Optional[str] = None
    vehicle_number: Optional[str] = None
    driver_name: Optional[str] = None
    driver_number: Optional[str] = None
    status: Optional[str] = "Dispatched"


def ensure_wh_infra_records(db: Session):
    # Disabled dummy/static seeding so real indus_project_infra rows are never overwritten
    # with hardcoded names ('Karthik Raja', 'Nivas Kumar') or mock warehouse locations.
    return


def _build_wh_infra_lookup_maps(rows, db: Session, master_db: Optional[Session]):
    """Fast targeted lookup of site_name, project_code, and project_manager for only the given WH STN/SRN rows."""
    from app.models.commercial_project import TelecomProject
    from app.models.indus_site import IndusSite

    po_set = {str(r.po_no).strip() for r in rows if r.po_no and str(r.po_no).strip()}
    site_set = {str(r.site_id).strip() for r in rows if r.site_id and str(r.site_id).strip()}

    by_po_site = {}
    by_po = {}
    by_site = {}

    if po_set or site_set:
        filters = []
        if po_set:
            filters.append(TelecomProject.po_no.in_(list(po_set)))
        if site_set:
            filters.append(TelecomProject.site_id.in_(list(site_set)))
        proj_rows = db.query(
            TelecomProject.po_no,
            TelecomProject.site_id,
            TelecomProject.site_name,
            TelecomProject.project_code,
            TelecomProject.responsible,
        ).filter(or_(*filters)).all()
        for p_po, p_sid, p_sname, p_code, p_resp in proj_rows:
            pk = str(p_po or "").strip().lower()
            sk = str(p_sid or "").strip().lower()
            sn = str(p_sname or "").strip()
            if sn and sk and sn.lower() == sk:
                sn = ""
            info = {
                "site_name": sn,
                "project_code": str(p_code or "").strip(),
                "project_manager": str(p_resp or "").strip(),
            }
            if pk and sk and (pk, sk) not in by_po_site:
                by_po_site[(pk, sk)] = info
            if pk and pk not in by_po:
                by_po[pk] = info
            if sk and sk not in by_site:
                by_site[sk] = info

    master_site_name_by_code = {}
    if master_db is not None and site_set:
        try:
            site_rows = master_db.query(
                IndusSite.site_id,
                IndusSite.site_name,
            ).filter(IndusSite.site_id.in_(list(site_set))).all()
            for sid, sname in site_rows:
                sk = str(sid or "").strip().lower()
                sn = str(sname or "").strip()
                if sk and sn and sk not in master_site_name_by_code:
                    master_site_name_by_code[sk] = sn
        except Exception:
            pass

    return by_po_site, by_po, by_site, master_site_name_by_code


@router.get("/wh/stn", summary="List Warehouse STN items from indus_project_infra")
def list_warehouse_stn(
    db: Session = Depends(get_project_db),
    master_db: Session = Depends(get_db),
):
    from app.models.commercial_project import IndusProjectInfra

    ensure_wh_infra_records(db)

    rows = db.query(IndusProjectInfra).filter(
        IndusProjectInfra.document_type == "STN",
        or_(
            func.lower(IndusProjectInfra.dispatch_to).like("%warehouse%"),
            func.lower(IndusProjectInfra.dispatch_to).like("%wh%"),
            func.lower(IndusProjectInfra.received_location).like("%warehouse%"),
            func.lower(IndusProjectInfra.received_location).like("%wh%")
        )
    ).order_by(IndusProjectInfra.infrastructure_management_id.asc()).all()

    by_po_site, by_po, by_site, master_site_names = _build_wh_infra_lookup_maps(rows, db, master_db)

    result = []
    for r in rows:
        st = r.status or "To Be Receive"
        if str(st).strip().lower() == "completed":
            continue
        pk = str(r.po_no or "").strip().lower()
        sk = str(r.site_id or "").strip().lower()
        pinfo = by_po_site.get((pk, sk)) or by_po.get(pk) or by_site.get(sk) or {}
        resolved_site_name = pinfo.get("site_name") or master_site_names.get(sk, "")
        resolved_project_id = pinfo.get("project_code") or r.po_no or ""
        resolved_pm = pinfo.get("project_manager") or r.received_by or ""
        result.append({
            "id": f"wm-stn-db-{r.infrastructure_management_id}",
            "infraId": r.infrastructure_management_id,
            "selected": False,
            "siteId": r.site_id or "",
            "siteName": resolved_site_name,
            "stnNo": r.document_number or f"STN-2026-{r.infrastructure_management_id:03d}",
            "projectId": resolved_project_id,
            "projectManager": resolved_pm,
            "infraCategory": r.infra_category or "Electrical",
            "qty": float(r.qty or 0),
            "ageing": f"{r.boq_ageing or 2} Days",
            "status": st,
            "dispatchTo": r.dispatch_to or "Central Warehouse",
            "receivedLocation": r.received_location or "Warehouse",
            "receivedBy": r.received_by or "",
            "documents": r.documents,
            "transport": {
                "transporterName": r.transport_name or "V-Trans Logistics Ltd",
                "vehicleNo": r.vehicle_number or "TN-09-AB-1234",
                "driverName": r.driver_name or "Ramesh Kumar",
                "whatsappNo": r.driver_number or "9876543210"
            }
        })
    return {"success": True, "items": result}


@router.get("/wh/srn", summary="List Warehouse SRN items from indus_project_infra")
def list_warehouse_srn(
    db: Session = Depends(get_project_db),
    master_db: Session = Depends(get_db),
):
    from app.models.commercial_project import IndusProjectInfra

    ensure_wh_infra_records(db)

    rows = db.query(IndusProjectInfra).filter(
        IndusProjectInfra.document_type == "SRN",
        or_(
            func.lower(IndusProjectInfra.dispatch_to).like("%warehouse%"),
            func.lower(IndusProjectInfra.dispatch_to).like("%wh%"),
            func.lower(IndusProjectInfra.received_location).like("%warehouse%"),
            func.lower(IndusProjectInfra.received_location).like("%wh%")
        )
    ).order_by(IndusProjectInfra.infrastructure_management_id.asc()).all()

    by_po_site, by_po, by_site, master_site_names = _build_wh_infra_lookup_maps(rows, db, master_db)

    result = []
    for r in rows:
        st = r.status or "To Be Receive"
        if str(st).strip().lower() == "completed":
            continue
        pk = str(r.po_no or "").strip().lower()
        sk = str(r.site_id or "").strip().lower()
        pinfo = by_po_site.get((pk, sk)) or by_po.get(pk) or by_site.get(sk) or {}
        resolved_site_name = pinfo.get("site_name") or master_site_names.get(sk, "")
        resolved_project_id = pinfo.get("project_code") or r.po_no or ""
        resolved_pm = pinfo.get("project_manager") or r.received_by or ""
        result.append({
            "id": f"wm-srn-db-{r.infrastructure_management_id}",
            "infraId": r.infrastructure_management_id,
            "selected": False,
            "siteId": r.site_id or "",
            "siteName": resolved_site_name,
            "srnNo": r.document_number or f"SRN-2026-{r.infrastructure_management_id:03d}",
            "projectId": resolved_project_id,
            "projectManager": resolved_pm,
            "infraCategory": r.infra_category or "Electrical",
            "qty": float(r.qty or 0),
            "ageing": f"{r.boq_ageing or 3} Days",
            "status": st,
            "dispatchTo": r.dispatch_to or "Central Warehouse",
            "receivedLocation": r.received_location or "Warehouse",
            "receivedBy": r.received_by or "",
            "documents": r.documents,
            "transport": {
                "transporterName": r.transport_name or "V-Trans Logistics Ltd",
                "vehicleNo": r.vehicle_number or "TN-09-AB-1234",
                "driverName": r.driver_name or "Ramesh Kumar",
                "whatsappNo": r.driver_number or "9876543210"
            }
        })
    return {"success": True, "items": result}


@router.post("/infra/{infra_id}/receive", summary="Mark STN/SRN row as received by Warehouse Manager")
def receive_infra_item(
    infra_id: int,
    payload: Optional[InfraReceiveRequest] = None,
    db: Session = Depends(get_project_db)
):
    from app.models.commercial_project import IndusProjectInfra

    row = db.query(IndusProjectInfra).filter(IndusProjectInfra.infrastructure_management_id == infra_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Infra item not found")

    received_by = payload.received_by if (payload and payload.received_by) else "Warehouse Manager"
    doc_type_upper = str(row.document_type or "").strip().upper()
    next_status = "To Be Return" if doc_type_upper == "SRN" else "To Be Dispatch"
    row.received_by = received_by
    row.status = next_status
    row.received_location = "Warehouse"
    row.received_date = date.today()
    db.commit()
    db.refresh(row)
    return {
        "success": True,
        "message": f"{row.document_type} received by {received_by}",
        "status": next_status,
        "received_by": row.received_by
    }


@router.post("/infra/{infra_id}/dispatch", summary="Dispatch STN/SRN item from Warehouse")
def dispatch_infra_item(
    infra_id: int,
    payload: Optional[InfraDispatchRequest] = None,
    db: Session = Depends(get_project_db)
):
    from app.models.commercial_project import IndusProjectInfra

    row = db.query(IndusProjectInfra).filter(IndusProjectInfra.infrastructure_management_id == infra_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Infra item not found")

    if payload:
        if payload.transport_name:
            row.transport_name = payload.transport_name
        if payload.vehicle_number:
            row.vehicle_number = payload.vehicle_number
        if payload.driver_name:
            row.driver_name = payload.driver_name
        if payload.driver_number:
            row.driver_number = payload.driver_number
        if payload.status:
            row.status = payload.status
        else:
            row.status = "Dispatched"
    else:
        row.status = "Dispatched"

    db.commit()
    db.refresh(row)
    return {
        "success": True,
        "message": f"{row.document_type} dispatched successfully",
        "status": row.status
    }
