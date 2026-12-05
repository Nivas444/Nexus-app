"""
Authenticated Real-Time Multi-User Synchronization Endpoints (SSE + Replay).

Security:
- Enforces centralized JWT / HttpOnly cookie authentication via `get_current_user`.
- Enforces per-event RBAC filtering so users only receive events for modules they are
  authorized to view.
- Never exposes Supabase keys or bypasses authorization.
"""

from __future__ import annotations

import asyncio
import json
from typing import Optional, Set

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import StreamingResponse

from app.core.realtime import realtime_broker
from app.core.security import AuthenticatedUser, get_current_user

router = APIRouter(prefix="/realtime", tags=["Realtime Sync"])


def _parse_modules(modules: Optional[str]) -> Optional[Set[str]]:
    if not modules:
        return None
    parsed = {m.strip().lower() for m in modules.split(",") if m.strip()}
    return parsed or None


@router.get("/stream", summary="Authenticated SSE stream for real-time ERP updates")
async def realtime_event_stream(
    request: Request,
    since_id: int = Query(default=0, ge=0, description="Last processed event ID for replay"),
    modules: Optional[str] = Query(default=None, description="Optional comma-separated module filter"),
    last_event_id: Optional[str] = Header(default=None, alias="Last-Event-ID"),
    current_user: AuthenticatedUser = Depends(get_current_user),
):
    effective_since = since_id
    if last_event_id and str(last_event_id).isdigit():
        effective_since = max(effective_since, int(last_event_id))

    module_set = _parse_modules(modules)

    async def _event_generator():
        sub = realtime_broker.subscribe(current_user, modules=module_set)
        seen_ids: Set[int] = set()
        try:
            # 2 KB padding comment forces upstream reverse proxies (Render / Vercel) to flush SSE immediately
            yield ":" + (" " * 2048) + "\n\n"
            # Initial connected event with latest cursor
            latest_id = await asyncio.to_thread(realtime_broker.get_latest_event_id)
            hello = json.dumps({"status": "connected", "latest_id": latest_id})
            yield f"event: connected\ndata: {hello}\n\n"

            # Replay missed authorized events on reconnect
            if effective_since > 0:
                missed = await asyncio.to_thread(
                    realtime_broker.get_events_since,
                    effective_since,
                    current_user,
                    module_set,
                    50,
                )
                for evt in missed:
                    eid = evt["id"]
                    seen_ids.add(eid)
                    yield f"id: {eid}\nevent: mutation\ndata: {json.dumps(evt)}\n\n"

            while True:
                if await request.is_disconnected():
                    break
                try:
                    evt = await asyncio.wait_for(sub.queue.get(), timeout=20.0)
                    eid = evt.get("id")
                    if eid is not None and eid in seen_ids:
                        continue
                    if eid is not None:
                        seen_ids.add(eid)
                        if len(seen_ids) > 500:
                            seen_ids.clear()
                    yield f"id: {eid}\nevent: mutation\ndata: {json.dumps(evt)}\n\n"
                except asyncio.TimeoutError:
                    # Lightweight SSE heartbeat to keep proxy/load-balancer connections alive
                    yield ": heartbeat\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            realtime_broker.unsubscribe(sub)

    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Content-Encoding": "identity",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/events", summary="Fetch authorized real-time events since a cursor ID")
def poll_realtime_events(
    since_id: Optional[int] = Query(default=None, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    modules: Optional[str] = Query(default=None),
    current_user: AuthenticatedUser = Depends(get_current_user),
):
    module_set = _parse_modules(modules)
    if since_id is None:
        latest_id = realtime_broker.get_latest_event_id()
        return {"success": True, "latest_id": latest_id, "events": []}
    events = realtime_broker.get_events_since(since_id, current_user, modules=module_set, limit=limit)
    latest_id = events[-1]["id"] if events else since_id
    return {"success": True, "latest_id": latest_id, "events": events}
