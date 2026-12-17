"""
routes/articles.py — Secure Article CRUD, Dues Clearout, and Inventory Endpoints.

WHY:
1. Enforces Role-Based Access Control (RBAC):
   - Listing, viewing, and creating articles: Staff and Owner.
   - Deleting articles, clearing dues, and CSV exports: Strictly Owner only.
2. Delegates image processing & validation to services/image_service.py.
3. Delegates formula-safe spreadsheet export to services/export_service.py.
4. Preserves server-enforced financial invariants (balance = max(0.0, price - advance)).
5. Emits real-time SSE broadcasts on create, update, delete, and dues clearout.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from typing import Any, Optional

logger = logging.getLogger(__name__)

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status

from backend.config import DATA_DIR
from backend.database import (
    article_row_to_dict,
    generate_article_id,
    get_db,
    mark_article_id_used,
    release_article_id,
)
from backend.models import ArticleUpdate, ClearDuesRequest
from backend.services.auth import (
    get_client_ip,
    log_audit_event,
    require_owner,
    require_staff_or_owner,
)
from backend.services.backup_service import update_inventory_csv_backup
from backend.services.export_service import generate_inventory_csv_response
from backend.services.image_service import save_article_image
from backend.sse import broadcast
from backend.services.owner_dashboard import (
    ack_remote_delete_complete,
    fetch_remote_delete_requests,
    submit_delete_request,
    trigger_background_sync,
)

router = APIRouter()


# ---------------------------------------------------------------------------
# Database Helpers
# ---------------------------------------------------------------------------
def _get_or_404(article_id: int) -> dict:
    """Retrieve an article by its integer ID or raise 404."""
    db = get_db()
    row = db.execute("SELECT * FROM articles WHERE id = ?", (article_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Article not found.")
    return article_row_to_dict(row)


def _normalize_aadhaar(value: Optional[str]) -> Optional[str]:
    """Strip spaces/dashes from Aadhaar input and validate 12 digits if non-empty."""
    if value is None:
        return None
    cleaned = re.sub(r"[\s\-]", "", str(value)).strip()
    if not cleaned:
        return None
    if not re.fullmatch(r"\d{12}", cleaned):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Aadhaar number must be exactly 12 digits.",
        )
    return cleaned


_background_tasks: set[asyncio.Task] = set()


def _on_bg_task_done(task: asyncio.Task) -> None:
    _background_tasks.discard(task)
    if not task.cancelled():
        exc = task.exception()
        if exc is not None:
            logger.warning(f"[BG_TASK] Isolated background task error: {exc}")


def _spawn_background(coro) -> asyncio.Task:
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_on_bg_task_done)
    return task


def _remove_upload_file(img_path: Optional[str]) -> None:
    """Safely delete an uploaded image from disk (skipping seeded sample images)."""
    if img_path and "sample_" not in img_path:
        try:
            full_path = DATA_DIR / img_path.lstrip("/")
            if full_path.exists():
                full_path.unlink(missing_ok=True)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@router.get("/articles")
def list_articles(
    search: Optional[str] = None,
    category: Optional[str] = None,
    salesman: Optional[str] = None,
    stage: Optional[str] = None,
    sort: Optional[str] = "lexical",
    current_user: dict = Depends(require_staff_or_owner),
):
    """
    List articles with optional search, category, and stage filters.
    Defaults to lexical (A-Z) order by customer name and garment details.
    Accessible by staff and owner.
    """
    db = get_db()
    query = "SELECT * FROM articles WHERE 1=1"
    params = []

    if search:
        search_pattern = f"%{search.strip()}%"
        query += """ AND (
            article_id LIKE ? OR
            title LIKE ? OR
            customer_name LIKE ? OR
            customer_phone LIKE ? OR
            customer_alt_phone LIKE ? OR
            aadhaar_number LIKE ? OR
            salesman_name LIKE ?
        )"""
        params.extend([search_pattern] * 7)

    if category and category.lower() != "all":
        query += " AND category = ?"
        params.append(category)

    if salesman:
        query += " AND salesman_name = ?"
        params.append(salesman)

    if stage and stage.lower() != "all":
        st_clean = stage.lower().strip()
        if st_clean in ("not_returned", "overdue"):
            query += " AND status != 'returned' AND return_date IS NOT NULL AND TRIM(return_date) != '' AND TRIM(return_date) <= date('now', 'localtime')"
        else:
            query += " AND status = ?"
            params.append(st_clean)

    if sort == "newest":
        query += " ORDER BY created_at DESC"
    else:
        # Default: Lexical order by customer name, falling back to title and article_id
        query += " ORDER BY LOWER(COALESCE(NULLIF(TRIM(customer_name), ''), NULLIF(TRIM(title), ''), article_id)) ASC, article_id ASC"
    rows = db.execute(query, params).fetchall()
    return {
        "success": True,
        "count": len(rows),
        "articles": [article_row_to_dict(r) for r in rows],
    }


@router.get("/articles/next-id")
def get_next_id(current_user: dict = Depends(require_staff_or_owner)):
    """Generate the next sequential formatted article ID (e.g. '0001', '0002')."""
    db = get_db()
    next_id = generate_article_id(db)
    return {"success": True, "next_id": next_id}


@router.get("/articles/by-code/{code}")
def get_article_by_code(
    code: str,
    current_user: dict = Depends(require_staff_or_owner),
):
    """
    Fetch a single article by its article code (e.g. '0001', 'LEH-01').
    Supports exact match, case-insensitive match, and numeric zero-padded sequence search.
    """
    clean_code = (code or "").strip().lstrip("#").strip()
    if not clean_code:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Article code cannot be empty.",
        )

    try:
        db = get_db()
        # 1. Direct or case-insensitive match on article_id
        row = db.execute(
            "SELECT * FROM articles WHERE UPPER(TRIM(article_id)) = UPPER(?)",
            (clean_code,),
        ).fetchone()

        # 2. If not found and input is numeric (e.g. '1'), try 4-digit zero-padding (e.g. '0001')
        if not row and clean_code.isdigit() and len(clean_code) < 4:
            padded = clean_code.zfill(4)
            row = db.execute(
                "SELECT * FROM articles WHERE UPPER(TRIM(article_id)) = UPPER(?)",
                (padded,),
            ).fetchone()

        # 3. If not found and input is numeric, also check primary key id
        if not row and clean_code.isdigit():
            row = db.execute(
                "SELECT * FROM articles WHERE id = ?",
                (int(clean_code),),
            ).fetchone()

        if not row:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Article '{clean_code}' not found.",
            )

        return {"success": True, "article": article_row_to_dict(row)}
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"Error fetching article by code '{clean_code}': {exc}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve article details.",
        )


@router.get("/articles/{article_id}")
def get_article(
    article_id: int,
    current_user: dict = Depends(require_staff_or_owner),
):
    """Fetch single article by ID."""
    return {"success": True, "article": _get_or_404(article_id)}


@router.post("/articles", status_code=status.HTTP_201_CREATED)
async def create_article(
    request: Request,
    photo:            UploadFile      = File(...),
    article_id:       Optional[str]   = Form(None),
    title:            Optional[str]   = Form(None),
    category:         Optional[str]   = Form("Bridal"),
    price:            Optional[float] = Form(0),
    security_deposit: Optional[float] = Form(0),
    advance_amount:   Optional[float] = Form(0),
    balance_amount:   Optional[str]   = Form(None),
    notes:            Optional[str]   = Form(""),
    source:           Optional[str]   = Form("phone"),
    customer_name:    Optional[str]   = Form(None),
    customer_phone:   Optional[str]   = Form(None),
    customer_alt_phone: Optional[str] = Form(None),
    customer_address: Optional[str]   = Form(None),
    aadhaar_number:   Optional[str]   = Form(None),
    aadhaar_photo:    Optional[UploadFile] = File(None),
    aadhaar_back_photo: Optional[UploadFile] = File(None),
    pickup_date:      Optional[str]   = Form(None),
    booking_date:     Optional[str]   = Form(None),
    return_date:      Optional[str]   = Form(None),
    salesman_name:    Optional[str]   = Form(None),
    has_jewellery:    Optional[Any]   = Form(0),
    jewellery_details:Optional[str]   = Form(None),
    jewellery_price:  Optional[Any]   = Form(0),
    jewellery_photo:  Optional[UploadFile] = File(None),
    current_user:     dict            = Depends(require_staff_or_owner),
):
    """
    Create a new lehenga booking with photo upload.
    Server-side calculates balance: balance = max(0.0, price - advance).
    """
    if not photo.content_type.startswith("image/"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only image files are allowed.",
        )

    db = get_db()

    # Resolve article ID (0001 to 1000 sequence)
    final_id = (article_id or "").strip() or generate_article_id(db)
    if db.execute("SELECT id FROM articles WHERE article_id = ?", (final_id,)).fetchone():
        final_id = generate_article_id(db)
        if db.execute("SELECT id FROM articles WHERE article_id = ?", (final_id,)).fetchone():
            final_id = f"{final_id}-{uuid.uuid4().hex[:4]}"

    # Save photo using specialized image pipeline (offloaded to worker thread so event loop stays lag-free)
    image_path = await asyncio.to_thread(save_article_image, photo, final_id)

    # Validate & optionally save Aadhaar number and front/back photos
    clean_aadhaar = _normalize_aadhaar(aadhaar_number)
    aadhaar_image_path = None
    if aadhaar_photo and getattr(aadhaar_photo, "filename", None):
        if not (aadhaar_photo.content_type or "").startswith("image/"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only image files are allowed for Aadhaar photo.",
            )
        aadhaar_image_path = await asyncio.to_thread(save_article_image, aadhaar_photo, f"{final_id}_aadhaar")

    aadhaar_back_image_path = None
    if aadhaar_back_photo and getattr(aadhaar_back_photo, "filename", None):
        if not (aadhaar_back_photo.content_type or "").startswith("image/"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only image files are allowed for Aadhaar back photo.",
            )
        aadhaar_back_image_path = await asyncio.to_thread(save_article_image, aadhaar_back_photo, f"{final_id}_aadhaar_back")

    price_f   = max(0.0, float(price or 0))
    advance_f = max(0.0, float(advance_amount or 0))
    balance_f = max(0.0, price_f - advance_f)

    creator_name = (salesman_name or "").strip() or current_user.get("username", "Staff")

    category_val = (category or "Bridal").strip() or "Bridal"
    cust_name_clean = (customer_name or "").strip()
    title_clean = (title or "").strip()
    if (
        not title_clean
        or title_clean.startswith("Booking –")
        or title_clean.startswith("Booking -")
        or (cust_name_clean and title_clean.lower() == cust_name_clean.lower())
    ):
        final_title = category_val
    else:
        final_title = title_clean

    try:
        has_jewel_val = 1 if int(str(has_jewellery or 0).strip() or 0) == 1 else 0
    except Exception:
        has_jewel_val = 0

    jewellery_image_path = None
    if jewellery_photo and getattr(jewellery_photo, "filename", None):
        if not (jewellery_photo.content_type or "").startswith("image/"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only image files are allowed for jewellery photo.",
            )
        jewellery_image_path = await asyncio.to_thread(save_article_image, jewellery_photo, f"{final_id}_jewellery")
        has_jewel_val = 1

    jewel_details_val = (jewellery_details or "").strip() if has_jewel_val else ""

    try:
        jewel_price_val = max(0.0, float(str(jewellery_price or 0).strip() or 0)) if has_jewel_val else 0.0
    except Exception:
        jewel_price_val = 0.0

    db.execute(
        """INSERT INTO articles
           (article_id, title, category, price, security_deposit,
            advance_amount, balance_amount, notes,
            image_path, source, customer_name, customer_phone, customer_alt_phone, customer_address,
            aadhaar_number, aadhaar_image_path, aadhaar_back_image_path,
            pickup_date, booking_date, return_date, salesman_name,
            status, has_jewellery, jewellery_details, jewellery_price, jewellery_image_path)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            final_id,
            final_title,
            category_val,
            price_f,
            max(0.0, float(security_deposit or 0)),
            advance_f,
            balance_f,
            notes or "",
            image_path,
            source or "phone",
            customer_name or None,
            customer_phone or None,
            customer_alt_phone or None,
            customer_address or None,
            clean_aadhaar,
            aadhaar_image_path,
            aadhaar_back_image_path,
            pickup_date or None,
            booking_date or None,
            return_date or None,
            creator_name,
            "booked",
            has_jewel_val,
            jewel_details_val,
            jewel_price_val,
            jewellery_image_path,
        ),
    )
    db.commit()
    mark_article_id_used(final_id)

    new_id = db.execute("SELECT last_insert_rowid()").fetchone()[0]
    article = _get_or_404(new_id)

    ip = get_client_ip(request)
    log_audit_event(
        db,
        action="CREATE_ARTICLE",
        username=current_user.get("username"),
        role=current_user.get("role"),
        target_id=str(new_id),
        details=f"Created article {final_id} (Customer: {customer_name or 'N/A'}, Price: ₹{price_f})",
        ip_address=ip,
    )

    await broadcast("NEW_ARTICLE", article)
    trigger_background_sync()

    # Auto-dispatch WhatsApp booking confirmation with photo in background (never block booking response)
    wa_dispatch = None
    target_cust_phone = (customer_phone or customer_alt_phone or "").strip()
    if target_cust_phone and len(re.sub(r"\D", "", target_cust_phone)) >= 10:
        def _send_wa_bg(art_pk: int, art_code: str) -> None:
            try:
                from backend.services.whatsapp import send_booking_ebill
                wa_ok, wa_msg, _ = send_booking_ebill(art_pk)
                if wa_ok:
                    logger.info(f"[ARTICLE_CREATE] Auto-dispatched WhatsApp confirmation with photo for article #{art_code}")
                else:
                    logger.warning(f"[ARTICLE_CREATE] Auto-dispatch WhatsApp notice: {wa_msg}")
            except Exception as wa_err:
                logger.warning(f"[ARTICLE_CREATE] Auto-dispatch WhatsApp isolated error: {wa_err}")

        _spawn_background(asyncio.to_thread(_send_wa_bg, new_id, final_id))
        wa_dispatch = {"success": True, "queued": True, "message": "WhatsApp confirmation queued in background."}

    return {
        "success": True,
        "message": "Article and photo saved successfully to showroom database!",
        "article": article,
        "whatsapp_dispatch": wa_dispatch,
    }


@router.put("/articles/{article_id}")
async def update_article(
    article_id: int,
    data: ArticleUpdate,
    request: Request,
    current_user: dict = Depends(require_staff_or_owner),
):
    """
    Update article fields.
    If financial fields (price, advance, deposit) are altered, recalculates balance.
    Enforces uniqueness for article_id across all pieces.
    """
    existing = _get_or_404(article_id)

    updates = data.model_dump(exclude_none=True)
    if not updates:
        return {"success": True, "article": existing}

    allowed = {
        "article_id", "title", "category", "price", "security_deposit",
        "advance_amount", "balance_amount", "notes",
        "customer_name", "customer_phone", "customer_alt_phone", "customer_address", "aadhaar_number",
        "pickup_date", "booking_date",
        "return_date", "salesman_name", "status",
        "has_jewellery", "jewellery_details", "jewellery_price",
    }
    fields = [k for k in updates if k in allowed]
    if not fields:
        return {"success": True, "article": existing}

    # Non-destructive update rule: If any field remains blank or empty, do NOT overwrite it — keep existing value
    for f in list(fields):
        val = updates[f]
        if isinstance(val, str) and not val.strip():
            # If incoming value is an empty or whitespace string:
            # If the database already has a value, keep existing value; otherwise omit from update
            if existing.get(f) is not None and str(existing.get(f)).strip() != "":
                updates[f] = existing[f]
            else:
                fields.remove(f)
                updates.pop(f, None)
        elif f == "price":
            # If price <= 0 and existing has a valid positive price, keep existing price
            if (val is None or float(val) <= 0) and float(existing.get("price") or 0) > 0:
                updates[f] = existing["price"]
        elif f == "advance_amount":
            # If advance_amount is None, keep existing advance
            if val is None and existing.get("advance_amount") is not None:
                updates[f] = existing["advance_amount"]

    db = get_db()

    # If article_id is being changed, ensure it's not empty and not in use by another article
    if "article_id" in updates:
        new_aid = str(updates["article_id"]).strip()
        if not new_aid:
            # Fallback to existing article_id instead of failing
            new_aid = existing.get("article_id")
            updates["article_id"] = new_aid
        elif new_aid != existing.get("article_id"):
            collision = db.execute(
                "SELECT id FROM articles WHERE article_id = ? AND id != ?",
                (new_aid, article_id),
            ).fetchone()
            if collision:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Article code '{new_aid}' is already in use by another piece.",
                )
            updates["article_id"] = new_aid

    # Ensure Garment Title contains Collection Category and not customer name
    if "title" in updates:
        t_clean = str(updates["title"] or "").strip()
        c_clean = str(updates.get("category", existing.get("category") or "Bridal")).strip() or "Bridal"
        cust_clean = str(updates.get("customer_name", existing.get("customer_name") or "")).strip()
        if (
            not t_clean
            or t_clean.startswith("Booking –")
            or t_clean.startswith("Booking -")
            or (cust_clean and t_clean.lower() == cust_clean.lower())
        ):
            updates["title"] = c_clean
        else:
            updates["title"] = t_clean

    # If price or advance were updated, enforce server-side balance calculation
    new_price = float(updates.get("price", existing.get("price", 0)))
    new_advance = float(updates.get("advance_amount", existing.get("advance_amount", 0)))
    if "price" in updates or "advance_amount" in updates:
        updates["balance_amount"] = max(0.0, new_price - new_advance)
        if "balance_amount" not in fields:
            fields.append("balance_amount")

    set_clause = ", ".join(f"{f} = ?" for f in fields)
    params = [updates[f] for f in fields] + [article_id]
    db.execute(
        f"UPDATE articles SET {set_clause}, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
        params,
    )
    db.commit()

    if "article_id" in updates and updates["article_id"] != existing.get("article_id"):
        release_article_id(existing.get("article_id"))
        mark_article_id_used(updates["article_id"])

    updated = _get_or_404(article_id)

    ip = get_client_ip(request)
    log_audit_event(
        db,
        action="UPDATE_ARTICLE",
        username=current_user.get("username"),
        role=current_user.get("role"),
        target_id=str(article_id),
        details=f"Updated fields: {', '.join(fields)}",
        ip_address=ip,
    )

    await broadcast("UPDATE_ARTICLE", updated)
    trigger_background_sync()
    return {"success": True, "article": updated}


@router.post("/articles/{article_id}/photo")
async def update_article_photo(
    article_id: int,
    photo: UploadFile = File(...),
    request: Request = None,
    current_user: dict = Depends(require_staff_or_owner),
):
    """
    Replace garment photo for an existing article.
    Validates image, strips metadata, saves medium JPEG, and broadcasts update.
    """
    if not photo.content_type.startswith("image/"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only image files are allowed.",
        )

    article = _get_or_404(article_id)
    new_image_path = await asyncio.to_thread(save_article_image, photo, article.get("article_id") or str(article_id))

    # Remove previous image file in background if not a seeded sample
    old_img = article.get("image_path", "")
    if old_img:
        _spawn_background(asyncio.to_thread(_remove_upload_file, old_img))

    db = get_db()
    db.execute(
        "UPDATE articles SET image_path = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
        (new_image_path, article_id),
    )
    db.commit()

    updated = _get_or_404(article_id)

    ip = get_client_ip(request) if request else None
    log_audit_event(
        db,
        action="UPDATE_ARTICLE_PHOTO",
        username=current_user.get("username"),
        role=current_user.get("role"),
        target_id=str(article_id),
        details=f"Replaced photo for article {article.get('article_id')}",
        ip_address=ip,
    )

    await broadcast("UPDATE_ARTICLE", updated)
    return {
        "success": True,
        "article": updated,
        "message": "Garment photo updated successfully.",
    }


async def _update_article_image_column(
    article_id: int,
    photo: UploadFile,
    column_name: str,
    file_suffix: str,
    audit_action: str,
    success_message: str,
    request: Optional[Request],
    current_user: dict,
):
    """Shared helper to replace front or back Aadhaar card photo and broadcast SSE update."""
    if not (photo.content_type or "").startswith("image/"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only image files are allowed.",
        )

    article = _get_or_404(article_id)
    aid_str = article.get("article_id") or str(article_id)
    new_path = await asyncio.to_thread(save_article_image, photo, f"{aid_str}_{file_suffix}")

    old_path = article.get(column_name, "")
    if old_path:
        _spawn_background(asyncio.to_thread(_remove_upload_file, old_path))

    db = get_db()
    if column_name == "jewellery_image_path":
        db.execute(
            f"UPDATE articles SET {column_name} = ?, has_jewellery = 1, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (new_path, article_id),
        )
    else:
        db.execute(
            f"UPDATE articles SET {column_name} = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (new_path, article_id),
        )
    db.commit()

    updated = _get_or_404(article_id)

    ip = get_client_ip(request) if request else None
    log_audit_event(
        db,
        action=audit_action,
        username=current_user.get("username"),
        role=current_user.get("role"),
        target_id=str(article_id),
        details=f"Updated {file_suffix} photo for article {aid_str}",
        ip_address=ip,
    )

    await broadcast("UPDATE_ARTICLE", updated)
    return {
        "success": True,
        "article": updated,
        "message": success_message,
    }


@router.post("/articles/{article_id}/aadhaar-photo")
async def update_aadhaar_photo(
    article_id: int,
    photo: UploadFile = File(...),
    request: Request = None,
    current_user: dict = Depends(require_staff_or_owner),
):
    """Upload or replace customer Aadhaar card front photo for an existing article."""
    return await _update_article_image_column(
        article_id,
        photo,
        "aadhaar_image_path",
        "aadhaar",
        "UPDATE_AADHAAR_PHOTO",
        "Aadhaar card front photo updated successfully.",
        request,
        current_user,
    )


@router.post("/articles/{article_id}/aadhaar-back-photo")
async def update_aadhaar_back_photo(
    article_id: int,
    photo: UploadFile = File(...),
    request: Request = None,
    current_user: dict = Depends(require_staff_or_owner),
):
    """Upload or replace customer Aadhaar card back photo for an existing article."""
    return await _update_article_image_column(
        article_id,
        photo,
        "aadhaar_back_image_path",
        "aadhaar_back",
        "UPDATE_AADHAAR_BACK_PHOTO",
        "Aadhaar card back photo updated successfully.",
        request,
        current_user,
    )


@router.post("/articles/{article_id}/jewellery-photo")
async def update_jewellery_photo(
    article_id: int,
    photo: UploadFile = File(...),
    request: Request = None,
    current_user: dict = Depends(require_staff_or_owner),
):
    """Upload or replace matching jewellery photo for an existing article."""
    return await _update_article_image_column(
        article_id,
        photo,
        "jewellery_image_path",
        "jewellery",
        "UPDATE_JEWELLERY_PHOTO",
        "Jewellery photo updated successfully.",
        request,
        current_user,
    )


@router.post("/articles/{article_id}/clear-dues")
async def clear_dues(
    article_id: int,
    payload: Optional[ClearDuesRequest] = None,
    request: Request = None,
    current_user: dict = Depends(require_owner),
):
    """
    Stage 2: Customer picks up the article and pays all remaining dues.
    Clears balance to 0, sets status to 'picked_up' (taken by customer).
    """
    article = _get_or_404(article_id)
    db = get_db()
    price = float(article.get("price") or 0)
    old_balance = float(article.get("balance_amount") or 0)

    existing_notes = (article.get("notes") or "").strip()
    reason = f"Dues cleared & garment taken by customer (Owner: {current_user['username']})"
    if payload and payload.notes and payload.notes.strip():
        reason += f": {payload.notes.strip()}"
    new_notes = f"{existing_notes} [{reason}]".strip() if existing_notes else f"[{reason}]"

    # Set advance equal to price so balance becomes 0, and transition to Stage 2: picked_up
    db.execute(
        """
        UPDATE articles
        SET advance_amount = ?, balance_amount = 0, status = 'picked_up', notes = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (price, new_notes, article_id),
    )
    db.commit()

    updated = _get_or_404(article_id)

    ip = get_client_ip(request) if request else None
    log_audit_event(
        db,
        action="CLEAR_DUES_PICKUP",
        username=current_user.get("username"),
        role="owner",
        target_id=str(article_id),
        details=f"Cleared dues of ₹{old_balance} and marked as Picked Up (Taken by Customer) for article {article.get('article_id')}",
        ip_address=ip,
    )

    await broadcast("UPDATE_ARTICLE", updated)
    trigger_background_sync()

    return {
        "success": True,
        "message": f"Dues of ₹{old_balance} cleared. Article marked as Picked Up (Taken by Customer).",
        "article": updated,
    }


@router.post("/articles/{article_id}/pickup")
async def pickup_article(
    article_id: int,
    payload: Optional[ClearDuesRequest] = None,
    request: Request = None,
    current_user: dict = Depends(require_staff_or_owner),
):
    """
    Stage 2: Customer picks up the article.
    If there are remaining dues and user is owner, clears them to 0.
    If balance is already 0, marks as 'picked_up'.
    """
    article = _get_or_404(article_id)
    db = get_db()
    price = float(article.get("price") or 0)
    old_balance = float(article.get("balance_amount") or 0)

    if old_balance > 0 and current_user.get("role") != "owner":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Owner authorization is required to clear pending balance dues.",
        )

    existing_notes = (article.get("notes") or "").strip()
    reason = f"Garment picked up by customer (Handled by: {current_user['username']})"
    if payload and payload.notes and payload.notes.strip():
        reason += f": {payload.notes.strip()}"
    new_notes = f"{existing_notes} [{reason}]".strip() if existing_notes else f"[{reason}]"

    db.execute(
        """
        UPDATE articles
        SET advance_amount = ?, balance_amount = 0, status = 'picked_up', notes = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (price, new_notes, article_id),
    )
    db.commit()

    updated = _get_or_404(article_id)

    ip = get_client_ip(request) if request else None
    log_audit_event(
        db,
        action="PICKUP_ARTICLE",
        username=current_user.get("username"),
        role=current_user.get("role"),
        target_id=str(article_id),
        details=f"Article {article.get('article_id')} picked up by customer (dues ₹{old_balance} settled)",
        ip_address=ip,
    )

    await broadcast("UPDATE_ARTICLE", updated)
    trigger_background_sync()

    return {
        "success": True,
        "message": f"Article {article.get('article_id')} marked as Picked Up (Taken by Customer).",
        "article": updated,
    }


async def _remove_article_and_files(
    article: dict,
    audit_action: str,
    details: str,
    request: Optional[Request],
    current_user: dict,
    role_override: Optional[str] = None,
) -> None:
    """Shared helper to delete article record, remove upload files in background, audit, and broadcast."""
    article_id = article["id"]
    for key in ("image_path", "aadhaar_image_path", "aadhaar_back_image_path", "jewellery_image_path"):
        p = article.get(key, "")
        if p:
            _spawn_background(asyncio.to_thread(_remove_upload_file, p))

    db = get_db()
    db.execute("DELETE FROM articles WHERE id = ?", (article_id,))
    db.commit()
    release_article_id(article.get("article_id"))

    ip = get_client_ip(request) if request else None
    log_audit_event(
        db,
        action=audit_action,
        username=current_user.get("username"),
        role=role_override or current_user.get("role"),
        target_id=str(article_id),
        details=details,
        ip_address=ip,
    )

    await broadcast("DELETE_ARTICLE", {"id": article_id})
    trigger_background_sync()


@router.post("/articles/{article_id}/return")
@router.post("/articles/{article_id}/return-and-delete")
async def return_article(
    article_id: int,
    payload: Optional[ClearDuesRequest] = None,
    request: Request = None,
    current_user: dict = Depends(require_staff_or_owner),
):
    """
    Stage 3: Customer returns the article back to the showroom.
    Removes the article's uploaded photos from disk and removes its record from the database.
    Does NOT touch, modify, or harm any backup files in backups/.
    """
    article = _get_or_404(article_id)
    await _remove_article_and_files(
        article,
        "RETURN_ARTICLE",
        f"Article {article.get('article_id')} returned by customer — photo and database record removed",
        request,
        current_user,
    )
    return {
        "success": True,
        "deleted": True,
        "message": f"Article {article.get('article_id')} returned. Photo and database record removed.",
        "id": article_id,
    }


async def execute_approved_delete_requests() -> int:
    """Poll Owner Dashboard for approved/rejected delete requests and delete approved articles locally."""
    db = get_db()
    pending_rows = db.execute(
        "SELECT id, local_id, remote_request_id FROM delete_requests WHERE status = 'pending'"
    ).fetchall()
    if not pending_rows:
        return 0

    remote_items = await asyncio.to_thread(fetch_remote_delete_requests)
    if not remote_items:
        return 0

    by_remote_id = {r.get("id"): r for r in remote_items if r.get("id") is not None}
    by_local_id = {r.get("local_id"): r for r in remote_items if r.get("local_id") is not None}
    executed = 0

    for row in pending_rows:
        remote = by_remote_id.get(row["remote_request_id"]) or by_local_id.get(row["local_id"])
        if not remote:
            continue
        r_status = (remote.get("status") or "").lower()
        if r_status == "approved":
            art_row = db.execute("SELECT * FROM articles WHERE id = ?", (row["local_id"],)).fetchone()
            if art_row:
                art = dict(art_row)
                await _remove_article_and_files(
                    art,
                    "DELETE_ARTICLE_APPROVED",
                    f"Owner approved deletion of article {art.get('article_id')} ({art.get('title')})",
                    None,
                    {"username": "Owner", "role": "owner"},
                    role_override="owner",
                )
            db.execute(
                "UPDATE delete_requests SET status = 'completed', updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (row["id"],),
            )
            db.commit()
            if remote.get("id"):
                _spawn_background(asyncio.to_thread(ack_remote_delete_complete, int(remote["id"])))
            executed += 1
        elif r_status == "rejected":
            db.execute(
                "UPDATE delete_requests SET status = 'rejected', updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (row["id"],),
            )
            db.commit()

    return executed


@router.post("/articles/{article_id}/request-delete")
@router.delete("/articles/{article_id}")
async def delete_article(
    article_id: int,
    request: Request,
    current_user: dict = Depends(require_staff_or_owner),
):
    """
    Send an article deletion request to the remote Owner Dashboard.
    The article is NOT deleted until the Owner approves it from the Owner Dashboard.
    """
    article = _get_or_404(article_id)
    requester = current_user.get("username") or "Staff"
    res = await asyncio.to_thread(submit_delete_request, article, requester, "")
    if not res.get("success"):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=res.get("detail") or "Could not send delete request to Owner Dashboard.",
        )

    db = get_db()
    ip = get_client_ip(request)
    log_audit_event(
        db,
        action="REQUEST_DELETE_ARTICLE",
        username=requester,
        role=current_user.get("role"),
        target_id=str(article_id),
        details=f"Sent delete approval request to Owner Dashboard for article {article.get('article_id')}",
        ip_address=ip,
    )

    return {
        "success": True,
        "pending_approval": True,
        "already_pending": bool(res.get("already_pending")),
        "message": f"Delete request sent to Owner Dashboard for article {article['article_id']}. Waiting for Owner approval.",
    }


@router.get("/export/csv")
def export_csv(current_user: dict = Depends(require_owner)):
    """
    Download complete showroom inventory as CSV and syncs inventory_backup.csv.
    Protected with require_owner and formula injection sanitization.
    """
    try:
        update_inventory_csv_backup()
    except Exception:
        pass
    return generate_inventory_csv_response()


