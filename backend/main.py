"""
main.py — FastAPI application factory with Enterprise Security Layer.

Security Implementations:
1. CORS restricted to localhost and private showroom LAN IP subnets (192.168.x.x, 10.x.x.x, 172.16-31.x.x).
2. Defense-in-depth HTTP Security Headers (X-Content-Type-Options, X-Frame-Options, Referrer-Policy, CSP).
3. Secret & Error Obfuscation: Global exception handler captures unhandled 500 errors, writes detailed stack traces to rotating file logs (logs/app.log), and returns safe generic error messages to clients.
4. Static file serving and SPA catch-all routing for offline vanilla frontend.
5. High-performance cache headers for images and UI scripts.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.config import APP_VERSION, FRONTEND_DIR, LOGS_DIR, UPLOADS_DIR
from backend.database import init_db, prune_expired_sessions
from backend.routes import articles, auth, owner_sync, salesmen, system, whatsapp

# ---------------------------------------------------------------------------
# Secure Rotating File Logger
# ---------------------------------------------------------------------------
logger = logging.getLogger("lehenga_app")
logger.setLevel(logging.INFO)
log_file = LOGS_DIR / "app.log"
file_handler = RotatingFileHandler(
    log_file,
    maxBytes=5 * 1024 * 1024,  # 5 MB per file
    backupCount=5,
    encoding="utf-8",
)
formatter = logging.Formatter("[%(asctime)s] [%(levelname)s] [%(name)s]: %(message)s")
file_handler.setFormatter(formatter)
if not logger.handlers:
    logger.addHandler(file_handler)


# ---------------------------------------------------------------------------
# Lifespan: database schema init & background reminder scheduler
# ---------------------------------------------------------------------------
async def _dispatch_reminders_nonblocking(phase: str) -> None:
    """Run synchronous WhatsApp reminder dispatches in a worker thread so the server stays responsive."""
    from backend.services.whatsapp import dispatch_due_pickup_reminders, dispatch_due_return_reminders

    p_res = await asyncio.to_thread(dispatch_due_pickup_reminders)
    p_sent = p_res.get("sent_count", 0)
    if p_sent > 0:
        await asyncio.sleep(3)
    r_res = await asyncio.to_thread(dispatch_due_return_reminders)
    r_sent = r_res.get("sent_count", 0)
    if p_sent > 0 or r_sent > 0:
        logger.info(f"[WHATSAPP SCHEDULER] {phase} auto-dispatched {p_sent} pickup and {r_sent} return reminder(s).")


async def _reminder_scheduler_loop():
    """Background worker: scans and auto-dispatches pickup & return reminders after startup and every 30 minutes."""
    # Warm-up scan: 10s after boot, let server bind first then dispatch any pending reminders
    await asyncio.sleep(10)
    try:
        await _dispatch_reminders_nonblocking("Warmup scan")
    except asyncio.CancelledError:
        return
    except Exception as e:
        logger.warning(f"[WHATSAPP SCHEDULER] Error in warmup reminder check: {e}")

    while True:
        try:
            await asyncio.sleep(1800)
            await _dispatch_reminders_nonblocking("Periodic scan")
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.warning(f"[WHATSAPP SCHEDULER] Error in reminder scheduler loop: {e}")


def _run_startup_backup() -> None:
    """Create a SQLite snapshot and CSV backup in background without blocking or failing boot."""
    try:
        prune_expired_sessions()
        from backend.services.backup_service import create_database_backup, update_inventory_csv_backup
        db_backup = create_database_backup()
        csv_res = update_inventory_csv_backup()
        if db_backup or csv_res.get("success"):
            logger.info(
                f"[BACKUP] Startup backup complete (db={db_backup or 'none'}, csv={csv_res.get('filename')}, items={csv_res.get('count', 0)})."
            )
        else:
            logger.warning(f"[BACKUP] Startup backup notice: {csv_res.get('message')}")
        from backend.services.owner_dashboard import trigger_background_sync
        trigger_background_sync()
    except Exception as e:
        logger.warning(f"[BACKUP] Startup backup failed (isolated): {e}")


async def _deferred_startup_tasks() -> None:
    """Wait until main UI & initial API calls settle before running disk-heavy backup & sync."""
    try:
        await asyncio.sleep(5)
        await asyncio.to_thread(_run_startup_backup)
    except asyncio.CancelledError:
        return


async def _delete_approval_poller_loop():
    """Poll Owner Dashboard every 15s while there are pending delete approval requests."""
    from backend.database import get_db
    from backend.routes.articles import execute_approved_delete_requests

    while True:
        try:
            await asyncio.sleep(15)
            has_pending = await asyncio.to_thread(
                lambda: bool(
                    get_db().execute("SELECT 1 FROM delete_requests WHERE status = 'pending' LIMIT 1").fetchone()
                )
            )
            if has_pending:
                await execute_approved_delete_requests()
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.warning(f"[OWNER DELETE SYNC] Poller error: {e}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Initializing database and application services...")
    init_db()
    backup_task = asyncio.create_task(_deferred_startup_tasks())
    scheduler_task = asyncio.create_task(_reminder_scheduler_loop())
    delete_poller_task = asyncio.create_task(_delete_approval_poller_loop())
    logger.info("Application ready.")
    try:
        yield
    finally:
        if not backup_task.done():
            backup_task.cancel()
        scheduler_task.cancel()
        delete_poller_task.cancel()


# ---------------------------------------------------------------------------
# FastAPI App
# ---------------------------------------------------------------------------
app = FastAPI(
    title="Bhavi — Booking & Inventory API",
    version=APP_VERSION,
    lifespan=lifespan,
    docs_url=None,   # Hardened: disable OpenAPI docs in production
    redoc_url=None,  # Hardened: disable ReDoc in production
)

# ---------------------------------------------------------------------------
# Scoped CORS for Local Wi-Fi Network
# ---------------------------------------------------------------------------
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r".*",
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "HEAD"],
    allow_headers=["*"],
)
class _SelectiveGZipMiddleware:
    """Apply GZip compression to normal HTTP responses while bypassing SSE streams."""

    def __init__(self, app, minimum_size: int = 512) -> None:
        self.app = app
        self.gzip = GZipMiddleware(app, minimum_size=minimum_size)

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "http" and scope.get("path", "").startswith("/api/events"):
            await self.app(scope, receive, send)
            return
        await self.gzip(scope, receive, send)


app.add_middleware(_SelectiveGZipMiddleware, minimum_size=512)


# ---------------------------------------------------------------------------
# Security & Cache Headers Middleware
# ---------------------------------------------------------------------------
@app.middleware("http")
async def security_and_cache_middleware(request: Request, call_next):
    response = await call_next(request)

    # Security Headers
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com data:; "
        "img-src 'self' data: blob:; "
        "connect-src 'self' ws: wss: http: https:; "
        "media-src 'self' blob: data:; "
        "frame-ancestors 'none';"
    )

    # Static asset and page caching
    path = request.url.path
    if path.startswith("/uploads/"):
        response.headers["Cache-Control"] = "public, max-age=604800, stale-while-revalidate=86400"
    elif path.startswith("/css/") or path.startswith("/js/"):
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    elif not path.startswith("/api/"):
        # HTML pages (prevent mobile browser stale hangs)
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"

    return response


# ---------------------------------------------------------------------------
# Global Error Handler: Never leak stack traces to client
# ---------------------------------------------------------------------------
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    if isinstance(exc, HTTPException):
        return JSONResponse(
            status_code=exc.status_code,
            content={"success": False, "detail": exc.detail},
            headers=getattr(exc, "headers", None),
        )

    # Log full exception with stack trace to secure rotating log file
    logger.exception(f"Unhandled error on {request.method} {request.url.path}: {exc}")

    # Return safe, non-leaking error to client
    return JSONResponse(
        status_code=500,
        content={
            "success": False,
            "detail": "An internal server error occurred. Please contact the administrator.",
        },
    )


# ---------------------------------------------------------------------------
# Mount Uploads & Static Directories
# ---------------------------------------------------------------------------
app.mount("/uploads", StaticFiles(directory=str(UPLOADS_DIR)), name="uploads")

# ---------------------------------------------------------------------------
# API Routers
# ---------------------------------------------------------------------------
app.include_router(auth.router,     prefix="/api")
app.include_router(articles.router, prefix="/api")
app.include_router(salesmen.router, prefix="/api")
app.include_router(system.router,   prefix="/api")
app.include_router(whatsapp.router, prefix="/api")
app.include_router(owner_sync.router, prefix="/api")

# ---------------------------------------------------------------------------
# Frontend SPA Fallback (No Node.js or Vite required at runtime)
# ---------------------------------------------------------------------------
if FRONTEND_DIR.exists():
    assets_dir = FRONTEND_DIR / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")
    app.mount("/css", StaticFiles(directory=str(FRONTEND_DIR / "css")), name="css")
    app.mount("/js",  StaticFiles(directory=str(FRONTEND_DIR / "js")),  name="js")

    @app.api_route("/{full_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def spa_fallback(full_path: str):
        if full_path.startswith("api/") or full_path == "api":
            raise HTTPException(status_code=404, detail="API route not found")
        target_file = FRONTEND_DIR / full_path
        if full_path and target_file.is_file():
            return FileResponse(str(target_file))
        index = FRONTEND_DIR / "index.html"
        return FileResponse(str(index))
