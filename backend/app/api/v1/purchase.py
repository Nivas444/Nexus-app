import os
import logging
from typing import Optional, List, Dict, Any
from fastapi import APIRouter, Depends, Query, Path, status, HTTPException, BackgroundTasks, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.cache import operational_data_cache
from app.db.session import get_db, get_project_db, SessionLocal
from app.models.purchase import Purchase
from app.services.purchase_service import PurchaseService
from app.services.po_pdf_service import PurchaseOrderPdfService
from app.schemas.purchase import (
    PurchaseRequestCreate,
    PurchaseRequestUpdate,
    PurchaseRequestResponse,
    PurchaseRequestListResponse,
    SelectSuppliersRequest,
    PurchaseCreate,
    PurchaseUpdate,
    PurchaseResponse,
    PurchaseListResponse,
    PurchaseTermsRequest,
    PurchaseTransportRequest,
    PurchaseUploadDocumentsRequest,
    TransportPaymentRequest,
    MinTransportSubmitRequest,
    AccountPurchaseCreate
)

router = APIRouter(prefix="/purchase", tags=["Purchase Module"])

# =============================================================================
# PR ENDPOINTS
# =============================================================================

@router.get("/pr", response_model=PurchaseRequestListResponse, summary="List Purchase Requests")
def list_purchase_requests(db: Session = Depends(get_db)):
    def _load():
        service = PurchaseService(db)
        items = [PurchaseRequestResponse.model_validate(i).model_dump() for i in service.get_pr_list()]
        return {"success": True, "total": len(items), "items": items}
    return operational_data_cache.get_or_set("purchase:pr:list", _load, ttl=20.0)

@router.post("/pr", response_model=PurchaseRequestResponse, status_code=status.HTTP_201_CREATED, summary="Create PR Item")
def create_purchase_request(data: PurchaseRequestCreate, db: Session = Depends(get_db)):
    service = PurchaseService(db)
    res = service.create_pr(data)
    operational_data_cache.invalidate_prefix("purchase:pr")
    return res

@router.put("/pr/{pr_id}", response_model=PurchaseRequestResponse, summary="Update PR Item")
def update_purchase_request(
    pr_id: int = Path(..., ge=1),
    data: PurchaseRequestUpdate = None,
    expected_updated_at: Optional[str] = Query(None, description="Optional optimistic concurrency version timestamp"),
    db: Session = Depends(get_db),
):
    service = PurchaseService(db)
    if expected_updated_at:
        from app.models.purchase import PurchaseRequest
        existing = db.query(PurchaseRequest).filter(PurchaseRequest.id == pr_id).first()
        if existing and existing.updated_at and existing.updated_at.isoformat() != expected_updated_at:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This Purchase Request was modified by another user. Please refresh before saving.",
            )
    res = service.update_pr(pr_id, data)
    operational_data_cache.invalidate_prefix("purchase:pr")
    return res

@router.post("/pr/select-suppliers", response_model=PurchaseRequestListResponse, summary="Select up to 3 suppliers for PR items")
def select_suppliers_for_pr(payload: SelectSuppliersRequest, db: Session = Depends(get_db)):
    service = PurchaseService(db)
    items = service.select_suppliers(payload)
    operational_data_cache.invalidate_prefix("purchase:")
    return {"success": True, "total": len(items), "items": items}


# =============================================================================
# RFQ ENDPOINTS
# =============================================================================

@router.get("/rfq", response_model=PurchaseListResponse, summary="List RFQ Records")
def list_rfq_records(db: Session = Depends(get_db)):
    def _load():
        service = PurchaseService(db)
        items = [PurchaseResponse.model_validate(i).model_dump() for i in service.get_rfq_list()]
        return {"success": True, "total": len(items), "items": items}
    return operational_data_cache.get_or_set("purchase:rfq:list", _load, ttl=20.0)

@router.post("/rfq/terms", response_model=PurchaseResponse, summary="Save Transportation Scope and Payment Terms")
def save_rfq_terms(payload: PurchaseTermsRequest, db: Session = Depends(get_db)):
    service = PurchaseService(db)
    res = service.save_rfq_terms(payload)
    operational_data_cache.invalidate_prefix("purchase:")
    return res


# =============================================================================
# PO ENDPOINTS
# =============================================================================

@router.get("/po", response_model=PurchaseListResponse, summary="List PO Records")
def list_po_records(
    include_documents: bool = Query(False, description="Include large base64 PDF document columns"),
    db: Session = Depends(get_db),
):
    if include_documents:
        service = PurchaseService(db)
        items = service.get_po_list(include_documents=True)
        return {"success": True, "total": len(items), "items": items}
    def _load():
        service = PurchaseService(db)
        items = [PurchaseResponse.model_validate(i).model_dump() for i in service.get_po_list(include_documents=False)]
        return {"success": True, "total": len(items), "items": items}
    return operational_data_cache.get_or_set("purchase:po:list:nodocs", _load, ttl=20.0)

@router.get("/po/{po_id}", response_model=PurchaseResponse, summary="Get PO Record by ID")
def get_po_record(po_id: int = Path(..., ge=1), db: Session = Depends(get_db)):
    service = PurchaseService(db)
    return service.get_po_by_id(po_id)

@router.put("/po/{po_id}/status", response_model=PurchaseResponse, summary="Update PO Status")
def update_po_status(
    po_id: int = Path(..., ge=1),
    new_status: str = Query(...),
    expected_updated_at: Optional[str] = Query(None, description="Optional optimistic concurrency version timestamp"),
    db: Session = Depends(get_db),
):
    service = PurchaseService(db)
    if expected_updated_at:
        existing = service.get_po_by_id(po_id)
        if existing.updated_at and existing.updated_at.isoformat() != expected_updated_at:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This Purchase Order was modified by another user. Please refresh before saving.",
            )
    res = service.update_po_status(po_id, new_status)
    operational_data_cache.invalidate_prefix("purchase:po")
    return res

@router.post("/po/{po_id}/transport-details", response_model=PurchaseResponse, summary="Save Transport Details & GST Categories")
def save_po_transport_details(po_id: int = Path(..., ge=1), data: PurchaseTransportRequest = None, db: Session = Depends(get_db)):
    service = PurchaseService(db)
    return service.save_transport_details(po_id, data)

@router.post("/po/{po_id}/upload-documents", response_model=PurchaseResponse, summary="Upload Invoice and LR Documents")
def upload_po_documents(po_id: int = Path(..., ge=1), data: PurchaseUploadDocumentsRequest = None, db: Session = Depends(get_db)):
    service = PurchaseService(db)
    return service.upload_documents(po_id, data)

@router.get("/po/{po_id}/document/{doc_type}", summary="Download Invoice or LR Document")
def download_po_document(po_id: int = Path(..., ge=1), doc_type: str = Path(..., description="invoice or lr"), db: Session = Depends(get_db)):
    service = PurchaseService(db)
    return service.get_document(po_id, doc_type)


# =============================================================================
# PO PDF GENERATION ENDPOINTS (ASYNC BACKGROUND TASK)
# =============================================================================

logger = logging.getLogger(__name__)

def background_generate_po_pdf(po_id: int):
    """Executes asynchronous PO PDF generation in background without blocking the UI."""
    db = SessionLocal()
    try:
        po = db.query(Purchase).filter(Purchase.id == po_id).first()
        if not po:
            logger.warning(f"Async PO PDF generation: PO #{po_id} not found in DB.")
            return

        service = PurchaseOrderPdfService(db)
        pdf_bytes = service.generate_po_pdf(po_id)

        safe_po_no = (po.po_no or f"PO-{po.id}").replace("/", "_").replace("\\", "_")
        rel_dir = os.path.join("frontend", "assets", "generated_pdfs")
        os.makedirs(rel_dir, exist_ok=True)
        filename = f"PO_{safe_po_no}.pdf"
        file_path = os.path.join(rel_dir, filename)

        import base64
        with open(file_path, "wb") as f:
            f.write(pdf_bytes)

        # Store complete base64 data URL in po_document column of nexus_purchase.purchase
        pdf_b64 = base64.b64encode(pdf_bytes).decode('utf-8')
        po.po_document = f"data:application/pdf;base64,{pdf_b64}"
        po.pdf_status = "Generated"
        db.commit()
        logger.info(f"Successfully generated PO PDF for PO #{po_id} at {file_path}")
    except Exception as e:
        logger.error(f"Error in async PO PDF generation for PO #{po_id}: {e}", exc_info=True)
        try:
            po = db.query(Purchase).filter(Purchase.id == po_id).first()
            if po:
                po.pdf_status = "Failed"
                db.commit()
        except Exception:
            pass
    finally:
        db.close()


class TriggerPoPdfRequest(BaseModel):
    po_id: Optional[Any] = None
    po_no: Optional[str] = None
    pr_no: Optional[str] = None
    vendor_name: Optional[str] = None


@router.post("/po/{po_id}/generate-pdf", summary="Trigger Asynchronous PO PDF Generation")
def trigger_po_pdf_generation(
    po_id: int = Path(..., ge=1),
    background_tasks: BackgroundTasks = None,
    db: Session = Depends(get_db)
):
    service = PurchaseService(db)
    po = service.get_po_by_id(po_id)

    # Prevent duplicate generation if already generating
    if po.pdf_status == "Generating":
        return {
            "success": True,
            "status": "Generating",
            "message": "PO PDF generation is already in progress",
            "po_id": po.id,
            "po_no": po.po_no
        }

    po.pdf_status = "Generating"
    db.commit()

    if background_tasks is not None:
        background_tasks.add_task(background_generate_po_pdf, po.id)
    else:
        background_generate_po_pdf(po.id)

    return {
        "success": True,
        "status": "Generating",
        "message": "PO PDF generation started in background",
        "po_id": po.id,
        "po_no": po.po_no
    }


@router.post("/po/trigger-pdf", summary="Trigger PO PDF Generation by PO or PR identifier")
def trigger_po_pdf_by_identifier(
    payload: TriggerPoPdfRequest,
    background_tasks: BackgroundTasks = None,
    db: Session = Depends(get_db)
):
    service = PurchaseService(db)
    po = service.find_or_create_po(
        po_id=payload.po_id,
        po_no=payload.po_no,
        pr_no=payload.pr_no,
        vendor_name=payload.vendor_name
    )

    if po.pdf_status == "Generating":
        return {
            "success": True,
            "status": "Generating",
            "message": "PO PDF generation is already in progress",
            "po_id": po.id,
            "po_no": po.po_no
        }

    po.pdf_status = "Generating"
    db.commit()

    if background_tasks is not None:
        background_tasks.add_task(background_generate_po_pdf, po.id)
    else:
        background_generate_po_pdf(po.id)

    return {
        "success": True,
        "status": "Generating",
        "message": "PO PDF generation started in background",
        "po_id": po.id,
        "po_no": po.po_no
    }


@router.get("/po/{po_id}/pdf-status", summary="Check PO PDF Generation Status")
def check_po_pdf_status(po_id: int = Path(..., ge=1), db: Session = Depends(get_db)):
    service = PurchaseService(db)
    po = service.get_po_by_id(po_id)
    return {
        "success": True,
        "po_id": po.id,
        "po_no": po.po_no,
        "pdf_status": po.pdf_status or "Pending",
        "po_document": po.po_document
    }


@router.get("/po/{po_id}/pdf", summary="Download or Stream Generated PO PDF")
def download_or_stream_po_pdf(po_id: int = Path(..., ge=1), db: Session = Depends(get_db)):
    service = PurchaseService(db)
    po = service.get_po_by_id(po_id)
    safe_po_no = (po.po_no or f"PO-{po.id}").replace("/", "_").replace("\\", "_")
    file_path = os.path.join("frontend", "assets", "generated_pdfs", f"PO_{safe_po_no}.pdf")

    content = None
    if os.path.exists(file_path):
        with open(file_path, "rb") as f:
            content = f.read()
    else:
        pdf_service = PurchaseOrderPdfService(db)
        content = pdf_service.generate_po_pdf(po_id)
        os.makedirs(os.path.dirname(file_path), exist_ok=True)
        with open(file_path, "wb") as f:
            f.write(content)
        po.po_document = f"/assets/generated_pdfs/PO_{safe_po_no}.pdf"
        po.pdf_status = "Generated"
        db.commit()

    return Response(
        content=content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="Purchase_Order_{safe_po_no}.pdf"',
            "Access-Control-Expose-Headers": "Content-Disposition"
        }
    )


# =============================================================================
# ACCOUNTS DB INTEGRATION (Payment & Purchase Tables)
# =============================================================================

@router.post("/transport-payment", summary="Submit Transport Payment to Accounts DB")
def submit_transport_payment(payload: TransportPaymentRequest, db: Session = Depends(get_db)):
    """
    Saves transport payment details into PostgreSQL `nexus_accounts.payment` table.
    Sets expense_type = 'Transport Charges'.
    """
    service = PurchaseService(db)
    return service.save_transport_payment(payload)


@router.post("/min/transport-details", summary="Save MIN Transport & Payment Details")
def save_min_transport_details(payload: MinTransportSubmitRequest, db: Session = Depends(get_db)):
    """
    Saves MIN transport details into `nexus_admin.transport` (up to whatsapp number)
    and payment details (amount, advance payment, partial payment boolean) into `nexus_accounts.payment`.
    """
    service = PurchaseService(db)
    return service.save_min_transport_details(payload)


@router.get("/inventory/stock-qty", summary="Get Stock Qty from nexus_inventory.inventry")
def get_inventory_stock_qty(db: Session = Depends(get_db)):
    """
    Returns mapping of material description / doc_no to new_stock_qty from `nexus_inventory.inventry`.
    """
    from sqlalchemy import text
    rows = db.execute(text("SELECT doc_no, new_stock_qty FROM nexus_inventory.inventry ORDER BY inventry_id DESC;")).fetchall()
    stock_map = {}
    for r in rows:
        key = (r[0] or "").strip().lower()
        if key and key not in stock_map:
            stock_map[key] = float(r[1] or 0)
    return {"success": True, "stock": stock_map}


@router.post("/payment", summary="Sync Purchase Payment into Accounts DB")
def sync_purchase_payment(payload: AccountPurchaseCreate, db: Session = Depends(get_db)):
    """
    Upserts purchase record into PostgreSQL `nexus_accounts.purchase` table.
    Links partial_payment to the paid amount column.
    """
    service = PurchaseService(db)
    return service.sync_account_purchase(payload)


@router.get("/payment", summary="List Purchase Records from Accounts DB")
def list_account_purchases(db: Session = Depends(get_db)):
    """
    Retrieves purchase records stored in PostgreSQL `nexus_accounts.purchase`.
    """
    service = PurchaseService(db)
    items = service.get_account_purchases()
    return {"success": True, "total": len(items), "items": items}


@router.post("/min/generate-merged-delivery-challan-pdf", summary="Generate Merged Delivery Challan PDF for Multiple MIN Rows")
def generate_merged_delivery_challan_pdf(
    payload: Dict[str, Any],
    db: Session = Depends(get_db)
):
    """
    Generates individual Delivery Challan (and conditional E-Way Bill) PDFs for each
    selected MIN row and merges them into one combined PDF.
    """
    from app.services.delivery_challan_pdf_service import DeliveryChallanPdfService
    records = (payload or {}).get("records") or []
    if not isinstance(records, list) or len(records) == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="records list is required")
    try:
        service = DeliveryChallanPdfService(db)
        return service.generate_merged_delivery_challans(records)
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        logger.error(f"Error generating merged delivery challan PDF: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to generate merged delivery challan PDF: {str(e)}"
        )


@router.post("/min/{min_id}/generate-delivery-challan-pdf", summary="Generate Delivery Challan & E-Way Bill PDF")
def generate_delivery_challan_pdf(
    min_id: str,
    payload: Optional[Dict[str, Any]] = None,
    regenerate: bool = Query(True, description="Force regeneration"),
    db: Session = Depends(get_db)
):
    """
    Generates Delivery Challan and conditional E-Way Bill PDF:
    - If E-Way Bill toggle is enabled: generates E-Way Bill and merges both into a single combined PDF.
    - If E-Way Bill toggle is disabled: generates only the Delivery Challan PDF.
    - Always regenerates latest content and calculations dynamically.
    """
    from app.services.delivery_challan_pdf_service import DeliveryChallanPdfService
    try:
        service = DeliveryChallanPdfService(db)
        result = service.generate_delivery_challan_and_ewaybill(
            min_id=min_id,
            min_payload=payload,
            regenerate=regenerate
        )
        return result
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        logger.error(f"Error generating delivery challan PDF: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to generate delivery challan PDF: {str(e)}"
        )


@router.get("/min/{min_id}/delivery-challan-pdf", summary="Preview or Download Delivery Challan PDF")
def download_delivery_challan_pdf(
    min_id: str,
    doc_no: Optional[str] = Query(None),
    download: bool = Query(False, description="Whether to trigger file download (attachment) or inline preview"),
    db: Session = Depends(get_db)
):
    """
    Previews (inline) or downloads (attachment) the combined or single Delivery Challan PDF for the specified MIN record.
    """
    import re
    import tempfile
    from app.services.delivery_challan_pdf_service import _DC_PDF_CACHE

    clean_doc = (doc_no or min_id or "Delivery_Challan").replace('/', '_')
    fname = f"Delivery_Challan_{clean_doc}.pdf"
    if download:
        headers = {"Content-Disposition": f'attachment; filename="{fname}"'}
    else:
        headers = {"Content-Disposition": "inline"}

    # 1. Check in-memory cache first
    if doc_no and doc_no in _DC_PDF_CACHE:
        return Response(content=_DC_PDF_CACHE[doc_no], media_type="application/pdf", headers=headers)
    if min_id in _DC_PDF_CACHE:
        return Response(content=_DC_PDF_CACHE[min_id], media_type="application/pdf", headers=headers)

    # 2. Check temp dir
    temp_dir = os.path.join(tempfile.gettempdir(), "nexus_generated_pdfs")
    if os.path.exists(temp_dir):
        cand = os.path.join(temp_dir, fname)
        if os.path.exists(cand):
            return FileResponse(cand, media_type="application/pdf", headers=headers)
        for f in os.listdir(temp_dir):
            if f.startswith("Delivery_Challan_") and f.endswith(".pdf"):
                if clean_doc in f or min_id in f:
                    return FileResponse(os.path.join(temp_dir, f), media_type="application/pdf", headers=headers)

    # 3. Check legacy frontend/assets/generated_pdfs if present
    legacy_dir = os.path.join("frontend", "assets", "generated_pdfs")
    if os.path.exists(legacy_dir):
        cand = os.path.join(legacy_dir, fname)
        if os.path.exists(cand):
            return FileResponse(cand, media_type="application/pdf", headers=headers)

    # 4. Generate on-the-fly if not found
    from app.services.delivery_challan_pdf_service import DeliveryChallanPdfService
    service = DeliveryChallanPdfService(db)
    result = service.generate_delivery_challan_and_ewaybill(
        min_id=min_id,
        min_payload={'document_no': doc_no} if doc_no else None,
        regenerate=True
    )
    if doc_no and doc_no in _DC_PDF_CACHE:
        return Response(content=_DC_PDF_CACHE[doc_no], media_type="application/pdf", headers=headers)
    if min_id in _DC_PDF_CACHE:
        return Response(content=_DC_PDF_CACHE[min_id], media_type="application/pdf", headers=headers)

    target_path = os.path.join(temp_dir, fname)
    if os.path.exists(target_path):
        return FileResponse(target_path, media_type="application/pdf", headers=headers)

    raise HTTPException(status_code=404, detail="Delivery Challan PDF not found")


@router.get("/lr-document", summary="Get stored LR Document from DB")
def get_stored_lr_document(po_no: Optional[str] = Query(None), db: Session = Depends(get_db)):
    """
    Retrieves stored LR document (PDF Data URI / URL) from purchase database.
    """
    try:
        if po_no:
            row = db.execute(text("SELECT lr_documents FROM nexus_purchase.purchase WHERE po_no = :po_no AND lr_documents IS NOT NULL LIMIT 1"), {"po_no": po_no}).fetchone()
        else:
            row = db.execute(text("SELECT lr_documents FROM nexus_purchase.purchase WHERE lr_documents IS NOT NULL LIMIT 1")).fetchone()
        if row and row[0]:
            return {"success": True, "lr_document": str(row[0])}
    except Exception as e:
        logger.warning(f"Error reading LR document from DB: {e}")

    fallback = "data:application/pdf;base64,JVBERi0xLjQKJcTl8uXrp/Og0MTGCjQgMCBvYmoKPDwgL0xlbmd0aCA0OSAvRmlsdGVyIC9GbGF0ZURlY29kZSA+PgpzdHJlYW0KeJwrVAgwsFBIVMhIzMsvVUjOz1NQCEssUSguKUgsKklNysxLT1UIzUstS80r0VAvAQC9cw9KCmVuZHN0cmVhbQplbmRvYmoK"
    return {"success": True, "lr_document": fallback}


@router.get("/mrn/materials", summary="Get completed project materials where MIN Qty > JMS Qty for WH MRN")
def get_mrn_project_materials(
    project_db: Session = Depends(get_project_db),
    master_db: Session = Depends(get_db),
):
    """
    Fetches materials from Project Login -> Active Projects where:
    - Project status is Completed
    - MIN Qty > JMS Qty
    Returns flat rows for WH MRN table.
    """
    try:
        from app.models.commercial_project import TelecomProject
        from app.services.commercial_project_service import CommercialProjectService
        from app.api.v1.commercial_project import _build_project_lookup_maps

        # Map completed projects from telecom_project
        completed_by_po_site = {}
        completed_by_po = {}
        completed_by_site = {}
        proj_rows = project_db.query(TelecomProject).all()
        for p in proj_rows:
            st = str(p.project_status or "").strip().lower()
            if st != "completed":
                continue
            pk = str(p.po_no or "").strip().lower()
            sk = str(p.site_id or "").strip().lower()
            if pk and sk:
                completed_by_po_site[(pk, sk)] = p
            if pk and pk not in completed_by_po:
                completed_by_po[pk] = p
            if sk and sk not in completed_by_site:
                completed_by_site[sk] = p

        if not completed_by_po_site and not completed_by_po and not completed_by_site:
            return {"success": True, "materials": []}

        by_po_site, by_po = _build_project_lookup_maps(project_db, master_db)
        service = CommercialProjectService(project_db)
        all_mats = service.get_project_materials(master_db=master_db)

        materials = []
        for m in all_mats:
            pk = str(m.get("poNo") or "").strip().lower()
            sk = str(m.get("siteId") or "").strip().lower()
            comp_proj = completed_by_po_site.get((pk, sk)) or completed_by_po.get(pk) or completed_by_site.get(sk)
            if not comp_proj:
                continue

            min_qty = float(m.get("raw_min") or 0)
            jms_qty = float(m.get("raw_jms") or 0)
            if min_qty <= jms_qty:
                continue

            pinfo = by_po_site.get((pk, sk)) or by_po.get(pk) or {}
            qty_diff = round(min_qty - jms_qty, 2)
            rate_val = round(float(m.get("raw_rate") or 0), 2)
            amount_val = round(qty_diff * rate_val, 2)

            materials.append({
                "id": f"wm-mrn-{m.get('materialManagementId') or m.get('id')}",
                "materialManagementId": m.get("materialManagementId"),
                "poNo": m.get("poNo") or comp_proj.po_no or "",
                "submittedBy": m.get("requestBy") or "",
                "projectManager": pinfo.get("project_manager") or comp_proj.responsible or "",
                "siteId": m.get("siteId") or comp_proj.site_id or "",
                "siteName": m.get("siteName") or pinfo.get("site_name") or comp_proj.site_name or "",
                "projectId": m.get("projectId") or pinfo.get("project_code") or comp_proj.project_code or comp_proj.po_no or "",
                "projectType": m.get("projectType") or comp_proj.project_type or "",
                "subProjectType": m.get("subProjectType") or comp_proj.sub_project_type or "",
                "materialDescription": m.get("materialsDescription") or m.get("materialName") or "",
                "uom": m.get("uom") or "Nos",
                "minQty": round(min_qty, 2),
                "jmsQty": round(jms_qty, 2),
                "qty": qty_diff,
                "rate": rate_val,
                "amount": amount_val,
            })

        return {"success": True, "materials": materials}
    except Exception as e:
        logger.warning(f"Error fetching MRN project materials: {e}")
        return {"success": False, "materials": [], "error": str(e)}




