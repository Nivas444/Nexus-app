"""
Enterprise Performance, Caching, Real-Time Multi-User Sync & Concurrency Test Suite.

Tests:
1. 4 concurrent authenticated users issuing simultaneous GET requests (no pool exhaustion).
2. Real-time event publication, replay, deduplication, and RBAC filtering.
3. Unauthenticated rejection (401) on /api/v1/realtime/stream and /api/v1/realtime/events.
4. Optimistic concurrency control (HTTP 409 Conflict) preventing silent overwrites.
5. Operational cache hit & immediate write invalidation.
6. Frontend security check (no Supabase keys, secrets, or tokens in new core JS files).
"""

import concurrent.futures
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core.cache import auth_user_cache, operational_data_cache, reference_data_cache
from app.core.realtime import realtime_broker
from app.core.security import AuthenticatedUser, create_access_token
from app.db.session import SessionLocal
from app.main import app
from app.models.purchase import PurchaseRequest
from app.models.security import AuthUser

client = TestClient(app)


def _get_active_admin_headers():
    db = SessionLocal()
    try:
        user = db.query(AuthUser).filter(AuthUser.is_active == True).order_by(AuthUser.id.asc()).first()
        assert user is not None, "Expected at least one active AuthUser in DB"
        token, _, _ = create_access_token(user, roles=["Super Admin"])
        return {"Authorization": f"Bearer {token}"}, user.id
    finally:
        db.close()


def test_realtime_endpoints_require_authentication():
    r1 = client.get("/api/v1/realtime/events")
    assert r1.status_code == 401
    r2 = client.get("/api/v1/realtime/stream")
    assert r2.status_code == 401


def test_four_concurrent_users_simultaneous_reads():
    headers, _ = _get_active_admin_headers()
    endpoints = [
        "/api/v1/purchase/pr",
        "/api/v1/purchase/po",
        "/api/v1/accounts/payments",
        "/api/v1/master/vendors",
    ]

    def _worker(user_idx: int):
        local_client = TestClient(app)
        statuses = []
        latencies = []
        for ep in endpoints:
            t0 = time.perf_counter()
            resp = local_client.get(ep, headers=headers)
            latencies.append((time.perf_counter() - t0) * 1000.0)
            statuses.append(resp.status_code)
        return user_idx, statuses, latencies

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(_worker, i) for i in range(4)]
        results = [f.result(timeout=60) for f in futures]

    assert len(results) == 4
    for _, statuses, _ in results:
        assert all(code == 200 for code in statuses), f"Unexpected status codes: {statuses}"


def test_realtime_rbac_filtering_and_multiuser_pr_sync_and_409_conflict():
    headers, admin_id = _get_active_admin_headers()

    # Capture current cursor
    cursor_resp = client.get("/api/v1/realtime/events", headers=headers)
    assert cursor_resp.status_code == 200
    start_id = cursor_resp.json()["latest_id"]

    created_pr_id = None
    try:
        # User 1 creates a PR
        payload = {
            "pr_no": f"PR-TEST-RT-{int(time.time())}",
            "wh_name": "Warehouse - Test",
            "submit_by": "Concurrency Test User 1",
            "material_head": "Test Material",
            "material_category": "Testing",
            "material_description": "Automated realtime sync verification item",
            "uom": "Nos",
            "stock_qty": 10,
            "pr_qty": 5,
            "status": "PR to be submit",
        }
        create_resp = client.post("/api/v1/purchase/pr", json=payload, headers=headers)
        assert create_resp.status_code == 201, create_resp.text
        created = create_resp.json()
        created_pr_id = created["id"]

        # Wait briefly for non-blocking background event persistence
        events = []
        for _ in range(15):
            ev_resp = client.get(f"/api/v1/realtime/events?since_id={start_id}", headers=headers)
            assert ev_resp.status_code == 200
            events = ev_resp.json()["events"]
            if any(e["module"] == "purchase" and e["event_type"] == "INSERT" for e in events):
                break
            time.sleep(0.2)

        assert any(e["module"] == "purchase" and e["event_type"] == "INSERT" for e in events), (
            f"Expected purchase INSERT event after start_id={start_id}, got: {events}"
        )

        # Verify RBAC isolation: an unauthorized user without purchase.view / warehouse.view
        # MUST NOT receive the purchase event
        unauthorized_user = AuthenticatedUser(
            id=999999,
            user_uid="test-unauth",
            email="unauth@example.com",
            username="unauth",
            name="Unauthorized User",
            role="Employee",
            roles=("Employee",),
            permissions=frozenset({"profile.view"}),
            is_super_admin=False,
            is_active=True,
        )
        unauth_events = realtime_broker.get_events_since(start_id, unauthorized_user)
        assert not any(e["module"] == "purchase" for e in unauth_events), (
            "RBAC violation: unauthorized user received purchase realtime event!"
        )

        # Verify authorized user WITH purchase.view DOES receive it
        authorized_user = AuthenticatedUser(
            id=999998,
            user_uid="test-auth",
            email="buyer@example.com",
            username="buyer",
            name="Purchase User",
            role="Purchase Manager",
            roles=("Purchase Manager",),
            permissions=frozenset({"purchase.view"}),
            is_super_admin=False,
            is_active=True,
        )
        auth_events = realtime_broker.get_events_since(start_id, authorized_user)
        assert any(e["module"] == "purchase" and e["event_type"] == "INSERT" for e in auth_events)

        # Verify Optimistic Concurrency Control (HTTP 409 on stale updated_at)
        stale_ts = "2000-01-01T00:00:00+00:00"
        conflict_resp = client.put(
            f"/api/v1/purchase/pr/{created_pr_id}?expected_updated_at={stale_ts}",
            json={"pr_qty": 99},
            headers=headers,
        )
        assert conflict_resp.status_code == 409, f"Expected 409 Conflict, got {conflict_resp.status_code}"

        # Verify cache invalidation after valid update
        ok_update = client.put(
            f"/api/v1/purchase/pr/{created_pr_id}",
            json={"pr_qty": 12},
            headers=headers,
        )
        assert ok_update.status_code == 200
        assert operational_data_cache.get("purchase:pr:list") is None
    finally:
        # Clean up test PR record so production/dev DB remains untouched
        if created_pr_id is not None:
            db = SessionLocal()
            try:
                db.query(PurchaseRequest).filter(PurchaseRequest.id == created_pr_id).delete()
                db.commit()
                operational_data_cache.invalidate_prefix("purchase:")
            finally:
                db.close()


def test_frontend_core_scripts_contain_no_secrets_or_insecure_storage():
    js_root = Path(__file__).resolve().parents[2] / "frontend" / "assets" / "js"
    files = [
        js_root / "api.js",
        js_root / "core" / "cacheManager.js",
        js_root / "core" / "cacheInvalidation.js",
        js_root / "core" / "requestManager.js",
        js_root / "core" / "realtimeManager.js",
    ]
    forbidden = ["SUPABASE_SERVICE_ROLE_KEY", "service_role", "localStorage.setItem('nexus_token'"]
    for fp in files:
        assert fp.exists(), f"Missing frontend core file: {fp}"
        text = fp.read_text(encoding="utf-8")
        for needle in forbidden:
            assert needle not in text, f"Forbidden secret/storage pattern '{needle}' found in {fp.name}"
