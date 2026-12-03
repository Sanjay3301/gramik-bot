"""Tests for SQLite schema creation and DB constraints (Phase 0)."""

from __future__ import annotations

import sqlite3

import pytest

from gramik.db import get_connection, init_db, upsert_user


def _seed_vendor(conn: sqlite3.Connection, vendor_id: str = "v1") -> None:
    """Insert a minimal vendor user so foreign-key checks pass."""
    upsert_user(
        conn,
        user_id=vendor_id,
        name="Vendor One",
        role="vendor",
        district="barabanki",
        cluster="lucknow",
        lang="hinglish",
        created_at="2026-01-01T00:00:00+00:00",
    )
    conn.commit()


def _insert_listing(
    conn: sqlite3.Connection,
    vendor_id: str = "v1",
    product: str = "dap",
    price: int = 1350,
    stock: int = 200,
    status: str = "active",
) -> None:
    """Insert a listing row directly to exercise DB constraints."""
    ts = "2026-01-01T00:00:00+00:00"
    conn.execute(
        """
        INSERT INTO listings (
            vendor_id, product, price_per_bag, stock_bags,
            district, cluster, status, flagged, created_at, updated_at, expires_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
        """,
        (vendor_id, product, price, stock, "barabanki", "lucknow", status, ts, ts, ts),
    )


def test_init_db_idempotent_preserves_data() -> None:
    """E0.5: Calling init_db twice succeeds cleanly without losing existing rows."""
    conn = get_connection(":memory:")
    init_db(conn)
    _seed_vendor(conn, "v1")

    # Second schema initialization must be a safe no-op.
    init_db(conn)
    row = conn.execute("SELECT user_id FROM users WHERE user_id = 'v1'").fetchone()
    assert row is not None
    assert row["user_id"] == "v1"


def test_duplicate_active_listing_rejected_but_relist_after_remove_allowed() -> None:
    """E0.6: Partial unique index blocks duplicate active (vendor, product) but allows relisting."""
    conn = get_connection(":memory:")
    init_db(conn)
    _seed_vendor(conn, "v1")

    _insert_listing(conn, vendor_id="v1", product="dap", status="active")
    conn.commit()

    with pytest.raises(sqlite3.IntegrityError):
        _insert_listing(conn, vendor_id="v1", product="dap", status="active")

    # Mark original removed, then re-inserting active for (v1, dap) must succeed.
    conn.execute("UPDATE listings SET status = 'removed' WHERE vendor_id = 'v1' AND product = 'dap'")
    _insert_listing(conn, vendor_id="v1", product="dap", price=1360, status="active")
    conn.commit()

    count = conn.execute(
        "SELECT COUNT(*) AS c FROM listings WHERE vendor_id = 'v1' AND product = 'dap' AND status = 'active'"
    ).fetchone()["c"]
    assert count == 1


def test_price_zero_and_negative_stock_rejected() -> None:
    """E0.7: CHECK constraints reject non-positive price and negative stock."""
    conn = get_connection(":memory:")
    init_db(conn)
    _seed_vendor(conn, "v1")

    with pytest.raises(sqlite3.IntegrityError):
        _insert_listing(conn, price=0, stock=10)

    with pytest.raises(sqlite3.IntegrityError):
        _insert_listing(conn, price=-100, stock=10)

    with pytest.raises(sqlite3.IntegrityError):
        _insert_listing(conn, price=1350, stock=-1)
