"""
Real-Database End-to-End Verification Suite for Customer Data Isolation
in Master -> Customer across all 5 sub-pages:
  1. Site
  2. GBP (GBPA)
  3. Infra
  4. Projects
  5. ESH

Runs against the real FastAPI app and real Supabase PostgreSQL database.
Creates two temporary customers (Customer A and Customer B), verifies strict
isolation, bulk upload stamping, cross-customer 403 rejection, 404 invalid
customer rejection, and cleans up all temporary rows in finally.
"""

import io
import uuid
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.main import app
from app.db.session import SessionLocal
from app.core.security import login_rate_limiter
from app.models.customer import Customer, CustomerContact
from app.models.indus_site import IndusSiteDetails
from app.models.indus_gbpa import IndusCustomerGbpa
from app.models.indus_infra import IndusCustomerInfra
from app.models.indus_project import IndusCustomerProjectType
from app.models.indus_esh import IndusEshDetails

client = TestClient(app)
_CACHED_MASTER_HEADERS = None


def _get_real_master_auth_headers():
    """Authenticate via real /api/v1/auth/login endpoint to obtain a valid Master JWT."""
    global _CACHED_MASTER_HEADERS
    if _CACHED_MASTER_HEADERS is not None:
        return _CACHED_MASTER_HEADERS
    login_rate_limiter.reset("testclient:master@nexus.com")
    res = client.post("/api/v1/auth/login", json={"email": "master@nexus.com", "password": "master123"})
    assert res.status_code == 200, f"Master login failed: {res.status_code} {res.text}"
    token = res.json()["user"]["token"]
    _CACHED_MASTER_HEADERS = {"Authorization": f"Bearer {token}"}
    return _CACHED_MASTER_HEADERS


def _create_temp_customer(db, tag: str) -> Customer:
    cust = Customer(
        customer_code=f"ISO-{tag[:8]}",
        customer_name=f"Isolation Test Customer {tag}",
        legal_name=f"Isolation Test Customer {tag} Pvt Ltd",
        business_type="Projects",
        status="Active",
    )
    db.add(cust)
    db.commit()
    db.refresh(cust)
    return cust


def test_unauthenticated_requests_rejected():
    """Verify JWT/RBAC authentication is still enforced on all 5 customer sub-page endpoints."""
    for url in [
        "/api/v1/customer/indus/sites",
        "/api/v1/customer/indus/gbpa",
        "/api/v1/customer/indus/infra",
        "/api/v1/customer/indus/projects",
        "/api/v1/customer/indus/esh",
    ]:
        res = client.get(url)
        assert res.status_code == 401, f"Expected 401 for unauthenticated GET {url}, got {res.status_code}"


def test_existing_production_customer_preserved():
    """Verify existing production customer_id=7 (Indus Towers Ltd) still has its backfilled records."""
    headers = _get_real_master_auth_headers()
    for label, url in [
        ("sites", "/api/v1/customer/indus/sites?customer_id=7"),
        ("gbpa", "/api/v1/customer/indus/gbpa?customer_id=7"),
        ("infra", "/api/v1/customer/indus/infra?customer_id=7"),
        ("projects", "/api/v1/customer/indus/projects?customer_id=7"),
        ("esh", "/api/v1/customer/indus/esh?customer_id=7"),
    ]:
        res = client.get(url, headers=headers)
        assert res.status_code == 200, f"{label} failed: {res.status_code} {res.text}"
        data = res.json()
        assert data["total"] > 0, f"Expected existing production records for customer_id=7 on {label}"


def test_nonexistent_customer_id_rejected_with_404():
    """Verify invalid customer_id is rejected with 404 (never falls back to dummy/Indus data)."""
    headers = _get_real_master_auth_headers()
    for url in [
        "/api/v1/customer/indus/sites?customer_id=999999999",
        "/api/v1/customer/indus/gbpa?customer_id=999999999",
        "/api/v1/customer/indus/infra?customer_id=999999999",
        "/api/v1/customer/indus/projects?customer_id=999999999",
        "/api/v1/customer/indus/esh?customer_id=999999999",
    ]:
        res = client.get(url, headers=headers)
        assert res.status_code == 404, f"Expected 404 for {url}, got {res.status_code}: {res.text}"


def test_full_customer_data_isolation_across_all_five_subpages():
    """
    End-to-end real-DB test:
      1. Create Customer A and Customer B -> both start with 0 records across all 5 sub-pages.
      2. Create 1 manual record per sub-page for Customer A -> A sees 1, B sees 0.
      3. Create Infra record with identical description for Customer B -> succeeds (no cross-customer 409).
      4. Bulk-upload CSV for Site, GBPA, Infra under Customer A -> stamped with Customer A, invisible to B.
      5. Cross-customer GET/PUT/DELETE from Customer B on Customer A's records -> rejected with 403 Forbidden.
      6. Clean up all created child rows and temporary customers in finally.
    """
    headers = _get_real_master_auth_headers()
    tag = uuid.uuid4().hex[:8].upper()
    db = SessionLocal()
    cust_a = None
    cust_b = None

    try:
        cust_a = _create_temp_customer(db, f"A-{tag}")
        cust_b = _create_temp_customer(db, f"B-{tag}")
        cid_a = cust_a.customer_id
        cid_b = cust_b.customer_id

        # 1. New customers MUST start with 0 records across all 5 sub-pages
        endpoints = [
            ("sites", "/api/v1/customer/indus/sites"),
            ("gbpa", "/api/v1/customer/indus/gbpa"),
            ("infra", "/api/v1/customer/indus/infra"),
            ("projects", "/api/v1/customer/indus/projects"),
            ("esh", "/api/v1/customer/indus/esh"),
        ]
        for label, base_url in endpoints:
            for cid in (cid_a, cid_b):
                r = client.get(f"{base_url}?customer_id={cid}", headers=headers)
                assert r.status_code == 200, f"Initial GET {label} failed: {r.text}"
                assert r.json()["total"] == 0, f"New customer {cid} should have 0 {label} records, got {r.json()['total']}"

        # 2. Manual POST on all 5 sub-pages for Customer A
        # 2a. Site
        r_site = client.post(
            "/api/v1/customer/indus/sites",
            headers=headers,
            json={
                "customer_id": cid_a,
                "customer_name": cust_a.customer_name,
                "site_code": f"ISO-SITE-{tag}",
                "site_name": f"Isolation Site {tag}",
                "tower_type": "GBT",
                "status": "Active",
            },
        )
        assert r_site.status_code == 201, f"Site create failed: {r_site.text}"
        site_id_a = r_site.json()["site_id"]
        assert r_site.json()["customer_id"] == cid_a

        # 2b. GBPA
        r_gbpa = client.post(
            "/api/v1/customer/indus/gbpa",
            headers=headers,
            json={
                "customer_id": cid_a,
                "customer_name": cust_a.customer_name,
                "item_code": f"ISO-GBPA-{tag}",
                "item_name": f"Isolation GBPA Item {tag}",
                "item_type": "Capex",
                "uom": "Nos",
                "rate": "100.00",
                "status": "Active",
            },
        )
        assert r_gbpa.status_code == 201, f"GBPA create failed: {r_gbpa.text}"
        gbpa_id_a = r_gbpa.json()["item_id"]
        assert r_gbpa.json()["customer_id"] == cid_a

        # 2c. Infra
        shared_infra_desc = f"Isolation Shared Infra Desc {tag}"
        r_infra = client.post(
            "/api/v1/customer/indus/infra",
            headers=headers,
            json={
                "customer_id": cid_a,
                "customer_name": cust_a.customer_name,
                "infra_category": "Power",
                "infra_description": shared_infra_desc,
                "uom": "Nos",
                "status": "Active",
            },
        )
        assert r_infra.status_code == 201, f"Infra create failed: {r_infra.text}"
        infra_id_a = r_infra.json()["item_infrastructure_detail_id"]
        assert r_infra.json()["customer_id"] == cid_a

        # 2d. Projects
        r_proj = client.post(
            "/api/v1/customer/indus/projects",
            headers=headers,
            json={
                "customer_id": cid_a,
                "customer_name": cust_a.customer_name,
                "company_name": cust_a.customer_name,
                "project_type": "New Build",
                "sub_project_type": f"ISO-SubProj-{tag}",
                "upgradation_type": "Major",
                "tat": "30 Days",
                "status": "Active",
            },
        )
        assert r_proj.status_code == 201, f"Project create failed: {r_proj.text}"
        proj_id_a = r_proj.json().get("project_type_id") or r_proj.json().get("id")
        assert proj_id_a is not None
        assert r_proj.json()["customer_id"] == cid_a

        # 2e. ESH
        r_esh = client.post(
            "/api/v1/customer/indus/esh",
            headers=headers,
            json={
                "customer_id": cid_a,
                "companyName": cust_a.customer_name,
                "name": f"Isolation Trainee {tag}",
                "employeeType": "On-Roll",
                "trainingType": "CHCTE",
                "status": "Active",
            },
        )
        assert r_esh.status_code == 201, f"ESH create failed: {r_esh.text}"
        esh_id_a = r_esh.json()["id"]
        assert r_esh.json()["customer_id"] == cid_a

        # Verify Customer A sees 1 record on all 5 sub-pages, Customer B sees 0
        for label, base_url in endpoints:
            ra = client.get(f"{base_url}?customer_id={cid_a}", headers=headers)
            rb = client.get(f"{base_url}?customer_id={cid_b}", headers=headers)
            assert ra.status_code == 200 and ra.json()["total"] == 1, f"Customer A {label} expected 1, got {ra.text}"
            assert rb.status_code == 200 and rb.json()["total"] == 0, f"Customer B {label} expected 0, got {rb.text}"

        # 3. Customer B can create an Infra record with the same description as Customer A
        r_infra_b = client.post(
            "/api/v1/customer/indus/infra",
            headers=headers,
            json={
                "customer_id": cid_b,
                "customer_name": cust_b.customer_name,
                "infra_category": "Power",
                "infra_description": shared_infra_desc,
                "uom": "Nos",
                "status": "Active",
            },
        )
        assert r_infra_b.status_code == 201, f"Customer B Infra create should not conflict with Customer A: {r_infra_b.text}"
        assert r_infra_b.json()["customer_id"] == cid_b

        # 4. Bulk upload isolation (Sites with WH ID & District + duplicate rejection, GBPA, Infra) for Customer A
        site_csv = (
            "Site ID,WH ID,Site Name,Tower Type,District,Town,Site Address,Lattitude,Longtitude,Transport Zone,FSE Name,AOM Name\n"
            f"ISO-BS1-{tag},WH-101,Bulk Site 1 {tag},GBT,Chennai,Guindy,Addr 1,13.01,80.21,Zone A,FSE One,AOM One\n"
            f"ISO-BS2-{tag},WH-202,Bulk Site 2 {tag},RTT,Coimbatore,Peelamedu,Addr 2,11.02,77.01,Zone B,FSE Two,AOM Two\n"
        )
        r_bs = client.post(
            "/api/v1/customer/indus/sites/bulk-upload",
            headers=headers,
            data={"customer_id": str(cid_a), "customer_name": cust_a.customer_name},
            files={"file": ("sites.csv", io.BytesIO(site_csv.encode("utf-8")), "text/csv")},
        )
        assert r_bs.status_code == 200, f"Site bulk upload failed: {r_bs.text}"
        assert r_bs.json()["imported_count"] == 2

        # Re-uploading the exact same Site file MUST be rejected with 409 (no duplicates)
        r_bs_dup = client.post(
            "/api/v1/customer/indus/sites/bulk-upload",
            headers=headers,
            data={"customer_id": str(cid_a), "customer_name": cust_a.customer_name},
            files={"file": ("sites.csv", io.BytesIO(site_csv.encode("utf-8")), "text/csv")},
        )
        assert r_bs_dup.status_code == 409, f"Duplicate Site bulk upload expected 409, got {r_bs_dup.status_code}: {r_bs_dup.text}"

        sites_a_resp = client.get(f"/api/v1/customer/indus/sites?customer_id={cid_a}&page_size=5000", headers=headers).json()
        assert sites_a_resp["total"] == 3
        bulk_site_1 = next((s for s in sites_a_resp["items"] if s["site_code"] == f"ISO-BS1-{tag}"), None)
        assert bulk_site_1 is not None, "Bulk Site 1 not found in GET sites"
        assert bulk_site_1["wh_id"] == "WH-101", f"Expected wh_id='WH-101', got {bulk_site_1['wh_id']}"
        assert bulk_site_1["district"] == "Chennai", f"Expected district='Chennai', got {bulk_site_1['district']}"
        assert client.get(f"/api/v1/customer/indus/sites?customer_id={cid_b}", headers=headers).json()["total"] == 0

        # 4b. Customer Contact Bulk Upload (Site_contacts-Template.xlsx schema) + duplicate rejection
        contact_csv = (
            "Name,Designation,Contact,Email,Status\n"
            f"Contact One {tag},FSE,9876543210,c1_{tag.lower()}@test.com,Active\n"
            f"Contact Two {tag},AOM,9876543211,c2_{tag.lower()}@test.com,Active\n"
        )
        r_cc = client.post(
            f"/api/v1/customers/{cid_a}/contacts/bulk-upload",
            headers=headers,
            data={"customer_name": cust_a.customer_name},
            files={"file": ("Site_contacts-Template.csv", io.BytesIO(contact_csv.encode("utf-8")), "text/csv")},
        )
        assert r_cc.status_code == 200, f"Customer Contact bulk upload failed: {r_cc.text}"
        assert r_cc.json()["imported_count"] == 2

        # Re-uploading same Customer Contact file MUST fail with 409
        r_cc_dup = client.post(
            f"/api/v1/customers/{cid_a}/contacts/bulk-upload",
            headers=headers,
            data={"customer_name": cust_a.customer_name},
            files={"file": ("Site_contacts-Template.csv", io.BytesIO(contact_csv.encode("utf-8")), "text/csv")},
        )
        assert r_cc_dup.status_code == 409, f"Duplicate Customer Contact upload expected 409, got {r_cc_dup.status_code}: {r_cc_dup.text}"

        cc_a = client.get(f"/api/v1/customers/{cid_a}/contact-details", headers=headers).json()
        cc_b = client.get(f"/api/v1/customers/{cid_b}/contact-details", headers=headers).json()
        assert cc_a["total"] == 2
        assert cc_b["total"] == 0

        gbpa_csv = (
            "Item Code,Item Name,ItemType,Item Description,Uom,Rate,HSN / SAC,HSN / SAC Code,Budget (%),Non-standard,Expenses,Materials,Infra\n"
            f"ISO-BG-{tag},Bulk GBPA {tag},Capex,Bulk Desc,Nos,50,HSN,9954,10,No,No,No,No\n"
        )
        r_bg = client.post(
            "/api/v1/customer/indus/gbpa/bulk-upload",
            headers=headers,
            data={"customer_id": str(cid_a), "customer_name": cust_a.customer_name},
            files={"file": ("gbpa.csv", io.BytesIO(gbpa_csv.encode("utf-8")), "text/csv")},
        )
        assert r_bg.status_code == 200, f"GBPA bulk upload failed: {r_bg.text}"
        assert client.get(f"/api/v1/customer/indus/gbpa?customer_id={cid_a}", headers=headers).json()["total"] == 2
        assert client.get(f"/api/v1/customer/indus/gbpa?customer_id={cid_b}", headers=headers).json()["total"] == 0

        infra_csv = (
            "Customer,Item Code,Item Categry,Item Description,Make,Uom,Commissioning,I - Map Entry\n"
            f"{cust_a.customer_name},ISO-BI-{tag},Tower,Bulk Infra {tag},MakeX,Nos,No,No\n"
        )
        r_bi = client.post(
            "/api/v1/customer/indus/infra/bulk-upload",
            headers=headers,
            data={"customer_id": str(cid_a), "customer_name": cust_a.customer_name},
            files={"file": ("infra.csv", io.BytesIO(infra_csv.encode("utf-8")), "text/csv")},
        )
        assert r_bi.status_code == 200, f"Infra bulk upload failed: {r_bi.text}"
        assert client.get(f"/api/v1/customer/indus/infra?customer_id={cid_a}", headers=headers).json()["total"] == 2
        assert client.get(f"/api/v1/customer/indus/infra?customer_id={cid_b}", headers=headers).json()["total"] == 1

        # 5. Cross-customer access attempts (Customer B trying to GET/PUT/DELETE Customer A's records -> 403)
        cross_targets = [
            ("site", f"/api/v1/customer/indus/sites/{site_id_a}", {"site_name": "Hacked"}),
            ("gbpa", f"/api/v1/customer/indus/gbpa/{gbpa_id_a}", {"item_name": "Hacked"}),
            ("infra", f"/api/v1/customer/indus/infra/{infra_id_a}", {"infra_category": "Hacked"}),
            ("project", f"/api/v1/customer/indus/projects/{proj_id_a}", {"tat": "1 Day"}),
            ("esh", f"/api/v1/customer/indus/esh/{esh_id_a}", {"name": "Hacked"}),
        ]
        for label, item_url, patch_body in cross_targets:
            r_get = client.get(f"{item_url}?customer_id={cid_b}", headers=headers)
            assert r_get.status_code == 403, f"Cross-customer GET {label} expected 403, got {r_get.status_code}: {r_get.text}"

            r_put = client.put(f"{item_url}?customer_id={cid_b}", headers=headers, json=patch_body)
            assert r_put.status_code == 403, f"Cross-customer PUT {label} expected 403, got {r_put.status_code}: {r_put.text}"

            r_del = client.delete(f"{item_url}?customer_id={cid_b}", headers=headers)
            assert r_del.status_code == 403, f"Cross-customer DELETE {label} expected 403, got {r_del.status_code}: {r_del.text}"

    finally:
        # Clean up ALL temporary test rows & temporary customers (never touch production rows)
        cleanup_cids = [c.customer_id for c in (cust_a, cust_b) if c is not None]
        if cleanup_cids:
            cleanup_names = [c.customer_name for c in (cust_a, cust_b) if c is not None and c.customer_name]
            if cleanup_names:
                db.query(CustomerContact).filter(CustomerContact.customer_name.in_(cleanup_names)).delete(synchronize_session=False)
            db.query(IndusSiteDetails).filter(IndusSiteDetails.customer_id.in_(cleanup_cids)).delete(synchronize_session=False)
            db.query(IndusCustomerGbpa).filter(IndusCustomerGbpa.customer_id.in_(cleanup_cids)).delete(synchronize_session=False)
            db.query(IndusCustomerInfra).filter(IndusCustomerInfra.customer_id.in_(cleanup_cids)).delete(synchronize_session=False)
            db.query(IndusCustomerProjectType).filter(IndusCustomerProjectType.customer_id.in_(cleanup_cids)).delete(synchronize_session=False)
            db.query(IndusEshDetails).filter(IndusEshDetails.customer_id.in_(cleanup_cids)).delete(synchronize_session=False)
            db.query(Customer).filter(Customer.customer_id.in_(cleanup_cids)).delete(synchronize_session=False)
            db.commit()
        db.close()
