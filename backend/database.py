"""
database.py — SQLite connection, schema init, migrations, and seed data.

One module-level connection. All route handlers call get_db() to get it.
Thread safety: SQLite in WAL mode handles concurrent reads fine for this scale.
"""

from __future__ import annotations

import hashlib
import heapq
import re
import sqlite3
import threading
from pathlib import Path
from typing import Optional

from backend.config import DB_PATH


# ---------------------------------------------------------------------------
# Connection (thread-local — isolated per thread for safe multi-thread concurrency)
# ---------------------------------------------------------------------------
_local = threading.local()
_SCHEMA_VERSION = 5
_LHN_ID_RE = re.compile(r"^LHN-(\d+)$", re.IGNORECASE)


def get_db() -> sqlite3.Connection:
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30.0)
        conn.row_factory = sqlite3.Row  # rows behave like dicts
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA cache_size=-16000")
        conn.execute("PRAGMA temp_store=MEMORY")
        conn.execute("PRAGMA mmap_size=268435456")
        conn.execute("PRAGMA busy_timeout=30000")
        _local.conn = conn
    return conn


# ---------------------------------------------------------------------------
# Password hashing & verification (bcrypt + legacy SHA-256 fallback)
# ---------------------------------------------------------------------------
import bcrypt


def hash_password(plain: str) -> str:
    """Hash a plaintext password using bcrypt with an automatic unique salt."""
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(plain.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    """
    Verify a plaintext password against a stored hash.
    Supports bcrypt and gracefully verifies legacy sha256 hashes during migration.
    """
    if not plain or not hashed:
        return False
    # Bcrypt hashes start with $2a$, $2b$, or $2y$
    if hashed.startswith("$2"):
        try:
            return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
        except Exception:
            return False
    # Legacy fallback for older SHA-256 hashes
    legacy_hash = hashlib.sha256(plain.encode("utf-8")).hexdigest()
    return legacy_hash.lower() == hashed.lower()


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------
_SCHEMA = """
CREATE TABLE IF NOT EXISTS articles (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id       TEXT    NOT NULL UNIQUE,
    title            TEXT,
    category         TEXT    DEFAULT 'Bridal',
    price            REAL    DEFAULT 0,
    security_deposit REAL    DEFAULT 0,
    advance_amount   REAL    DEFAULT 0,
    balance_amount   REAL    DEFAULT 0,
    notes            TEXT,
    image_path       TEXT    NOT NULL,
    source           TEXT    DEFAULT 'phone',
    customer_name    TEXT,
    customer_phone   TEXT,
    customer_alt_phone TEXT,
    customer_address TEXT,
    aadhaar_number   TEXT,
    aadhaar_image_path TEXT,
    aadhaar_back_image_path TEXT,
    pickup_date      TEXT,
    booking_date     TEXT,
    return_date      TEXT,
    salesman_name    TEXT,
    status           TEXT    DEFAULT 'booked',
    has_jewellery    INTEGER DEFAULT 0,
    jewellery_details TEXT,
    jewellery_price  REAL    DEFAULT 0,
    jewellery_image_path TEXT,
    pickup_reminder_sent INTEGER DEFAULT 0,
    return_reminder_sent INTEGER DEFAULT 0,
    created_at       DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at       DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_articles_article_id  ON articles(article_id);
CREATE INDEX IF NOT EXISTS idx_articles_category    ON articles(category);
CREATE INDEX IF NOT EXISTS idx_articles_created     ON articles(created_at);
CREATE INDEX IF NOT EXISTS idx_articles_pickup_date ON articles(pickup_date);
CREATE INDEX IF NOT EXISTS idx_articles_return_date ON articles(return_date);
CREATE INDEX IF NOT EXISTS idx_articles_customer    ON articles(customer_name);

CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT    NOT NULL UNIQUE,
    password_hash TEXT    NOT NULL,
    role          TEXT    NOT NULL, -- 'owner'
    created_at    DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at    DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_users_username ON users(username);
CREATE INDEX IF NOT EXISTS idx_users_role     ON users(role);

CREATE TABLE IF NOT EXISTS sessions (
    token      TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL,
    username   TEXT NOT NULL,
    role       TEXT NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    expires_at DATETIME NOT NULL,
    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_sessions_token   ON sessions(token);
CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires_at);

CREATE TABLE IF NOT EXISTS login_attempts (
    identifier   TEXT PRIMARY KEY,
    failed_count INTEGER DEFAULT 0,
    locked_until DATETIME,
    last_attempt DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp  DATETIME DEFAULT CURRENT_TIMESTAMP,
    username   TEXT,
    role       TEXT,
    action     TEXT NOT NULL,
    target_id  TEXT,
    details    TEXT,
    ip_address TEXT
);

CREATE INDEX IF NOT EXISTS idx_audit_timestamp ON audit_logs(timestamp);
CREATE INDEX IF NOT EXISTS idx_audit_action    ON audit_logs(action);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS delete_requests (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    local_id          INTEGER NOT NULL,
    article_id        TEXT    NOT NULL,
    remote_request_id INTEGER,
    status            TEXT    DEFAULT 'pending', -- pending, completed, rejected
    requested_by      TEXT    DEFAULT 'Staff',
    reason            TEXT    DEFAULT '',
    created_at        DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at        DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_delete_requests_status ON delete_requests(status, local_id);
"""

# Columns that may be missing in older DB versions
_MIGRATE_COLUMNS = {
    "customer_name":     "TEXT",
    "customer_phone":    "TEXT",
    "customer_alt_phone": "TEXT",
    "customer_address":  "TEXT",
    "aadhaar_number":    "TEXT",
    "aadhaar_image_path": "TEXT",
    "aadhaar_back_image_path": "TEXT",
    "pickup_date":       "TEXT",
    "booking_date":      "TEXT",
    "return_date":       "TEXT",
    "salesman_name":     "TEXT",
    "advance_amount":    "REAL DEFAULT 0",
    "balance_amount":    "REAL DEFAULT 0",
    "status":            "TEXT DEFAULT 'booked'",
    "has_jewellery":     "INTEGER DEFAULT 0",
    "jewellery_details": "TEXT",
    "jewellery_price":   "REAL DEFAULT 0",
    "jewellery_image_path": "TEXT",
    "pickup_reminder_sent": "INTEGER DEFAULT 0",
    "return_reminder_sent": "INTEGER DEFAULT 0",
}


# ---------------------------------------------------------------------------
# Public init — called once at app startup
# ---------------------------------------------------------------------------
def init_db() -> None:
    db = get_db()
    current_version = db.execute("PRAGMA user_version").fetchone()[0]
    if current_version == _SCHEMA_VERSION:
        has_articles = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='articles'"
        ).fetchone()
        if has_articles:
            return

    db.executescript(_SCHEMA)

    # Clean up legacy staff functions from database
    db.execute("DROP TABLE IF EXISTS salesmen")
    db.execute("DELETE FROM users WHERE role = 'staff'")

    # Migrate: add missing columns to existing databases
    existing_cols = {row[1] for row in db.execute("PRAGMA table_info(articles)")}
    for col, col_type in _MIGRATE_COLUMNS.items():
        if col not in existing_cols:
            db.execute(f"ALTER TABLE articles ADD COLUMN {col} {col_type}")
            print(f"[DB MIGRATE] Added column: {col}")

    # Ensure all rows have a valid stage/status
    db.execute("UPDATE articles SET status = 'booked' WHERE status IS NULL OR TRIM(status) = ''")
    db.execute("CREATE INDEX IF NOT EXISTS idx_articles_status ON articles(status)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_articles_customer_alt ON articles(customer_alt_phone)")

    # Migrate: drop obsolete color and size columns if present
    if "color" in existing_cols:
        try:
            db.execute("ALTER TABLE articles DROP COLUMN color")
            print("[DB MIGRATE] Dropped column: color")
        except Exception as e:
            print(f"[DB MIGRATE] Note on dropping color: {e}")

    if "size" in existing_cols:
        try:
            db.execute("ALTER TABLE articles DROP COLUMN size")
            print("[DB MIGRATE] Dropped column: size")
        except Exception as e:
            print(f"[DB MIGRATE] Note on dropping size: {e}")

    db.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
    db.commit()


def prune_expired_sessions() -> None:
    """Prune expired sessions in background without blocking startup."""
    try:
        db = get_db()
        db.execute("DELETE FROM sessions WHERE expires_at < CURRENT_TIMESTAMP")
        db.commit()
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Article helpers & O(1) Min-Heap ID Allocator
# ---------------------------------------------------------------------------
def article_row_to_dict(row: sqlite3.Row) -> dict:
    return dict(row)


def _parse_seq_number(article_id: Optional[str]) -> Optional[int]:
    if not article_id:
        return None
    val = str(article_id).strip()
    if val.isdigit():
        num = int(val)
        return num if 1 <= num <= 1000 else None
    m = _LHN_ID_RE.match(val)
    if m:
        num = int(m.group(1))
        return num if 1 <= num <= 1000 else None
    return None


class _ArticleIdAllocator:
    """
    Thread-safe O(1)/O(log K) sequential article ID allocator using a Min-Heap + Used Set.
    Avoids scanning the entire articles table on every /next-id or create request.
    """
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._initialized = False
        self._used: set[int] = set()
        self._free_heap: list[int] = []

    def _ensure_initialized(self, db: sqlite3.Connection) -> None:
        if self._initialized:
            return
        rows = db.execute("SELECT article_id FROM articles").fetchall()
        used: set[int] = set()
        for row in rows:
            num = _parse_seq_number(row["article_id"])
            if num is not None:
                used.add(num)
        self._used = used
        self._free_heap = [seq for seq in range(1, 1001) if seq not in used]
        heapq.heapify(self._free_heap)
        self._initialized = True

    def peek_next(self, db: sqlite3.Connection) -> str:
        with self._lock:
            self._ensure_initialized(db)
            while self._free_heap and self._free_heap[0] in self._used:
                heapq.heappop(self._free_heap)
            if self._free_heap:
                return f"{self._free_heap[0]:04d}"
            return "1001"

    def mark_used(self, article_id: Optional[str]) -> None:
        num = _parse_seq_number(article_id)
        if num is None:
            return
        with self._lock:
            if self._initialized:
                self._used.add(num)

    def release(self, article_id: Optional[str]) -> None:
        num = _parse_seq_number(article_id)
        if num is None:
            return
        with self._lock:
            if self._initialized and num in self._used:
                self._used.discard(num)
                heapq.heappush(self._free_heap, num)

    def reset(self) -> None:
        with self._lock:
            self._initialized = False
            self._used.clear()
            self._free_heap.clear()


_id_allocator = _ArticleIdAllocator()


def mark_article_id_used(article_id: Optional[str]) -> None:
    _id_allocator.mark_used(article_id)


def release_article_id(article_id: Optional[str]) -> None:
    _id_allocator.release(article_id)


def reset_article_id_cache() -> None:
    _id_allocator.reset()


def generate_article_id(db: sqlite3.Connection) -> str:
    """
    Generate sequential article ID between 0001 and 1000 in O(1) amortized time.
    """
    return _id_allocator.peek_next(db)
