"""
routes/system.py — Real-Time SSE, Network Discovery, Setup Wizard, and System Operations.

WHY:
1. Provides the long-lived SSE (Server-Sent Events) endpoint for instant phone-to-laptop sync.
2. Serves local showroom Wi-Fi IP and camera pairing QR codes for mobile staff.
3. Manages first-run setup wizard and persistent studio settings.
4. Delegates QR generation and database backup snapshots to dedicated services.
"""

from __future__ import annotations

import asyncio
import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse

from backend import sse as sse_hub
from backend.config import APP_ENV, APP_VERSION, LICENSE_API_BASE, SHOP_ID, SHOP_NAME, UPLOADS_DIR, get_local_ip_candidates
from backend.database import get_db
from backend.services.auth import (
    get_client_ip,
    log_audit_event,
    require_owner,
    require_staff_or_owner,
)
from backend.services.backup_service import (
    create_database_backup,
    update_inventory_csv_backup,
)
from backend.services.licensing import (
    check_license,
    fetch_central_shops_status,
    initiate_shop_payment,
    register_shop_in_central_api,
    verify_shop_license,
)
from backend.services.qr_service import generate_qr_data_url

router = APIRouter()

PORT = 8000  # Default FastAPI server port


# ---------------------------------------------------------------------------
# Server-Sent Events (SSE) Hub
# ---------------------------------------------------------------------------
@router.get("/events")
async def sse_stream(request: Request):
    """
    Zero-latency Server-Sent Events stream.
    Desktop dashboards connect here to receive immediate updates when mobile phones save bookings.
    """
    queue = asyncio.Queue(maxsize=100)
    sse_hub.add_listener(queue)

    async def event_generator():
        try:
            # Send initial keepalive ping
            yield "event: ping\ndata: {}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=15.0)
                    if isinstance(msg, tuple):
                        event_type, data = msg
                        yield f"event: {event_type}\ndata: {json.dumps(data)}\n\n"
                    else:
                        yield str(msg)
                except asyncio.TimeoutError:
                    # Keepalive heartbeat every 15 seconds
                    yield "event: ping\ndata: {}\n\n"
        except asyncio.CancelledError:
            pass
        except Exception as e:
            pass
        finally:
            sse_hub.remove_listener(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ---------------------------------------------------------------------------
# Network Pairing Info & QR Code
# ---------------------------------------------------------------------------
@router.get("/network-info")
def network_info(port: Optional[int] = None, ip: Optional[str] = None):
    """Returns local LAN IP, candidate LAN IPs, mobile pairing URL, and pre-rendered QR code PNG."""
    active_port = port or PORT
    candidates = get_local_ip_candidates()
    active_ip = ip.strip() if (ip and ip.strip() in candidates) else candidates[0]
    network_url = f"http://{active_ip}:{active_port}"
    mobile_url = f"http://{active_ip}:{active_port}/capture"

    qr_data = generate_qr_data_url(mobile_url)

    return {
        "success": True,
        "ip": active_ip,
        "candidateIps": candidates,
        "candidateCaptureUrls": [f"http://{c}:{active_port}/capture" for c in candidates],
        "port": active_port,
        "networkUrl": network_url,
        "networkCaptureUrl": mobile_url,
        "qrCodeDataUrl": qr_data,
        "instructions": (
            f"1. Connect your phone to the same Wi-Fi.\n"
            f"2. Scan this QR code or open: {mobile_url}\n"
            f"3. Snap lehenga photos and save — bookings will instantly appear here on your laptop!"
        ),
    }


# ---------------------------------------------------------------------------
# Store Inventory Statistics
# ---------------------------------------------------------------------------
@router.get("/stats")
def stats(current_user: dict = Depends(require_staff_or_owner)):
    """Computes showroom inventory counts, stage progression, and financial aggregates in a single SQL pass."""
    db = get_db()
    row = db.execute(
        """
        SELECT
            COUNT(*) AS total_articles,
            COALESCE(SUM(price), 0) AS total_value,
            COALESCE(SUM(advance_amount), 0) AS total_advance,
            COALESCE(SUM(balance_amount), 0) AS total_balance_due,
            COALESCE(SUM(CASE WHEN status = 'booked' OR status IS NULL OR TRIM(status) = '' THEN 1 ELSE 0 END), 0) AS booked_count,
            COALESCE(SUM(CASE WHEN status = 'picked_up' THEN 1 ELSE 0 END), 0) AS picked_up_count,
            COALESCE(SUM(CASE WHEN status = 'returned' THEN 1 ELSE 0 END), 0) AS returned_count
        FROM articles
        """
    ).fetchone()

    return {
        "success": True,
        "total_articles": row["total_articles"],
        "total_value": row["total_value"],
        "total_advance": row["total_advance"],
        "total_balance_due": row["total_balance_due"],
        "booked_count": row["booked_count"],
        "picked_up_count": row["picked_up_count"],
        "returned_count": row["returned_count"],
    }


# ---------------------------------------------------------------------------
# First-Run Setup (Frontend Setup Wizard)
# ---------------------------------------------------------------------------
@router.get("/setup-status")
def setup_status():
    """Check if first-time studio setup has already been completed."""
    db = get_db()
    db.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")

    completed_row = db.execute("SELECT value FROM settings WHERE key = 'first_time_setup_completed'").fetchone()
    is_completed = completed_row is not None and completed_row["value"] == "true"

    shop_row = db.execute("SELECT value FROM settings WHERE key = 'shop_name'").fetchone()
    shop_name = shop_row["value"] if shop_row and shop_row["value"] else ""

    tagline_row = db.execute("SELECT value FROM settings WHERE key = 'shop_tagline'").fetchone()
    shop_tagline = tagline_row["value"] if tagline_row and tagline_row["value"] else "LUXURY BRIDAL ATELIER & STUDIO INVENTORY"

    logo_row = db.execute("SELECT value FROM settings WHERE key = 'shop_logo_url'").fetchone()
    logo_url = logo_row["value"] if logo_row and logo_row["value"] else "/assets/logo.png"

    # Add cache-buster timestamp if custom logo is stored in uploads
    if logo_url.startswith("/uploads/"):
        raw_name = logo_url.split("?")[0].replace("/uploads/", "")
        logo_file = UPLOADS_DIR / raw_name
        if logo_file.exists():
            logo_url = f"/uploads/{raw_name}?t={int(logo_file.stat().st_mtime)}"

    return {
        "success": True,
        "is_completed": is_completed,
        "shop_name": shop_name,
        "shop_tagline": shop_tagline,
        "logo_url": logo_url,
    }


@router.get("/branding")
def get_public_branding():
    """Public showroom branding endpoint for mobile phones and staff cameras (no login required)."""
    db = get_db()
    db.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")

    shop_row = db.execute("SELECT value FROM settings WHERE key = 'shop_name'").fetchone()
    shop_name = shop_row["value"] if shop_row and shop_row["value"] else "Bhavi"

    tagline_row = db.execute("SELECT value FROM settings WHERE key = 'shop_tagline'").fetchone()
    shop_tagline = tagline_row["value"] if tagline_row and tagline_row["value"] else "LUXURY BRIDAL ATELIER & STUDIO INVENTORY"

    logo_row = db.execute("SELECT value FROM settings WHERE key = 'shop_logo_url'").fetchone()
    logo_url = logo_row["value"] if logo_row and logo_row["value"] else "/assets/logo.png"

    if logo_url.startswith("/uploads/"):
        raw_name = logo_url.split("?")[0].replace("/uploads/", "")
        logo_file = UPLOADS_DIR / raw_name
        if logo_file.exists():
            logo_url = f"/uploads/{raw_name}?t={int(logo_file.stat().st_mtime)}"

    return {
        "success": True,
        "shop_name": shop_name,
        "shop_tagline": shop_tagline,
        "logo_url": logo_url,
    }


@router.post("/branding")
async def update_branding(
    request: Request,
    current_user: dict = Depends(require_owner),
):
    """
    Update boutique branding: shop name, tagline, and optional logo image.
    Supports multipart/form-data with logo file upload OR JSON body.
    """
    import base64
    import re as _re
    import time
    from backend.config import UPLOADS_DIR

    content_type = request.headers.get("content-type", "")
    if "multipart/form-data" in content_type:
        form = await request.form()
        shop_name = (form.get("shop_name") or "").strip()
        shop_tagline = (form.get("shop_tagline") or "").strip()
        logo_file = form.get("logo")
        logo_b64 = form.get("logo_base64")
    else:
        payload = await request.json()
        shop_name = (payload.get("shop_name") or "").strip()
        shop_tagline = (payload.get("shop_tagline") or "").strip()
        logo_file = None
        logo_b64 = payload.get("logo_base64")

    db = get_db()
    db.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")

    if shop_name:
        db.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('shop_name', ?)",
            (shop_name,),
        )

    if shop_tagline is not None:
        db.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('shop_tagline', ?)",
            (shop_tagline,),
        )

    logo_updated = False
    try:
        logo_path = UPLOADS_DIR / "shop_logo.png"
        if logo_file and hasattr(logo_file, "read"):
            contents = await logo_file.read()
            if contents:
                logo_path.write_bytes(contents)
                logo_updated = True
        elif logo_b64 and str(logo_b64).strip():
            b64_data = _re.sub(r"^data:[^;]+;base64,", "", str(logo_b64))
            img_bytes = base64.b64decode(b64_data)
            logo_path.write_bytes(img_bytes)
            logo_updated = True
    except Exception as logo_err:
        import logging
        logging.getLogger("system").warning(f"[BRANDING] Logo update failed: {logo_err}")

    if logo_updated:
        ts = int(time.time())
        logo_url = f"/uploads/shop_logo.png?t={ts}"
        db.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('shop_logo_url', ?)",
            (logo_url,),
        )
    else:
        logo_row = db.execute("SELECT value FROM settings WHERE key = 'shop_logo_url'").fetchone()
        logo_url = logo_row["value"] if logo_row and logo_row["value"] else "/assets/logo.png"
        if logo_url.startswith("/uploads/"):
            raw_name = logo_url.split("?")[0].replace("/uploads/", "")
            logo_file_check = UPLOADS_DIR / raw_name
            if logo_file_check.exists():
                logo_url = f"/uploads/{raw_name}?t={int(logo_file_check.stat().st_mtime)}"

    db.commit()

    active_name_row = db.execute("SELECT value FROM settings WHERE key = 'shop_name'").fetchone()
    final_name = active_name_row["value"] if active_name_row else (shop_name or "Bhavi")

    active_tag_row = db.execute("SELECT value FROM settings WHERE key = 'shop_tagline'").fetchone()
    final_tagline = active_tag_row["value"] if active_tag_row else (shop_tagline or "LUXURY BRIDAL ATELIER & STUDIO INVENTORY")

    ip = get_client_ip(request)
    log_audit_event(
        db,
        action="UPDATE_BRANDING",
        username=current_user.get("username", "Admin"),
        role="owner",
        details=f"Updated branding: Name='{final_name}', Tagline='{final_tagline}', LogoChanged={logo_updated}",
        ip_address=ip,
    )

    await sse_hub.broadcast("SETTINGS_UPDATED", {
        "type": "SETTINGS_UPDATED",
        "settings": {
            "shop_name": final_name,
            "shop_tagline": final_tagline,
            "shop_logo_url": logo_url,
        },
    })

    from backend.services.owner_dashboard import trigger_background_sync
    trigger_background_sync()

    return {
        "success": True,
        "shop_name": final_name,
        "shop_tagline": final_tagline,
        "logo_url": logo_url,
    }


@router.post("/setup")
async def complete_first_run_setup(request: Request):
    """Complete one-time first-run setup from the frontend."""
    import base64
    import re as _re
    from backend.config import UPLOADS_DIR

    # Accept multipart form OR JSON body
    content_type = request.headers.get("content-type", "")
    if "multipart/form-data" in content_type:
        form = await request.form()
        raw_name = (form.get("shop_name") or "").strip()
        logo_file = form.get("logo")
        logo_b64 = None
    else:
        payload = await request.json()
        raw_name = (payload.get("shop_name") or "").strip()
        logo_b64 = payload.get("logo_base64")  # Optional base64 data URI or raw base64
        logo_file = None

    db = get_db()
    db.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")

    shop_name = raw_name if raw_name else "Bhavi"

    db.execute(
        "INSERT OR REPLACE INTO settings (key, value) VALUES ('shop_name', ?)",
        (shop_name,),
    )
    db.execute(
        "INSERT OR REPLACE INTO settings (key, value) VALUES ('first_time_setup_completed', 'true')",
    )

    # Handle logo upload
    logo_url = "/assets/logo.png"
    try:
        logo_path = UPLOADS_DIR / "shop_logo.png"
        if logo_file and hasattr(logo_file, 'read'):
            contents = await logo_file.read()
            if contents:
                logo_path.write_bytes(contents)
                logo_url = "/uploads/shop_logo.png"
        elif logo_b64:
            # Strip data URI prefix if present: data:image/png;base64,...
            b64_data = _re.sub(r'^data:[^;]+;base64,', '', logo_b64)
            img_bytes = base64.b64decode(b64_data)
            logo_path.write_bytes(img_bytes)
            logo_url = "/uploads/shop_logo.png"
    except Exception as logo_err:
        import logging
        logging.getLogger("system").warning(f"[SETUP] Logo save failed: {logo_err}")

    db.execute(
        "INSERT OR REPLACE INTO settings (key, value) VALUES ('shop_logo_url', ?)",
        (logo_url,),
    )
    db.commit()

    # Register shop in central license API and persist assigned shop_id (best-effort)
    registered_shop_id = None
    try:
        registered_shop_id, _ = register_shop_in_central_api(shop_name)
    except Exception:
        pass

    ip = get_client_ip(request)
    log_audit_event(
        db,
        action="FIRST_RUN_SETUP",
        username="Admin",
        role="owner",
        details=f"First-time setup completed: Shop Name set to '{shop_name}'",
        ip_address=ip,
    )

    await sse_hub.broadcast("SETTINGS_UPDATED", {
        "type": "SETTINGS_UPDATED",
        "settings": {
            "shop_name": shop_name,
            "shop_logo_url": logo_url,
            "first_time_setup_completed": "true",
        },
    })

    from backend.services.owner_dashboard import trigger_background_sync
    trigger_background_sync()

    return {
        "success": True,
        "is_completed": True,
        "shop_id": registered_shop_id,
        "shop_name": shop_name,
        "logo_url": logo_url,
        "message": f"First-time setup completed successfully for '{shop_name}'.",
    }


# ---------------------------------------------------------------------------
# Dynamic Subscription & License Verification System
# ---------------------------------------------------------------------------
@router.get("/license/config")
def get_license_config():
    """Returns local license configuration identifier (SHOP_ID, SHOP_NAME, API base)."""
    db = get_db()
    db_id = db.execute("SELECT value FROM settings WHERE key = 'shop_id'").fetchone()
    db_name = db.execute("SELECT value FROM settings WHERE key = 'shop_name'").fetchone()
    
    cfg_id = SHOP_ID
    if cfg_id is None and db_id and db_id["value"] and db_id["value"].isdigit():
        cfg_id = int(db_id["value"])

    cfg_name = SHOP_NAME or (db_name["value"] if db_name and db_name["value"] else "")

    return {
        "success": True,
        "config": {
            "SHOP_ID": cfg_id,
            "SHOP_NAME": cfg_name,
            "LICENSE_API_BASE": LICENSE_API_BASE,
        }
    }


@router.get("/license-status")
@router.get("/license/status")
def license_status(
    shop_id: Optional[int] = None,
    shop_name: Optional[str] = None,
):
    """
    Check subscription and license activation status using central license checker.
    Called on every app boot. If offline, evaluates cached license within 7 days.
    """
    result = verify_shop_license(shop_id=shop_id, shop_name=shop_name)
    shop = result.get("shop") or {}

    return {
        "success": True,
        "allowed": result.get("allowed", False),
        "is_active": result.get("is_active", False),
        "shop": shop,
        "shop_name": shop.get("shop_name", shop_name or ""),
        "message": result.get("message", ""),
        "offline": result.get("offline", False),
    }


@router.get("/license/shops")
def get_all_shops_status_proxy():
    """
    Transparent proxy to GET https://darshan-seq.onrender.com/shops/status
    Bypasses browser CORS restrictions while retaining identical data shape.
    """
    shops, err = fetch_central_shops_status()
    if shops is None:
        return {
            "success": False,
            "data": [],
            "message": err or "Failed to fetch shops status from central server",
        }
    return {
        "success": True,
        "data": shops,
    }


@router.post("/license/{shop_id}/pay")
@router.post("/license/pay")
def initiate_license_payment(
    shop_id: Optional[int] = None,
    customer_phone: str = "9999999999",
):
    """
    Initiates payment for shop renewal via POST /shops/{shop_id}/pay.
    Returns checkoutUrl for customer UPI QR payment.
    """
    target_id = shop_id or SHOP_ID
    if target_id is None:
        db = get_db()
        db_id = db.execute("SELECT value FROM settings WHERE key = 'shop_id'").fetchone()
        if db_id and db_id["value"] and db_id["value"].isdigit():
            target_id = int(db_id["value"])

    if target_id is None:
        return {
            "success": False,
            "message": "Cannot initiate payment: Missing shop_id.",
        }

    return initiate_shop_payment(shop_id=target_id, customer_phone=customer_phone)


# ---------------------------------------------------------------------------
# Settings Management (Shop Name, WhatsApp Config)
# ---------------------------------------------------------------------------
@router.get("/settings")
def get_settings(current_user: dict = Depends(require_staff_or_owner)):
    db = get_db()
    db.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
    rows = db.execute("SELECT key, value FROM settings").fetchall()
    return {
        "success": True,
        "settings": {row["key"]: row["value"] for row in rows}
    }


@router.post("/settings")
async def update_settings(
    payload: dict,
    request: Request,
    current_user: dict = Depends(require_owner),
):
    """Update studio settings. Restricted to showroom Owner."""
    db = get_db()
    db.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
    for k, v in payload.items():
        db.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
            (str(k), str(v))
        )
    db.commit()

    ip = get_client_ip(request)
    log_audit_event(
        db,
        action="UPDATE_SETTINGS",
        username=current_user["username"],
        role="owner",
        details=f"Updated keys: {', '.join(payload.keys())}",
        ip_address=ip,
    )

    rows = db.execute("SELECT key, value FROM settings").fetchall()
    settings_dict = {row["key"]: row["value"] for row in rows}

    await sse_hub.broadcast("SETTINGS_UPDATED", {
        "type": "SETTINGS_UPDATED",
        "settings": settings_dict,
    })

    return {
        "success": True,
        "settings": settings_dict,
    }


# ---------------------------------------------------------------------------
# Version & Backups
# ---------------------------------------------------------------------------
@router.get("/version")
def get_app_version():
    """Return the installed application version."""
    return {
        "success": True,
        "version": APP_VERSION,
        "env": APP_ENV,
    }


@router.post("/backup-now")
@router.post("/backup")
def trigger_manual_backup(
    request: Request,
    current_user: dict = Depends(require_owner),
):
    """
    Creates an immediate CSV backup (inventory_backup.csv) and SQLite database snapshot
    exclusively inside the backups/ folder (not in the open app root).
    """
    csv_result = update_inventory_csv_backup()
    backup_name = create_database_backup()

    if not backup_name and not csv_result.get("success"):
        raise HTTPException(status_code=500, detail="Database file not found or could not be backed up.")

    ip = get_client_ip(request)
    log_audit_event(
        get_db(),
        action="MANUAL_BACKUP",
        username=current_user["username"],
        role="owner",
        details=f"Backup created: {csv_result.get('filename')} ({csv_result.get('count', 0)} items), Snapshot: {backup_name}",
        ip_address=ip,
    )

    return {
        "success": True,
        "backup_name": backup_name,
        "csv_backup": csv_result.get("filename"),
        "count": csv_result.get("count", 0),
        "message": csv_result.get("message") or f"Backup updated successfully as '{csv_result.get('filename')}'.",
    }

