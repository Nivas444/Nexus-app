"""
Distributed Real-Time Multi-User Synchronization Broker for Nexus ERP.

Architecture:
- Durable PostgreSQL event log (`nexus_admin.realtime_events`) for multi-instance
  consistency across Render / AWS workers and Supabase PgBouncer (port 6543).
- Immediate in-process fan-out (< 2ms) for subscribers on the same instance.
- Lightweight background cursor poller (active ONLY when >= 1 SSE client is connected)
  to pick up events written by other backend instances within ~1 second.
- Strict per-subscriber RBAC enforcement: events are never sent to users lacking the
  required module view permissions.
- Automatic missed-event replay on reconnect via `Last-Event-ID` / `since_id`.
- Periodic pruning of events older than 1 hour to keep the table minimal.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Set, Tuple

from sqlalchemy import text

from app.core.cache import operational_data_cache, reference_data_cache
from app.core.security import AuthenticatedUser
from app.db.session import SessionLocal, engine
from app.models.realtime import RealtimeEvent

logger = logging.getLogger("nexus.realtime")

# Map API path prefixes -> (module, required_view_permissions, cache_prefixes_to_invalidate)
ROUTE_EVENT_RULES: List[Tuple[str, str, Tuple[str, ...], Tuple[str, ...]]] = [
    ("/purchase/payment", "accounts", ("accounts.view", "purchase.manage"), ("accounts:", "purchase:")),
    ("/purchase/transport-payment", "accounts", ("accounts.view", "purchase.manage"), ("accounts:", "purchase:")),
    ("/purchase/inventory", "inventory", ("inventory.view", "warehouse.view", "purchase.view"), ("purchase:", "inventory:")),
    ("/purchase/min", "warehouse", ("warehouse.view", "inventory.view", "purchase.view"), ("purchase:", "inventory:")),
    ("/purchase/mrn", "warehouse", ("warehouse.view", "inventory.view", "purchase.view"), ("purchase:", "inventory:")),
    ("/purchase/pr", "purchase", ("purchase.view", "warehouse.view"), ("purchase:pr", "purchase:rfq")),
    ("/purchase/rfq", "purchase", ("purchase.view",), ("purchase:rfq", "purchase:pr", "purchase:po")),
    ("/purchase/po", "purchase", ("purchase.view", "warehouse.view", "accounts.view"), ("purchase:po", "purchase:rfq", "accounts:")),
    ("/purchase", "purchase", ("purchase.view",), ("purchase:",)),

    ("/commercial/invoice", "accounts", ("accounts.view", "commercial.view"), ("commercial:", "accounts:")),
    ("/commercial/receivable", "accounts", ("accounts.view", "commercial.view"), ("commercial:", "accounts:")),
    ("/commercial/wh/", "warehouse", ("warehouse.view", "inventory.view"), ("commercial:wh", "inventory:")),
    ("/commercial/infra/", "warehouse", ("warehouse.view", "inventory.view"), ("commercial:infra", "inventory:")),
    ("/commercial/stn", "warehouse", ("warehouse.view", "projects.view", "commercial.view"), ("commercial:",)),
    ("/commercial/srn", "warehouse", ("warehouse.view", "projects.view", "commercial.view"), ("commercial:",)),
    ("/commercial/jms", "commercial", ("commercial.view", "projects.view"), ("commercial:",)),
    ("/commercial/", "projects", ("commercial.view", "projects.view"), ("commercial:",)),

    ("/accounts/", "accounts", ("accounts.view", "master.view"), ("accounts:",)),

    ("/master/employees", "admin", ("admin.view", "master.view", "projects.view"), ("master:employees",)),
    ("/employee-subdetails", "admin", ("admin.view", "accounts.view"), ("master:employees",)),
    ("/hr-compliance", "admin", ("admin.view",), ("master:hr",)),
    ("/master/vendors", "master", ("master.view", "purchase.view", "accounts.view"), ("master:vendors", "master:vendor_")),
    ("/master/customers", "master", ("master.view", "commercial.view", "projects.view", "accounts.view"), ("master:customers", "master:customer_")),
    ("/master/products", "master", ("master.view", "purchase.view", "warehouse.view", "inventory.view"), ("master:products",)),
    ("/master/expenses", "master", ("master.view", "projects.view", "accounts.view"), ("master:expenses",)),
    ("/master/", "master", ("master.view",), ("master:",)),
    ("/companies", "master", ("master.view", "commercial.view", "purchase.view", "warehouse.view", "accounts.view", "admin.view", "projects.view"), ("master:companies",)),
    ("/customer/indus/", "master", ("master.view", "commercial.view", "projects.view"), ("master:indus",)),
    ("/transport", "admin", ("master.view", "admin.view", "projects.view", "warehouse.view"), ("master:transport",)),
]

SENSITIVE_KEYS = {"password", "password_hash", "token", "access_token", "refresh_token", "secret", "po_document", "invoice_document", "lr_documents", "pdf_bytes"}


def classify_api_mutation(method: str, path: str) -> Optional[Dict[str, Any]]:
    """Map a mutating API request (POST/PUT/PATCH/DELETE) to realtime event metadata."""
    m = method.upper()
    if m not in ("POST", "PUT", "PATCH", "DELETE"):
        return None
    norm = path
    if "/api/v1" in norm:
        norm = norm.split("/api/v1", 1)[1]
    if not norm.startswith("/"):
        norm = "/" + norm
    lower = norm.lower()
    if lower.startswith("/auth/") or lower.startswith("/realtime/") or lower.startswith("/health"):
        return None

    event_type = "INSERT" if m == "POST" else ("DELETE" if m == "DELETE" else "UPDATE")

    # Extract numeric entity id if present in path segments
    entity_id = None
    segs = [s for s in norm.split("/") if s]
    clean_segs = []
    for s in segs:
        if re.fullmatch(r"\d+", s):
            if entity_id is None:
                entity_id = s
            break
        if s in ("bulk-upload", "status", "toggle", "submit"):
            break
        if len(clean_segs) < 4:
            clean_segs.append(s)
    resource = "/" + "/".join(clean_segs) if clean_segs else norm

    for prefix, module, perms, cache_prefixes in ROUTE_EVENT_RULES:
        if lower.startswith(prefix):
            return {
                "event_type": event_type,
                "module": module,
                "resource": resource,
                "entity_id": entity_id,
                "endpoint": norm,
                "required_permissions": perms,
                "cache_prefixes": cache_prefixes,
            }
    return None


def _sanitize_payload(payload: Optional[Dict[str, Any]]) -> Optional[str]:
    if not payload or not isinstance(payload, dict):
        return None
    safe: Dict[str, Any] = {}
    for k, v in payload.items():
        if str(k).lower() in SENSITIVE_KEYS:
            continue
        if isinstance(v, str) and len(v) > 500:
            continue
        if isinstance(v, (str, int, float, bool)) or v is None:
            safe[k] = v
    if not safe:
        return None
    encoded = json.dumps(safe, default=str)
    if len(encoded) > 4096:
        return None
    return encoded


@dataclass(eq=False)
class _Subscriber:
    queue: asyncio.Queue
    user_id: int
    is_super_admin: bool
    permissions: FrozenSet[str]
    modules: Optional[Set[str]] = None
    loop: Optional[asyncio.AbstractEventLoop] = None


class RealtimeBroker:
    def __init__(self) -> None:
        self._subscribers: Set[_Subscriber] = set()
        self._table_ready: bool = False
        self._last_seen_id: int = 0
        self._poller_task: Optional[asyncio.Task] = None
        self._last_prune_ts: float = 0.0

    def ensure_table(self) -> bool:
        if self._table_ready:
            return True
        try:
            RealtimeEvent.__table__.create(bind=engine, checkfirst=True)
            self._table_ready = True
            return True
        except Exception as exc:
            logger.warning("Could not ensure nexus_admin.realtime_events table: %s", exc)
            return False

    def _is_authorized(self, sub: _Subscriber, required_perms: Sequence[str], module: str) -> bool:
        if sub.modules and module not in sub.modules:
            return False
        if sub.is_super_admin:
            return True
        if not required_perms:
            return True
        return any(p in sub.permissions for p in required_perms)

    def _serialize_event_row(self, row: RealtimeEvent) -> Dict[str, Any]:
        perms = [p.strip() for p in (row.required_permissions or "").split(",") if p.strip()]
        payload_obj = None
        if row.payload:
            try:
                payload_obj = json.loads(row.payload)
            except Exception:
                payload_obj = None
        return {
            "id": int(row.id),
            "event_type": row.event_type,
            "action": row.event_type,
            "module": row.module,
            "resource": row.resource,
            "entity_id": row.entity_id,
            "endpoint": row.endpoint,
            "actor_user_id": row.actor_user_id,
            "required_permissions": perms,
            "payload": payload_obj,
            "created_at": row.created_at.isoformat() if row.created_at else datetime.now(timezone.utc).isoformat(),
        }

    def _invalidate_local_caches(self, cache_prefixes: Sequence[str]) -> None:
        for p in cache_prefixes:
            if p.startswith("master:"):
                reference_data_cache.invalidate_prefix(p)
            else:
                operational_data_cache.invalidate_prefix(p)

    def _fanout_local(self, event_dict: Dict[str, Any]) -> None:
        required_perms = event_dict.get("required_permissions") or []
        module = event_dict.get("module") or ""
        # Strip internal permission metadata before pushing over the wire
        wire_event = {k: v for k, v in event_dict.items() if k != "required_permissions"}
        for sub in list(self._subscribers):
            if not self._is_authorized(sub, required_perms, module):
                continue
            try:
                if sub.loop and not sub.loop.is_closed():
                    sub.loop.call_soon_threadsafe(self._enqueue_nowait, sub.queue, wire_event)
                else:
                    self._enqueue_nowait(sub.queue, wire_event)
            except Exception:
                pass

    @staticmethod
    def _enqueue_nowait(q: asyncio.Queue, item: Dict[str, Any]) -> None:
        try:
            if q.full():
                q.get_nowait()
            q.put_nowait(item)
        except Exception:
            pass

    def publish_event(
        self,
        *,
        event_type: str,
        module: str,
        resource: str,
        endpoint: str,
        entity_id: Optional[str] = None,
        actor_user_id: Optional[int] = None,
        required_permissions: Sequence[str] = (),
        cache_prefixes: Sequence[str] = (),
        payload: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Persist event to PostgreSQL and fan out to authorized local SSE subscribers."""
        self._invalidate_local_caches(cache_prefixes)
        if not self.ensure_table():
            return None

        db = SessionLocal()
        try:
            row = RealtimeEvent(
                event_type=event_type.upper(),
                module=module,
                resource=resource,
                entity_id=str(entity_id) if entity_id is not None else None,
                endpoint=endpoint,
                actor_user_id=actor_user_id,
                required_permissions=",".join(required_permissions) if required_permissions else "",
                payload=_sanitize_payload(payload),
            )
            db.add(row)
            db.commit()
            db.refresh(row)

            # Best-effort PG NOTIFY for session-pooled listeners
            try:
                db.execute(text("SELECT pg_notify('nexus_realtime', :eid)"), {"eid": str(row.id)})
                db.commit()
            except Exception:
                db.rollback()

            # Opportunistic pruning once every 10 minutes
            now_ts = time.monotonic()
            if now_ts - self._last_prune_ts > 600.0:
                self._last_prune_ts = now_ts
                try:
                    cutoff = datetime.now(timezone.utc) - timedelta(hours=1)
                    db.query(RealtimeEvent).filter(RealtimeEvent.created_at < cutoff).delete(synchronize_session=False)
                    db.commit()
                except Exception:
                    db.rollback()

            evt = self._serialize_event_row(row)
            if evt["id"] > self._last_seen_id:
                self._last_seen_id = evt["id"]
            self._fanout_local(evt)
            return evt
        except Exception as exc:
            try:
                db.rollback()
            except Exception:
                pass
            logger.warning("Failed to publish realtime event (%s %s): %s", event_type, resource, exc)
            return None
        finally:
            db.close()

    def get_events_since(
        self,
        since_id: int,
        user: AuthenticatedUser,
        modules: Optional[Set[str]] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        """Fetch missed authorized events after `since_id` (used on reconnect replay or poll fallback)."""
        if not self.ensure_table():
            return []
        db = SessionLocal()
        try:
            q = db.query(RealtimeEvent).filter(RealtimeEvent.id > since_id).order_by(RealtimeEvent.id.asc()).limit(limit)
            rows = q.all()
            out: List[Dict[str, Any]] = []
            for row in rows:
                evt = self._serialize_event_row(row)
                if modules and evt["module"] not in modules:
                    continue
                perms = evt.get("required_permissions") or []
                if not user.is_super_admin and perms and not user.has_any_permission(perms):
                    continue
                out.append({k: v for k, v in evt.items() if k != "required_permissions"})
            return out
        except Exception as exc:
            logger.warning("Failed to fetch realtime events since %s: %s", since_id, exc)
            return []
        finally:
            db.close()

    def get_latest_event_id(self) -> int:
        if not self.ensure_table():
            return self._last_seen_id
        db = SessionLocal()
        try:
            val = db.execute(text("SELECT COALESCE(MAX(id), 0) FROM nexus_admin.realtime_events")).scalar()
            latest = int(val or 0)
            if latest > self._last_seen_id:
                self._last_seen_id = latest
            return latest
        except Exception:
            return self._last_seen_id
        finally:
            db.close()

    def subscribe(self, user: AuthenticatedUser, modules: Optional[Set[str]] = None) -> _Subscriber:
        loop = asyncio.get_running_loop()
        sub = _Subscriber(
            queue=asyncio.Queue(maxsize=100),
            user_id=user.id,
            is_super_admin=user.is_super_admin,
            permissions=user.permissions,
            modules=modules,
            loop=loop,
        )
        self._subscribers.add(sub)
        self._ensure_poller_running(loop)
        return sub

    def unsubscribe(self, sub: _Subscriber) -> None:
        self._subscribers.discard(sub)
        if not self._subscribers and self._poller_task and not self._poller_task.done():
            self._poller_task.cancel()
            self._poller_task = None

    def _ensure_poller_running(self, loop: asyncio.AbstractEventLoop) -> None:
        if self._poller_task and not self._poller_task.done():
            return
        self._poller_task = loop.create_task(self._poll_distributed_events())

    async def _poll_distributed_events(self) -> None:
        """
        Cross-instance distributed sync loop: runs ONLY while active SSE clients exist.
        Picks up events committed by other Render/AWS backend workers every 1.5s.
        """
        if self._last_seen_id == 0:
            self._last_seen_id = await asyncio.to_thread(self.get_latest_event_id)

        while self._subscribers:
            try:
                await asyncio.sleep(1.5)
                if not self._subscribers:
                    break
                new_events = await asyncio.to_thread(self._fetch_new_rows_sync)
                for evt in new_events:
                    # Invalidate local backend caches if event originated from another worker
                    for prefix, mod, _, cache_prefixes in ROUTE_EVENT_RULES:
                        if evt["endpoint"].lower().startswith(prefix):
                            self._invalidate_local_caches(cache_prefixes)
                            break
                    self._fanout_local(evt)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.debug("Realtime poller tick error: %s", exc)
                await asyncio.sleep(3.0)

    def _fetch_new_rows_sync(self) -> List[Dict[str, Any]]:
        if not self.ensure_table():
            return []
        db = SessionLocal()
        try:
            rows = (
                db.query(RealtimeEvent)
                .filter(RealtimeEvent.id > self._last_seen_id)
                .order_by(RealtimeEvent.id.asc())
                .limit(50)
                .all()
            )
            results: List[Dict[str, Any]] = []
            for row in rows:
                evt = self._serialize_event_row(row)
                if evt["id"] > self._last_seen_id:
                    self._last_seen_id = evt["id"]
                results.append(evt)
            return results
        finally:
            db.close()


realtime_broker = RealtimeBroker()
