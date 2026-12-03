"""Seed demo users and initial rate-board listings into SQLite."""

from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from gramik.board import confirm_listing, create_pending_listing
from gramik.config import AppConfig, load_config
from gramik.db import DEFAULT_DB_PATH, get_connection, init_db, upsert_user, utc_now_iso

SEED_FILE = ROOT_DIR / "data" / "seed_users.json"


def reset_demo_db(
    db_path: Path | str | None = None,
    now: datetime | None = None,
    cfg: AppConfig | None = None,
    conn: sqlite3.Connection | None = None,
) -> sqlite3.Connection:
    """Clear all runtime tables (including sessions and idempotency) and re-seed demo data."""
    app_cfg = cfg or load_config()
    dt = now if now is not None else datetime(2026, 6, 1, 8, 0, 0, tzinfo=timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    now_iso = utc_now_iso(dt)

    db_conn = conn or get_connection(db_path or DEFAULT_DB_PATH)
    init_db(db_conn)

    # Clear child tables before parent tables to satisfy foreign keys cleanly.
    for table in (
        "deal_items",
        "deals",
        "reservations",
        "listings",
        "sessions",
        "events",
        "processed_messages",
        "users",
    ):
        db_conn.execute(f"DELETE FROM {table}")
    db_conn.commit()

    seed = json.loads(SEED_FILE.read_text(encoding="utf-8"))
    for u in seed["users"]:
        upsert_user(
            db_conn,
            user_id=u["user_id"],
            name=u["name"],
            role=u["role"],
            district=u["district"],
            cluster=u["cluster"],
            lang=u["lang"],
            created_at=now_iso,
        )
    db_conn.commit()

    for item in seed["listings"]:
        res = create_pending_listing(
            db_conn,
            vendor_id=item["vendor_id"],
            product=item["product"],
            price_per_bag=int(item["price"]),
            stock_bags=int(item["stock"]),
            district=item["district"],
            cfg=app_cfg,
            now=dt,
        )
        confirm_listing(db_conn, res.listing_id, now=dt)
    return db_conn


def ensure_demo_db(
    db_path: Path | str | None = None,
    cfg: AppConfig | None = None,
) -> sqlite3.Connection:
    """Open the DB and auto-seed on first run if no users exist yet."""
    target = db_path or DEFAULT_DB_PATH
    conn = get_connection(target)
    init_db(conn)
    count = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
    if count == 0:
        return reset_demo_db(db_path=target, cfg=cfg, conn=conn)
    return conn


if __name__ == "__main__":
    connection = reset_demo_db()
    rows = connection.execute("SELECT COUNT(*) AS c FROM listings WHERE status = 'active'").fetchone()["c"]
    print(f"Seeded demo database with {rows} active listings.")
