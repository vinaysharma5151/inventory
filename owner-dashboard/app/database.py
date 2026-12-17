"""
database.py — SQLite storage, schema, and bcrypt password helpers for Owner Dashboard.

Multi-shop isolated:
- Each shop registers with its `shop_name` (used as login username) and `bcrypt` password hash.
- `shop_stats` and `synced_bookings` are strictly isolated by integer `shop_id`.
- Uses parameterized queries exclusively and thread-local connections in WAL mode.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from datetime import datetime, timezone

import bcrypt

from app.config import DB_PATH

logger = logging.getLogger("owner_dashboard")
_local = threading.local()


def get_db() -> sqlite3.Connection:
    """Return a thread-local SQLite connection configured with WAL mode."""
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=30000")
        _local.conn = conn
    return conn


def hash_password(plain: str) -> str:
    """Hash a plaintext password using bcrypt."""
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(plain.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    """Verify a plaintext password against a stored bcrypt hash."""
    if not plain or not hashed:
        return False
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except Exception:
        return False


_SCHEMA = """
CREATE TABLE IF NOT EXISTS shops (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_name       TEXT    NOT NULL,
    shop_name_lower TEXT    NOT NULL UNIQUE,
    password_hash   TEXT    NOT NULL,
    sync_token      TEXT    NOT NULL UNIQUE,
    created_at      TEXT    NOT NULL,
    updated_at      TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_shops_name_lower ON shops(shop_name_lower);
CREATE INDEX IF NOT EXISTS idx_shops_sync_token ON shops(sync_token);

CREATE TABLE IF NOT EXISTS sessions (
    token      TEXT    PRIMARY KEY,
    shop_id    INTEGER NOT NULL,
    shop_name  TEXT    NOT NULL,
    created_at TEXT    NOT NULL,
    expires_at TEXT    NOT NULL,
    FOREIGN KEY(shop_id) REFERENCES shops(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires_at);

CREATE TABLE IF NOT EXISTS login_attempts (
    identifier   TEXT PRIMARY KEY,
    failed_count INTEGER DEFAULT 0,
    locked_until TEXT,
    last_attempt DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS shop_stats (
    shop_id    INTEGER PRIMARY KEY,
    shop_name  TEXT    NOT NULL,
    stats_json TEXT    NOT NULL,
    synced_at  TEXT    NOT NULL,
    FOREIGN KEY(shop_id) REFERENCES shops(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS synced_bookings (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id           INTEGER NOT NULL,
    article_id        TEXT    NOT NULL,
    title             TEXT    DEFAULT '',
    category          TEXT    DEFAULT '',
    status            TEXT    DEFAULT 'booked',
    customer_name     TEXT    DEFAULT '',
    customer_phone    TEXT    DEFAULT '',
    booking_date      TEXT    DEFAULT '',
    pickup_date       TEXT    DEFAULT '',
    return_date       TEXT    DEFAULT '',
    price             REAL    DEFAULT 0,
    jewellery_price   REAL    DEFAULT 0,
    has_jewellery     INTEGER DEFAULT 0,
    security_deposit  REAL    DEFAULT 0,
    advance_amount    REAL    DEFAULT 0,
    balance_amount    REAL    DEFAULT 0,
    salesman_name     TEXT    DEFAULT '',
    notes             TEXT    DEFAULT '',
    synced_at         TEXT    NOT NULL,
    UNIQUE(shop_id, article_id),
    FOREIGN KEY(shop_id) REFERENCES shops(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_synced_bookings_shop_status
    ON synced_bookings(shop_id, status);

CREATE TABLE IF NOT EXISTS delete_requests (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id       INTEGER NOT NULL,
    local_id      INTEGER NOT NULL,
    article_id    TEXT    NOT NULL,
    title         TEXT    DEFAULT '',
    customer_name TEXT    DEFAULT '',
    price         REAL    DEFAULT 0,
    requested_by  TEXT    DEFAULT 'Staff',
    reason        TEXT    DEFAULT '',
    status        TEXT    DEFAULT 'pending', -- pending, approved, rejected, completed
    created_at    TEXT    NOT NULL,
    resolved_at   TEXT    DEFAULT '',
    FOREIGN KEY(shop_id) REFERENCES shops(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_delete_requests_shop_status
    ON delete_requests(shop_id, status);
"""


def init_db() -> None:
    """Initialize tables, migrate legacy single-shop cache tables if needed, and prune expired sessions."""
    db = get_db()

    # If upgrading from legacy single-shop schema (where `shops` didn't exist),
    # drop the replaceable cache tables so they are recreated with INTEGER shop_id FKs.
    has_shops = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='shops'"
    ).fetchone()
    if not has_shops:
        db.executescript(
            """
            DROP TABLE IF EXISTS sessions;
            DROP TABLE IF EXISTS shop_stats;
            DROP TABLE IF EXISTS synced_bookings;
            DROP TABLE IF EXISTS owners;
            """
        )

    db.executescript(_SCHEMA)

    now_iso = datetime.now(timezone.utc).isoformat()
    db.execute("DELETE FROM sessions WHERE expires_at < ?", (now_iso,))
    db.commit()
