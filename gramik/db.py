"""SQLite schema initialization and low-level database helpers."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "gramik.db"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('vendor', 'buyer', 'both')),
    district TEXT NOT NULL,
    cluster TEXT NOT NULL,
    lang TEXT NOT NULL DEFAULT 'hinglish',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS listings (
    listing_id INTEGER PRIMARY KEY AUTOINCREMENT,
    vendor_id TEXT NOT NULL,
    product TEXT NOT NULL,
    price_per_bag INTEGER NOT NULL CHECK (price_per_bag > 0),
    stock_bags INTEGER NOT NULL CHECK (stock_bags >= 0),
    district TEXT NOT NULL,
    cluster TEXT NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN ('pending_confirmation', 'active', 'expired', 'removed', 'sold_out')
    ),
    flagged INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    FOREIGN KEY (vendor_id) REFERENCES users(user_id)
);

-- Enforce at most one live (active or pending) listing per vendor and product at the DB level.
CREATE UNIQUE INDEX IF NOT EXISTS idx_listings_one_live
    ON listings(vendor_id, product)
    WHERE status IN ('active', 'pending_confirmation');

CREATE TABLE IF NOT EXISTS reservations (
    res_id INTEGER PRIMARY KEY AUTOINCREMENT,
    listing_id INTEGER NOT NULL,
    buyer_id TEXT NOT NULL,
    bags INTEGER NOT NULL CHECK (bags > 0),
    expires_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('active', 'consumed', 'released', 'expired')),
    FOREIGN KEY (listing_id) REFERENCES listings(listing_id),
    FOREIGN KEY (buyer_id) REFERENCES users(user_id)
);

CREATE TABLE IF NOT EXISTS deals (
    deal_id INTEGER PRIMARY KEY AUTOINCREMENT,
    buyer_id TEXT NOT NULL,
    product TEXT NOT NULL,
    total_bags INTEGER NOT NULL CHECK (total_bags > 0),
    total_amount INTEGER NOT NULL CHECK (total_amount > 0),
    created_at TEXT NOT NULL,
    idempotency_key TEXT,
    FOREIGN KEY (buyer_id) REFERENCES users(user_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_deals_idempotency
    ON deals(idempotency_key)
    WHERE idempotency_key IS NOT NULL;

CREATE TABLE IF NOT EXISTS deal_items (
    deal_id INTEGER NOT NULL,
    listing_id INTEGER NOT NULL,
    vendor_id TEXT NOT NULL,
    bags INTEGER NOT NULL CHECK (bags > 0),
    price_per_bag INTEGER NOT NULL CHECK (price_per_bag > 0),
    FOREIGN KEY (deal_id) REFERENCES deals(deal_id),
    FOREIGN KEY (listing_id) REFERENCES listings(listing_id),
    FOREIGN KEY (vendor_id) REFERENCES users(user_id)
);

CREATE TABLE IF NOT EXISTS sessions (
    user_id TEXT PRIMARY KEY,
    state TEXT NOT NULL,
    pending_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    user_id TEXT,
    type TEXT NOT NULL,
    details_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS processed_messages (
    msg_id TEXT PRIMARY KEY
);
"""


def utc_now_iso(now: datetime | None = None) -> str:
    """Return a UTC ISO-8601 timestamp string for consistent DB storage and tests."""
    dt = now if now is not None else datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def get_connection(db_path: Path | str | None = None) -> sqlite3.Connection:
    """Open a SQLite connection with foreign keys and busy timeout enabled."""
    target = str(db_path) if db_path is not None else str(DEFAULT_DB_PATH)
    if target != ":memory:":
        Path(target).parent.mkdir(parents=True, exist_ok=True)
    # check_same_thread=False allows Streamlit and thread-race tests to share/open connections safely.
    conn = sqlite3.connect(target, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    """Create tables and indexes idempotently without disturbing existing rows."""
    cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(deals)").fetchall()}
    if cols and "idempotency_key" not in cols:
        conn.execute("ALTER TABLE deals ADD COLUMN idempotency_key TEXT")
    conn.executescript(SCHEMA_SQL)
    conn.commit()


def log_event(
    conn: sqlite3.Connection,
    ts: str,
    user_id: str | None,
    event_type: str,
    details: dict[str, Any] | None = None,
) -> None:
    """Append an audit row to the events table (caller controls transaction commit if needed)."""
    payload = json.dumps(details or {}, ensure_ascii=False)
    conn.execute(
        "INSERT INTO events (ts, user_id, type, details_json) VALUES (?, ?, ?, ?)",
        (ts, user_id, event_type, payload),
    )


def upsert_user(
    conn: sqlite3.Connection,
    user_id: str,
    name: str,
    role: str,
    district: str,
    cluster: str,
    lang: str = "hinglish",
    created_at: str | None = None,
) -> None:
    """Insert or update a user profile row."""
    ts = created_at or utc_now_iso()
    conn.execute(
        """
        INSERT INTO users (user_id, name, role, district, cluster, lang, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            name = excluded.name,
            role = excluded.role,
            district = excluded.district,
            cluster = excluded.cluster,
            lang = excluded.lang
        """,
        (user_id, name, role, district, cluster, lang, ts),
    )


def get_user(conn: sqlite3.Connection, user_id: str) -> sqlite3.Row | None:
    """Fetch a single user row by user_id, or None if not found."""
    return conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
