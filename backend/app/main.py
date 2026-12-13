import asyncio
import logging
import os
import time
import uuid
from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask, BackgroundTasks

from app.core.cache import operational_data_cache, reference_data_cache
from app.core.config import settings
from app.core.realtime import classify_api_mutation, realtime_broker
from app.api.v1.router import api_router

logger = logging.getLogger("nexus.app")
perf_logger = logging.getLogger("nexus.perf")

app = FastAPI(
    title=settings.PROJECT_NAME,
    openapi_url=None if settings.is_production else f"{settings.API_V1_STR}/openapi.json",
    docs_url=None if settings.is_production else "/docs",
    redoc_url=None if settings.is_production else "/redoc",
    description="FastAPI Backend for Nexus ERP (Centralized JWT & RBAC Security)",
)

# Selective GZip compression: compress JSON/text >= 500 bytes, but NEVER buffer SSE streams
class SelectiveGZipMiddleware:
    def __init__(self, app, minimum_size: int = 500):
        self.app = app
        self.gzip = GZipMiddleware(app, minimum_size=minimum_size)

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http" and str(scope.get("path") or "").endswith("/realtime/stream"):
            await self.app(scope, receive, send)
            return
        await self.gzip(scope, receive, send)


app.add_middleware(SelectiveGZipMiddleware, minimum_size=500)

# Strict CORS Middleware (explicit approved origins only; never wildcard with credentials)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept", "X-CSRF-Token", "X-Requested-With", "X-Request-Id"],
    expose_headers=["Content-Disposition", "X-Request-Id", "X-Process-Time-Ms"],
)


# Security Headers, Request Timing & Reference Cache Invalidation Middleware
@app.middleware("http")
async def add_security_and_perf_headers(request: Request, call_next):
    req_id = request.headers.get("X-Request-Id") or uuid.uuid4().hex[:12]
    request.state.request_id = req_id
    t0 = time.perf_counter()

    response = await call_next(request)

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers["X-Request-Id"] = req_id
    response.headers["X-Process-Time-Ms"] = f"{elapsed_ms:.1f}"

    path = request.url.path
    if path.startswith(settings.API_V1_STR):
        response.headers.setdefault("Cache-Control", "no-store")
        # Automatically invalidate backend caches & broadcast real-time multi-user event on mutations
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and 200 <= response.status_code < 300:
            if "/master/" in path:
                reference_data_cache.invalidate_prefix("master:")
            meta = classify_api_mutation(request.method, path)
            if meta:
                for cp in meta["cache_prefixes"]:
                    if cp.startswith("master:"):
                        reference_data_cache.invalidate_prefix(cp)
                    else:
                        operational_data_cache.invalidate_prefix(cp)
                auth_user = getattr(request.state, "authenticated_user", None)
                actor_id = auth_user.id if auth_user is not None else None
                publish_task = BackgroundTask(
                    realtime_broker.publish_event,
                    event_type=meta["event_type"],
                    module=meta["module"],
                    resource=meta["resource"],
                    endpoint=meta["endpoint"],
                    entity_id=meta["entity_id"],
                    actor_user_id=actor_id,
                    required_permissions=meta["required_permissions"],
                    cache_prefixes=meta["cache_prefixes"],
                )
                if response.background is None:
                    response.background = publish_task
                else:
                    tasks = BackgroundTasks()
                    tasks.tasks.append(response.background)
                    tasks.tasks.append(publish_task)
                    response.background = tasks
    elif not settings.is_production:
        # Disable browser caching for local development static assets (HTML/CSS/JS)
        # so edits appear immediately on refresh without pushing to GitHub
        if path == "/" or path.endswith((".html", ".js", ".css")):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
            response.headers["Pragma"] = "no-cache"

    is_sse_stream = path.endswith("/realtime/stream")
    is_realtime_poll = path.endswith("/realtime/events")

    if response.status_code >= 500:
        perf_logger.error(
            "HTTP_ERROR req_id=%s method=%s path=%s status=%s duration_ms=%.1f",
            req_id,
            request.method,
            path,
            response.status_code,
            elapsed_ms,
        )
    elif is_sse_stream and response.status_code < 400:
        # Routine long-lived SSE connections / heartbeats should not spam SLOW_REQUEST warnings
        perf_logger.debug(
            "SSE_STREAM req_id=%s path=%s status=%s duration_ms=%.1f",
            req_id,
            path,
            response.status_code,
            elapsed_ms,
        )
    elif is_realtime_poll and response.status_code < 400:
        if elapsed_ms >= 2000.0:
            perf_logger.warning(
                "SLOW_REQUEST category=realtime_poll req_id=%s method=%s path=%s status=%s duration_ms=%.1f",
                req_id,
                request.method,
                path,
                response.status_code,
                elapsed_ms,
            )
    elif elapsed_ms >= 500.0:
        perf_logger.warning(
            "SLOW_REQUEST req_id=%s method=%s path=%s status=%s duration_ms=%.1f",
            req_id,
            request.method,
            path,
            response.status_code,
            elapsed_ms,
        )
    return response


# Global Exception Handler (never leak secrets, stack traces, or DB credentials)
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    content = {
        "success": False,
        "detail": "An internal server error occurred.",
    }
    if settings.DEBUG and not settings.is_production:
        content["error"] = exc.__class__.__name__
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content=content,
    )


# Public Health Check (lightweight, unauthenticated, exposes no internal details)
@app.get("/health", tags=["Health"])
@app.get("/api/health", tags=["Health"], include_in_schema=False)
def health_check():
    return {"status": "ok"}


# Register Version 1 Routers
app.include_router(api_router, prefix=settings.API_V1_STR)

# Avoid noisy 404s for favicon and clean /home SPA route
frontend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../frontend"))

@app.get("/favicon.ico", include_in_schema=False)
def favicon_no_content():
    return Response(status_code=status.HTTP_204_NO_CONTENT)

@app.get("/home", include_in_schema=False)
def serve_home_spa():
    home_file = os.path.join(frontend_dir, "home.html")
    if os.path.exists(home_file):
        return FileResponse(home_file)
    return JSONResponse(status_code=status.HTTP_404_NOT_FOUND, content={"detail": "home.html not found"})

# Mount Frontend Static Files if directory exists
if os.path.exists(frontend_dir):
    app.mount("/static", StaticFiles(directory=frontend_dir, html=True), name="static")
    app.mount("/", StaticFiles(directory=frontend_dir, html=True), name="frontend")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=True)

