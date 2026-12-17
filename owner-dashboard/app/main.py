"""
main.py — Standalone Owner Dashboard FastAPI Server (Multi-Shop by Shop Name + Password).

Lives on an internet-accessible server:
- Each client Main App registers its `shop_name` and password (default `owner123` on first auto-sync)
  via POST /api/client/register, receiving a per-shop `sync_token`.
- Client Main App pushes lightweight shop summary & active/due bookings via POST /api/client/sync-stats
  using the `X-Sync-Token` header.
- Shop Owner logs in from anywhere on the internet using their `Shop Name` + `Password`
  and sees only their own shop's data.
"""

from __future__ import annotations

import json
import logging
import secrets
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from logging.handlers import RotatingFileHandler
from typing import Any, Dict, List, Optional

from fastapi import Cookie, Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.config import (
    APP_VERSION,
    FRONTEND_DIR,
    LOGS_DIR,
    SESSION_TTL_HOURS,
)
from app.database import get_db, hash_password, init_db, verify_password

# ---------------------------------------------------------------------------
# Rotating File Logger (internal errors logged to file, never exposed to users)
# ---------------------------------------------------------------------------
logger = logging.getLogger("owner_dashboard")
logger.setLevel(logging.INFO)
_log_handler = RotatingFileHandler(
    LOGS_DIR / "dashboard.log",
    maxBytes=5 * 1024 * 1024,
    backupCount=5,
    encoding="utf-8",
)
_log_handler.setFormatter(
    logging.Formatter("[%(asctime)s] [%(levelname)s] [%(name)s]: %(message)s")
)
if not logger.handlers:
    logger.addHandler(_log_handler)


# ---------------------------------------------------------------------------
# Lifespan
# ---------------------------------------------------------------------------
@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    logger.info("Owner Dashboard server started (v%s, multi-shop mode).", APP_VERSION)
    yield


app = FastAPI(
    title="Owner Dashboard",
    version=APP_VERSION,
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
)


# ---------------------------------------------------------------------------
# Global Exception Handler & Security Headers
# ---------------------------------------------------------------------------
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; "
        "connect-src 'self';"
    )
    if not request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return response


# ---------------------------------------------------------------------------
# Request / Response Schemas (Input Validation)
# ---------------------------------------------------------------------------
class LoginBody(BaseModel):
    shop_name: Optional[str] = Field(default=None, max_length=120)
    username: Optional[str] = Field(default=None, max_length=120)
    password: str = Field(..., min_length=1, max_length=128)


class ClientRegisterBody(BaseModel):
    shop_name: str = Field(..., min_length=1, max_length=120)
    password: Optional[str] = Field(default=None, max_length=128)
    sync_token: Optional[str] = Field(default=None, max_length=128)


class BookingItem(BaseModel):
    article_id: str = Field(..., min_length=1, max_length=64)
    title: str = Field(default="", max_length=200)
    category: str = Field(default="", max_length=100)
    status: str = Field(default="booked", max_length=40)
    customer_name: str = Field(default="", max_length=200)
    customer_phone: str = Field(default="", max_length=64)
    booking_date: str = Field(default="", max_length=40)
    pickup_date: str = Field(default="", max_length=40)
    return_date: str = Field(default="", max_length=40)
    price: float = 0.0
    jewellery_price: float = 0.0
    has_jewellery: int = 0
    security_deposit: float = 0.0
    advance_amount: float = 0.0
    balance_amount: float = 0.0
    salesman_name: str = Field(default="", max_length=120)
    notes: str = Field(default="", max_length=1000)


class ClientSyncBody(BaseModel):
    shop_name: Optional[str] = Field(default=None, max_length=120)
    stats: Dict[str, Any] = Field(default_factory=dict)
    bookings: Optional[List[BookingItem]] = None


class ClientDeleteRequestBody(BaseModel):
    local_id: int
    article_id: str = Field(..., min_length=1, max_length=64)
    title: str = Field(default="", max_length=200)
    customer_name: str = Field(default="", max_length=200)
    price: float = 0.0
    requested_by: str = Field(default="Staff", max_length=120)
    reason: str = Field(default="", max_length=500)


# ---------------------------------------------------------------------------
# Auth Helpers
# ---------------------------------------------------------------------------
def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _require_sync_shop(x_sync_token: Optional[str] = Header(default=None)) -> dict:
    if not x_sync_token or not x_sync_token.strip():
        raise HTTPException(status_code=401, detail="Missing X-Sync-Token")
    db = get_db()
    shop = db.execute(
        "SELECT id, shop_name, sync_token FROM shops WHERE sync_token = ?",
        (x_sync_token.strip(),),
    ).fetchone()
    if not shop:
        raise HTTPException(status_code=401, detail="Invalid sync token")
    return dict(shop)


def _require_owner(owner_session: Optional[str] = Cookie(default=None)) -> dict:
    if not owner_session:
        raise HTTPException(status_code=401, detail="Not authenticated")
    db = get_db()
    row = db.execute(
        "SELECT token, shop_id, shop_name, expires_at FROM sessions WHERE token = ?",
        (owner_session,),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=401, detail="Session expired or invalid")
    if row["expires_at"] < _utc_now_iso():
        db.execute("DELETE FROM sessions WHERE token = ?", (owner_session,))
        db.commit()
        raise HTTPException(status_code=401, detail="Session expired")
    return {"shop_id": row["shop_id"], "shop_name": row["shop_name"], "token": row["token"]}


# ---------------------------------------------------------------------------
# Health Check
# ---------------------------------------------------------------------------
@app.get("/health")
def health():
    return {"status": "ok", "mode": "multi-shop", "version": APP_VERSION}


# ---------------------------------------------------------------------------
# Owner Authentication Routes (Web UI: Shop Name + Password)
# ---------------------------------------------------------------------------
@app.post("/api/auth/login")
def owner_login(body: LoginBody, request: Request, response: Response):
    raw_name = (body.shop_name or body.username or "").strip()
    if not raw_name:
        raise HTTPException(status_code=400, detail="Shop Name is required")

    name_lower = raw_name.lower()
    identifier = f"{name_lower}:{request.client.host if request.client else 'unknown'}"
    db = get_db()
    now = datetime.now(timezone.utc)

    attempt = db.execute(
        "SELECT failed_count, locked_until FROM login_attempts WHERE identifier = ?",
        (identifier,),
    ).fetchone()
    if attempt and attempt["locked_until"] and attempt["locked_until"] > now.isoformat():
        raise HTTPException(status_code=429, detail="Too many failed attempts. Try again later.")

    shop = db.execute(
        "SELECT id, shop_name, password_hash FROM shops WHERE shop_name_lower = ?",
        (name_lower,),
    ).fetchone()

    if not shop or not verify_password(body.password, shop["password_hash"]):
        failed_count = (attempt["failed_count"] if attempt else 0) + 1
        locked_until = (now + timedelta(minutes=15)).isoformat() if failed_count >= 5 else None
        db.execute(
            """
            INSERT INTO login_attempts (identifier, failed_count, locked_until, last_attempt)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(identifier) DO UPDATE SET
                failed_count = excluded.failed_count,
                locked_until = excluded.locked_until,
                last_attempt = excluded.last_attempt
            """,
            (identifier, failed_count, locked_until, now.isoformat()),
        )
        db.commit()
        raise HTTPException(status_code=401, detail="Invalid Shop Name or Password")

    db.execute("DELETE FROM login_attempts WHERE identifier = ?", (identifier,))

    token = secrets.token_urlsafe(32)
    expires_at = (now + timedelta(hours=SESSION_TTL_HOURS)).isoformat()
    db.execute(
        "INSERT INTO sessions (token, shop_id, shop_name, created_at, expires_at) VALUES (?, ?, ?, ?, ?)",
        (token, shop["id"], shop["shop_name"], now.isoformat(), expires_at),
    )
    db.commit()

    response.set_cookie(
        key="owner_session",
        value=token,
        httponly=True,
        samesite="lax",
        max_age=SESSION_TTL_HOURS * 3600,
    )
    logger.info("Owner logged in for shop '%s' (id=%s).", shop["shop_name"], shop["id"])
    return {"shop_id": shop["id"], "shop_name": shop["shop_name"]}


@app.post("/api/auth/logout")
def owner_logout(response: Response, owner_session: Optional[str] = Cookie(default=None)):
    if owner_session:
        db = get_db()
        db.execute("DELETE FROM sessions WHERE token = ?", (owner_session,))
        db.commit()
    response.delete_cookie("owner_session")
    return {"success": True}


@app.get("/api/auth/me")
def owner_me(owner: dict = Depends(_require_owner)):
    return {"shop_id": owner["shop_id"], "shop_name": owner["shop_name"]}


# ---------------------------------------------------------------------------
# Owner Dashboard Routes (Strictly Scoped to Logged-In Shop)
# ---------------------------------------------------------------------------
@app.get("/api/dashboard/overview")
def dashboard_overview(owner: dict = Depends(_require_owner)):
    db = get_db()
    stats_row = db.execute(
        "SELECT shop_name, stats_json, synced_at FROM shop_stats WHERE shop_id = ?",
        (owner["shop_id"],),
    ).fetchone()

    parsed_stats: Dict[str, Any] = {}
    if stats_row and stats_row["stats_json"]:
        try:
            parsed_stats = json.loads(stats_row["stats_json"])
        except Exception:
            parsed_stats = {}

    return {
        "shop_id": owner["shop_id"],
        "shop_name": stats_row["shop_name"] if stats_row else owner["shop_name"],
        "synced_at": stats_row["synced_at"] if stats_row else None,
        "stats": parsed_stats,
    }


@app.get("/api/dashboard/bookings")
def list_dashboard_bookings(
    filter: str = "all",
    search: str = "",
    owner: dict = Depends(_require_owner),
):
    db = get_db()
    clean_filter = filter.strip().lower()
    today_str = date.today().isoformat()

    where_clauses = ["shop_id = ?"]
    params: List[Any] = [owner["shop_id"]]

    if clean_filter in ("booked", "picked_up", "returned"):
        where_clauses.append("LOWER(status) = ?")
        params.append(clean_filter)
    elif clean_filter == "due":
        where_clauses.append("COALESCE(balance_amount, 0) > 0")
    elif clean_filter == "pickups_today":
        where_clauses.append("pickup_date = ?")
        params.append(today_str)
    elif clean_filter == "returns_today":
        where_clauses.append("return_date = ?")
        params.append(today_str)

    q = search.strip()
    if q:
        like_q = f"%{q}%"
        where_clauses.append(
            "(article_id LIKE ? OR customer_name LIKE ? OR customer_phone LIKE ?)"
        )
        params.extend([like_q, like_q, like_q])

    sql = f"SELECT * FROM synced_bookings WHERE {' AND '.join(where_clauses)} ORDER BY id DESC LIMIT 100"
    rows = db.execute(sql, tuple(params)).fetchall()
    return {"items": [dict(r) for r in rows]}


@app.get("/api/dashboard/delete-requests")
def list_owner_delete_requests(owner: dict = Depends(_require_owner)):
    db = get_db()
    rows = db.execute(
        """
        SELECT * FROM delete_requests
        WHERE shop_id = ? AND status = 'pending'
        ORDER BY id DESC LIMIT 50
        """,
        (owner["shop_id"],),
    ).fetchall()
    return {"items": [dict(r) for r in rows]}


def _resolve_owner_delete_request(req_id: int, new_status: str, owner: dict) -> dict:
    db = get_db()
    row = db.execute(
        "SELECT * FROM delete_requests WHERE id = ? AND shop_id = ?",
        (req_id, owner["shop_id"]),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Delete request not found")
    if row["status"] != "pending":
        return {"success": True, "request": dict(row)}

    now_iso = _utc_now_iso()
    db.execute(
        "UPDATE delete_requests SET status = ?, resolved_at = ? WHERE id = ? AND shop_id = ?",
        (new_status, now_iso, req_id, owner["shop_id"]),
    )
    db.commit()
    updated = db.execute("SELECT * FROM delete_requests WHERE id = ?", (req_id,)).fetchone()
    return {"success": True, "request": dict(updated)}


@app.post("/api/dashboard/delete-requests/{req_id}/approve")
def approve_delete_request(req_id: int, owner: dict = Depends(_require_owner)):
    return _resolve_owner_delete_request(req_id, "approved", owner)


@app.post("/api/dashboard/delete-requests/{req_id}/reject")
def reject_delete_request(req_id: int, owner: dict = Depends(_require_owner)):
    return _resolve_owner_delete_request(req_id, "rejected", owner)


# ---------------------------------------------------------------------------
# Client App Registration & Sync API (Called by Main App)
# ---------------------------------------------------------------------------
@app.post("/api/client/register")
def client_register(body: ClientRegisterBody):
    clean_name = body.shop_name.strip()
    if not clean_name:
        raise HTTPException(status_code=400, detail="Shop Name is required")

    name_lower = clean_name.lower()
    db = get_db()
    now_iso = _utc_now_iso()

    # 1. Existing client with valid sync_token (handles password change or shop rename)
    if body.sync_token and body.sync_token.strip():
        shop = db.execute(
            "SELECT id, shop_name, shop_name_lower, sync_token FROM shops WHERE sync_token = ?",
            (body.sync_token.strip(),),
        ).fetchone()
        if shop:
            # Ensure target shop_name isn't already taken by a different shop
            conflict = db.execute(
                "SELECT id FROM shops WHERE shop_name_lower = ? AND id != ?",
                (name_lower, shop["id"]),
            ).fetchone()
            if conflict:
                raise HTTPException(status_code=409, detail="That Shop Name is already registered to another shop")

            if body.password and body.password.strip():
                if len(body.password.strip()) < 6:
                    raise HTTPException(status_code=400, detail="Password must be at least 6 characters")
                new_hash = hash_password(body.password.strip())
                db.execute(
                    "UPDATE shops SET shop_name = ?, shop_name_lower = ?, password_hash = ?, updated_at = ? WHERE id = ?",
                    (clean_name, name_lower, new_hash, now_iso, shop["id"]),
                )
            else:
                db.execute(
                    "UPDATE shops SET shop_name = ?, shop_name_lower = ?, updated_at = ? WHERE id = ?",
                    (clean_name, name_lower, now_iso, shop["id"]),
                )
            db.execute("UPDATE sessions SET shop_name = ? WHERE shop_id = ?", (clean_name, shop["id"]))
            db.commit()
            logger.info("Updated shop '%s' (id=%s) registration.", clean_name, shop["id"])
            return {"success": True, "shop_id": shop["id"], "shop_name": clean_name, "sync_token": shop["sync_token"]}

    # 2. Check if shop_name already exists without a matching sync_token
    existing = db.execute(
        "SELECT id, shop_name, password_hash, sync_token FROM shops WHERE shop_name_lower = ?",
        (name_lower,),
    ).fetchone()
    if existing:
        if body.password and verify_password(body.password.strip(), existing["password_hash"]):
            return {
                "success": True,
                "shop_id": existing["id"],
                "shop_name": existing["shop_name"],
                "sync_token": existing["sync_token"],
            }
        raise HTTPException(status_code=409, detail="Shop Name already exists; enter its current password to link")

    # 3. Brand-new shop registration
    raw_pw = (body.password or "owner123").strip()
    if len(raw_pw) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters")

    pw_hash = hash_password(raw_pw)
    sync_token = secrets.token_urlsafe(32)
    cur = db.execute(
        """
        INSERT INTO shops (shop_name, shop_name_lower, password_hash, sync_token, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (clean_name, name_lower, pw_hash, sync_token, now_iso, now_iso),
    )
    db.commit()
    new_shop_id = cur.lastrowid
    logger.info("Registered new shop '%s' (id=%s).", clean_name, new_shop_id)
    return {"success": True, "shop_id": new_shop_id, "shop_name": clean_name, "sync_token": sync_token}


@app.post("/api/client/sync-stats")
def client_sync_data(body: ClientSyncBody, shop: dict = Depends(_require_sync_shop)):
    db = get_db()
    now_iso = _utc_now_iso()
    shop_id = shop["id"]
    effective_name = (body.shop_name or shop["shop_name"]).strip() or shop["shop_name"]
    stats_json = json.dumps(body.stats, ensure_ascii=False)

    db.execute(
        """
        INSERT INTO shop_stats (shop_id, shop_name, stats_json, synced_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(shop_id) DO UPDATE SET
            shop_name = excluded.shop_name,
            stats_json = excluded.stats_json,
            synced_at = excluded.synced_at
        """,
        (shop_id, effective_name, stats_json, now_iso),
    )

    synced_count = 0
    if body.bookings is not None:
        db.execute("DELETE FROM synced_bookings WHERE shop_id = ?", (shop_id,))
        for b in body.bookings[:100]:
            db.execute(
                """
                INSERT INTO synced_bookings (
                    shop_id, article_id, status,
                    customer_name, customer_phone, pickup_date, return_date,
                    advance_amount, balance_amount, synced_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    shop_id,
                    b.article_id.strip()[:24],
                    (b.status or "booked").strip().lower()[:20],
                    b.customer_name.strip()[:60],
                    b.customer_phone.strip()[:24],
                    b.pickup_date.strip()[:16],
                    b.return_date.strip()[:16],
                    float(b.advance_amount or 0),
                    float(b.balance_amount or 0),
                    now_iso,
                ),
            )
            synced_count += 1

    db.execute("DELETE FROM sessions WHERE expires_at < ?", (now_iso,))
    db.commit()
    logger.info("Synced stats & %s booking(s) for shop '%s' (id=%s).", synced_count, effective_name, shop_id)
    return {
        "success": True,
        "shop_id": shop_id,
        "synced_bookings": synced_count,
        "synced_at": now_iso,
    }


def _require_sync_shop(x_sync_token: Optional[str]) -> dict:
    if not x_sync_token:
        raise HTTPException(status_code=401, detail="Missing X-Sync-Token")
    db = get_db()
    shop = db.execute("SELECT id, shop_name FROM shops WHERE sync_token = ?", (x_sync_token,)).fetchone()
    if not shop:
        raise HTTPException(status_code=401, detail="Invalid sync token")
    return dict(shop)


@app.post("/api/client/delete-requests")
def client_create_delete_request(
    body: ClientDeleteRequestBody,
    x_sync_token: Optional[str] = Header(default=None),
):
    shop = _require_sync_shop(x_sync_token)
    db = get_db()
    existing = db.execute(
        "SELECT * FROM delete_requests WHERE shop_id = ? AND local_id = ? AND status = 'pending'",
        (shop["id"], body.local_id),
    ).fetchone()
    if existing:
        return {"success": True, "request": dict(existing), "already_pending": True}

    now_iso = _utc_now_iso()
    cur = db.execute(
        """
        INSERT INTO delete_requests (
            shop_id, local_id, article_id, title, customer_name, price, requested_by, reason, status, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
        """,
        (
            shop["id"],
            body.local_id,
            body.article_id.strip()[:64],
            body.title.strip()[:200],
            body.customer_name.strip()[:200],
            float(body.price or 0),
            body.requested_by.strip()[:120] or "Staff",
            body.reason.strip()[:500],
            now_iso,
        ),
    )
    db.commit()
    row = db.execute("SELECT * FROM delete_requests WHERE id = ?", (cur.lastrowid,)).fetchone()
    return {"success": True, "request": dict(row)}


@app.get("/api/client/delete-requests")
def client_list_delete_requests(x_sync_token: Optional[str] = Header(default=None)):
    shop = _require_sync_shop(x_sync_token)
    db = get_db()
    rows = db.execute(
        """
        SELECT * FROM delete_requests
        WHERE shop_id = ? AND status IN ('pending', 'approved', 'rejected')
        ORDER BY id DESC LIMIT 100
        """,
        (shop["id"],),
    ).fetchall()
    return {"success": True, "items": [dict(r) for r in rows]}


@app.post("/api/client/delete-requests/{req_id}/complete")
def client_complete_delete_request(
    req_id: int,
    x_sync_token: Optional[str] = Header(default=None),
):
    shop = _require_sync_shop(x_sync_token)
    db = get_db()
    db.execute(
        "UPDATE delete_requests SET status = 'completed' WHERE id = ? AND shop_id = ? AND status = 'approved'",
        (req_id, shop["id"]),
    )
    db.commit()
    return {"success": True}


# ---------------------------------------------------------------------------
# Static Frontend & SPA Fallback
# ---------------------------------------------------------------------------
if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/{full_path:path}")
def serve_frontend(full_path: str):
    if full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="Endpoint not found")
    index_file = FRONTEND_DIR / "index.html"
    if not index_file.exists():
        raise HTTPException(status_code=404, detail="Frontend not found")
    return FileResponse(str(index_file))
