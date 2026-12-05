"""
models.py — Pydantic schemas for request bodies and responses.

Keep it flat: one model per domain concept, no inheritance chains.
"""

from __future__ import annotations
from typing import Optional
from pydantic import BaseModel, field_validator
import re


# ---------------------------------------------------------------------------
# Article
# ---------------------------------------------------------------------------
class ArticleUpdate(BaseModel):
    """Fields allowed in a PUT /api/articles/:id request."""
    article_id:       Optional[str]   = None
    title:            Optional[str]   = None
    category:         Optional[str]   = None
    price:            Optional[float] = None
    security_deposit: Optional[float] = None
    advance_amount:   Optional[float] = None
    balance_amount:   Optional[float] = None
    notes:            Optional[str]   = None
    customer_name:    Optional[str]   = None
    customer_phone:   Optional[str]   = None
    customer_alt_phone: Optional[str] = None
    customer_address: Optional[str]   = None
    aadhaar_number:   Optional[str]   = None
    pickup_date:      Optional[str]   = None
    booking_date:     Optional[str]   = None
    return_date:      Optional[str]   = None
    salesman_name:    Optional[str]   = None
    status:           Optional[str]   = None
    has_jewellery:    Optional[int]   = None
    jewellery_details:Optional[str]   = None
    jewellery_price:  Optional[float] = None

    @field_validator("status", mode="before")
    @classmethod
    def validate_status(cls, v):
        """Validate and normalize booking stage/status: booked, picked_up, returned."""
        if v is not None:
            clean = str(v).strip().lower()
            if clean in ("booked", "picked_up", "returned"):
                return clean
            # Handle user variations
            if "pick" in clean or "taken" in clean:
                return "picked_up"
            if "return" in clean or "back" in clean:
                return "returned"
            if "book" in clean:
                return "booked"
            raise ValueError(f"Invalid stage status: {v}. Must be booked, picked_up, or returned.")
        return v

    @field_validator("price", "security_deposit", "advance_amount", "balance_amount", "jewellery_price", mode="before")
    @classmethod
    def validate_non_negative(cls, v):
        """Ensure monetary values are valid non-negative numbers."""
        if v is not None and v != "":
            try:
                val = float(v)
                if val < 0:
                    raise ValueError("Amount cannot be negative")
                return val
            except (ValueError, TypeError):
                raise ValueError("Amount must be a valid non-negative number")
        if v == "":
            return 0.0
        return None

    @field_validator("customer_phone", "customer_alt_phone", mode="before")
    @classmethod
    def validate_phone(cls, v):
        """Strip spaces and dashes from phone numbers, allow empty or digits."""
        if v is not None:
            cleaned = re.sub(r"[\s\-\(\)]", "", str(v))
            return cleaned
        return v

    @field_validator("aadhaar_number", mode="before")
    @classmethod
    def validate_aadhaar(cls, v):
        """Normalize Aadhaar number (strip spaces/dashes) and validate 12 digits if non-empty."""
        if v is not None:
            cleaned = re.sub(r"[\s\-]", "", str(v)).strip()
            if not cleaned:
                return ""
            if not re.fullmatch(r"\d{12}", cleaned):
                raise ValueError("Aadhaar number must be exactly 12 digits.")
            return cleaned
        return v


# ---------------------------------------------------------------------------
# Salesman / Staff
# ---------------------------------------------------------------------------
class SalesmanCreate(BaseModel):
    name:     str
    password: Optional[str] = ""


class SalesmanLogin(BaseModel):
    name:     str
    password: Optional[str] = ""


# ---------------------------------------------------------------------------
# Authentication & RBAC Models
# ---------------------------------------------------------------------------
class LoginRequest(BaseModel):
    """User login with username and password."""
    username: str
    password: str


class ClearDuesRequest(BaseModel):
    """Clear dues payload for marking balance as zero."""
    notes: Optional[str] = None

