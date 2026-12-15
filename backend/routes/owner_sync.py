"""
routes/owner_sync.py — Main App API endpoints for Owner Dashboard password & sync.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.config import DEFAULT_OWNER_PASSWORD
from backend.services.owner_dashboard import (
    compute_shop_stats,
    get_dashboard_config,
    push_shop_stats,
    update_owner_password,
)

router = APIRouter(prefix="/owner-sync", tags=["owner-sync"])


class OwnerPasswordBody(BaseModel):
    password: str = Field(..., min_length=6, max_length=128)


@router.get("/config")
def get_config():
    cfg = get_dashboard_config()
    return {
        "shop_name": cfg["shop_name"],
        "dashboard_url": cfg["dashboard_url"],
        "is_registered": bool(cfg["sync_token"]),
        "password_customized": cfg["password_customized"],
        "default_password_hint": None if cfg["password_customized"] else DEFAULT_OWNER_PASSWORD,
        "preview_stats": compute_shop_stats(),
    }


@router.post("/password")
def set_password(body: OwnerPasswordBody):
    result = update_owner_password(body.password)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("detail") or "Failed to update password")
    return result


@router.post("/stats")
def sync_stats():
    result = push_shop_stats()
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("detail") or "Sync failed")
    return result
