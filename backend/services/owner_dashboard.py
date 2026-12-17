"""
services/owner_dashboard.py — Client-side bridge to the remote Owner Dashboard.

WHY:
  Each Main App installation has a `shop_name` which serves as its Owner Dashboard
  login username. On startup (or when shop_name / bookings change), this service
  automatically registers `shop_name` + default password (`owner123`) with the
  Owner Dashboard server, stores the returned per-shop `sync_token` silently in
  SQLite `settings`, and pushes lightweight cash/booking data.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import urllib.error
import urllib.request
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from backend.config import DEFAULT_OWNER_PASSWORD, OWNER_DASHBOARD_URL
from backend.database import get_db

logger = logging.getLogger("lehenga_app")
_HTTP_TIMEOUT = 10


def get_dashboard_config(db: Optional[sqlite3.Connection] = None) -> Dict[str, Any]:
    conn = db or get_db()
    rows = conn.execute(
        """
        SELECT key, value FROM settings
        WHERE key IN ('shop_name', 'owner_sync_token', 'owner_registered_shop_name', 'owner_password_customized')
        """
    ).fetchall()
    kv = {r["key"]: (r["value"] or "").strip() for r in rows}

    return {
        "dashboard_url": OWNER_DASHBOARD_URL,
        "shop_name": kv.get("shop_name", ""),
        "sync_token": kv.get("owner_sync_token", ""),
        "registered_shop_name": kv.get("owner_registered_shop_name", ""),
        "password_customized": kv.get("owner_password_customized") == "1",
    }


def _http_json(
    method: str,
    url: str,
    payload: Optional[Dict[str, Any]] = None,
    sync_token: Optional[str] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    headers = {
        "Accept": "application/json",
        "User-Agent": "Bhavi-Client/2.4",
    }
    if sync_token:
        headers["X-Sync-Token"] = sync_token

    data_bytes = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT) as resp:
            raw = resp.read().decode("utf-8")
            return (json.loads(raw) if raw else {}), None
    except urllib.error.HTTPError as e:
        detail = f"Dashboard server returned HTTP {e.code}"
        try:
            body = json.loads(e.read().decode("utf-8"))
            if isinstance(body, dict) and body.get("detail"):
                detail = str(body["detail"])
        except Exception:
            pass
        logger.warning("[OWNER SYNC] HTTP error %s calling %s: %s", e.code, url, detail)
        return None, detail
    except urllib.error.URLError as e:
        logger.warning("[OWNER SYNC] Network error calling %s: %s", url, e)
        return None, "Cannot reach Owner Dashboard server. Check internet connection."
    except Exception as e:
        logger.error("[OWNER SYNC] Unexpected error calling %s: %s", url, e)
        return None, "Failed to communicate with Owner Dashboard server."


def ensure_registered_with_server(
    password: Optional[str] = None,
    db: Optional[sqlite3.Connection] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """
    Ensure this shop is registered on the Owner Dashboard server.
    If `password` is provided, updates the owner password on the server.
    If not registered yet, registers with `shop_name` + `DEFAULT_OWNER_PASSWORD`.
    Returns (sync_token, error_message).
    """
    conn = db or get_db()
    cfg = get_dashboard_config(conn)
    shop_name = cfg["shop_name"].strip()
    if not shop_name:
        return None, "Shop Name is not set yet. Complete initial setup first."

    existing_token = cfg["sync_token"]
    needs_register = (
        not existing_token
        or password is not None
        or cfg["registered_shop_name"].lower() != shop_name.lower()
    )
    if not needs_register:
        return existing_token, None

    payload: Dict[str, Any] = {"shop_name": shop_name}
    if existing_token:
        payload["sync_token"] = existing_token
    if password is not None:
        payload["password"] = password.strip()
    elif not existing_token:
        payload["password"] = DEFAULT_OWNER_PASSWORD

    res, err = _http_json("POST", f"{cfg['dashboard_url']}/api/client/register", payload)
    if err or not res or not res.get("sync_token"):
        return None, err or "Failed to register shop on Owner Dashboard."

    new_token = str(res["sync_token"]).strip()
    conn.execute(
        "INSERT OR REPLACE INTO settings (key, value) VALUES ('owner_sync_token', ?)",
        (new_token,),
    )
    conn.execute(
        "INSERT OR REPLACE INTO settings (key, value) VALUES ('owner_registered_shop_name', ?)",
        (shop_name,),
    )
    if password is not None:
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('owner_password_customized', '1')"
        )
    conn.commit()
    return new_token, None


def compute_shop_stats(db: Optional[sqlite3.Connection] = None) -> Dict[str, Any]:
    conn = db or get_db()
    today_str = date.today().isoformat()

    row = conn.execute(
        """
        SELECT
            COUNT(*) AS total_articles,
            SUM(CASE WHEN status IN ('booked', 'picked_up') THEN 1 ELSE 0 END) AS active_bookings,
            SUM(CASE WHEN pickup_date = ? THEN 1 ELSE 0 END) AS todays_pickups,
            SUM(CASE WHEN return_date = ? THEN 1 ELSE 0 END) AS todays_returns,
            COALESCE(SUM(COALESCE(price, 0)), 0) AS total_booking_value,
            COALESCE(SUM(COALESCE(advance_amount, 0)), 0) AS total_advance_collected,
            COALESCE(SUM(COALESCE(balance_amount, 0)), 0) AS pending_balance,
            COALESCE(SUM(COALESCE(security_deposit, 0)), 0) AS total_security_deposit
        FROM articles
        """,
        (today_str, today_str),
    ).fetchone()

    return {
        "total_articles": int(row["total_articles"] or 0),
        "active_bookings": int(row["active_bookings"] or 0),
        "todays_pickups": int(row["todays_pickups"] or 0),
        "todays_returns": int(row["todays_returns"] or 0),
        "total_booking_value": round(float(row["total_booking_value"] or 0), 2),
        "total_advance_collected": round(float(row["total_advance_collected"] or 0), 2),
        "pending_balance": round(float(row["pending_balance"] or 0), 2),
        "total_security_deposit": round(float(row["total_security_deposit"] or 0), 2),
        "report_date": today_str,
    }


def collect_bookings_snapshot(db: Optional[sqlite3.Connection] = None) -> List[Dict[str, Any]]:
    """
    Collect only minimal, essential booking details (no photos, notes, or extra fields)
    for active or due items so server storage stays tiny.
    """
    conn = db or get_db()
    rows = conn.execute(
        """
        SELECT
            article_id, status, customer_name, customer_phone,
            pickup_date, return_date, advance_amount, balance_amount
        FROM articles
        WHERE LOWER(COALESCE(status, 'booked')) IN ('booked', 'picked_up')
           OR COALESCE(balance_amount, 0) > 0
        ORDER BY id DESC
        LIMIT 100
        """
    ).fetchall()

    items: List[Dict[str, Any]] = []
    for r in rows:
        items.append(
            {
                "article_id": str(r["article_id"] or "")[:24],
                "status": str(r["status"] or "booked")[:20],
                "customer_name": str(r["customer_name"] or "")[:60],
                "customer_phone": str(r["customer_phone"] or "")[:24],
                "pickup_date": str(r["pickup_date"] or "")[:16],
                "return_date": str(r["return_date"] or "")[:16],
                "advance_amount": float(r["advance_amount"] or 0),
                "balance_amount": float(r["balance_amount"] or 0),
            }
        )
    return items


def push_shop_stats(db: Optional[sqlite3.Connection] = None) -> Dict[str, Any]:
    conn = db or get_db()
    token, err = ensure_registered_with_server(db=conn)
    if err or not token:
        return {"success": False, "detail": err or "Shop registration failed."}

    cfg = get_dashboard_config(conn)
    stats = compute_shop_stats(conn)
    bookings = collect_bookings_snapshot(conn)
    res, err = _http_json(
        "POST",
        f"{cfg['dashboard_url']}/api/client/sync-stats",
        {"shop_name": cfg["shop_name"], "stats": stats, "bookings": bookings},
        sync_token=token,
    )
    if err:
        return {"success": False, "detail": err}
    return {
        "success": True,
        "shop_name": cfg["shop_name"],
        "stats": stats,
        "synced_bookings": (res or {}).get("synced_bookings", len(bookings)),
        "synced_at": (res or {}).get("synced_at"),
    }


def update_owner_password(new_password: str, db: Optional[sqlite3.Connection] = None) -> Dict[str, Any]:
    conn = db or get_db()
    clean_pw = new_password.strip()
    if len(clean_pw) < 6:
        return {"success": False, "detail": "Password must be at least 6 characters."}

    token, err = ensure_registered_with_server(password=clean_pw, db=conn)
    if err or not token:
        return {"success": False, "detail": err or "Failed to update owner password."}

    sync_res = push_shop_stats(db=conn)
    return {
        "success": True,
        "shop_name": get_dashboard_config(conn)["shop_name"],
        "synced_bookings": sync_res.get("synced_bookings", 0),
    }


def trigger_background_sync() -> None:
    """
    Fire-and-forget background sync (auto-registers shop_name + default password if needed).
    Never blocks or fails the local operation if offline.
    """
    try:
        cfg = get_dashboard_config()
        if not cfg["shop_name"]:
            return
    except Exception:
        return

    def _worker() -> None:
        try:
            res = push_shop_stats()
            if not res.get("success"):
                logger.warning("[OWNER SYNC] Background sync skipped/failed: %s", res.get("detail"))
        except Exception as exc:
            logger.warning("[OWNER SYNC] Background sync error: %s", exc)

    threading.Thread(target=_worker, daemon=True).start()


def submit_delete_request(
    article: Dict[str, Any],
    requested_by: str = "Staff",
    reason: str = "",
    db: Optional[sqlite3.Connection] = None,
) -> Dict[str, Any]:
    """Send a staff article-delete approval request to the remote Owner Dashboard."""
    conn = db or get_db()
    cfg = get_dashboard_config(conn)
    token, err = ensure_registered_with_server(db=conn)
    if err or not token:
        return {"success": False, "detail": err or "Cannot reach Owner Dashboard to send delete request."}

    payload = {
        "local_id": int(article["id"]),
        "article_id": str(article.get("article_id") or ""),
        "title": str(article.get("title") or article.get("category") or ""),
        "customer_name": str(article.get("customer_name") or ""),
        "price": float(article.get("price") or 0),
        "requested_by": str(requested_by or "Staff"),
        "reason": str(reason or ""),
    }
    res, req_err = _http_json(
        "POST",
        f"{cfg['dashboard_url']}/api/client/delete-requests",
        payload,
        sync_token=token,
    )
    if req_err or not res or not res.get("success"):
        err_msg = req_err or "Owner Dashboard rejected delete request."
        if "method not allowed" in err_msg.lower() or "endpoint not found" in err_msg.lower():
            err_msg = (
                f"Owner Dashboard ({cfg['dashboard_url']}) does not have the delete-approval update deployed yet. "
                "Please redeploy the updated owner-dashboard/ folder."
            )
        return {"success": False, "detail": err_msg}

    remote_req = res.get("request") or {}
    remote_id = remote_req.get("id")

    existing = conn.execute(
        "SELECT id FROM delete_requests WHERE local_id = ? AND status = 'pending'",
        (int(article["id"]),),
    ).fetchone()
    if existing:
        conn.execute(
            "UPDATE delete_requests SET remote_request_id = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (remote_id, existing["id"]),
        )
    else:
        conn.execute(
            """
            INSERT INTO delete_requests (local_id, article_id, remote_request_id, status, requested_by, reason)
            VALUES (?, ?, ?, 'pending', ?, ?)
            """,
            (
                int(article["id"]),
                payload["article_id"],
                remote_id,
                payload["requested_by"],
                payload["reason"],
            ),
        )
    conn.commit()
    return {"success": True, "remote_request_id": remote_id, "already_pending": bool(res.get("already_pending"))}


def fetch_remote_delete_requests(db: Optional[sqlite3.Connection] = None) -> List[Dict[str, Any]]:
    """Fetch pending/approved/rejected delete requests for this shop from the Owner Dashboard."""
    conn = db or get_db()
    cfg = get_dashboard_config(conn)
    token = cfg.get("sync_token")
    if not token:
        return []
    res, err = _http_json(
        "GET",
        f"{cfg['dashboard_url']}/api/client/delete-requests",
        sync_token=token,
    )
    if err or not res:
        return []
    return list(res.get("items") or [])


def ack_remote_delete_complete(remote_request_id: int, db: Optional[sqlite3.Connection] = None) -> None:
    """Acknowledge to the Owner Dashboard that the approved local deletion is complete."""
    if not remote_request_id:
        return
    conn = db or get_db()
    cfg = get_dashboard_config(conn)
    token = cfg.get("sync_token")
    if not token:
        return
    _http_json(
        "POST",
        f"{cfg['dashboard_url']}/api/client/delete-requests/{int(remote_request_id)}/complete",
        {},
        sync_token=token,
    )
