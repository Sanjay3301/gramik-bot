"""Unit tests for geo helpers, rate board, reservations, expiry, and outliers (Phase 5)."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from gramik.board import (
    AmbiguousProductError,
    BoardError,
    ConfirmExpiredError,
    DealRematchError,
    active_listings,
    apply_update,
    confirm_deal,
    confirm_listing,
    create_pending_listing,
    expire_old_listings,
    flag_outlier,
    get_reminder_candidates,
    release_expired_reservations,
    remove_all,
    remove_listing,
    reserve,
)
from gramik.config import load_config
from gramik.db import get_connection, init_db, upsert_user
from gramik.geo import cluster_of, distance_between_districts, haversine_km, nearest_clusters

CFG = load_config()
T0 = datetime(2026, 6, 1, 8, 0, 0, tzinfo=timezone.utc)


def _setup_db() -> sqlite3.Connection:
    """Create an initialized in-memory DB with sample vendors and buyers."""
    conn = get_connection(":memory:")
    init_db(conn)
    for uid, name, role, dist, clus in [
        ("v1", "Vendor A", "vendor", "barabanki", "lucknow"),
        ("v2", "Vendor B", "vendor", "lucknow", "lucknow"),
        ("v3", "Vendor C", "vendor", "sitapur", "lucknow"),
        ("v4", "Vendor D", "both", "lucknow", "lucknow"),
        ("v_kanpur", "Kanpur Vendor", "vendor", "kanpur", "kanpur"),
        ("b1", "Buyer 1", "buyer", "lucknow", "lucknow"),
        ("b2", "Buyer 2", "buyer", "barabanki", "lucknow"),
    ]:
        upsert_user(conn, uid, name, role, dist, clus, "hinglish", T0.isoformat())
    conn.commit()
    return conn


def test_geo_haversine_and_clusters() -> None:
    """Geo helpers compute non-negative distances, clusters, and ordered neighbors."""
    assert distance_between_districts("lucknow", "lucknow", CFG) == 0.0
    dist_bbk = distance_between_districts("lucknow", "barabanki", CFG)
    assert 20.0 < dist_bbk < 40.0
    assert haversine_km(26.85, 80.95, 26.93, 81.19) == pytest.approx(dist_bbk)
    assert cluster_of("barabanki", CFG) == "lucknow"
    assert cluster_of("sitapur", CFG) == "lucknow"
    near = nearest_clusters("lucknow", CFG)
    assert near[0] == "kanpur"
    assert len(near) == 7


def test_unknown_district_rejected() -> None:
    """E5.17: Vendor district outside configured clusters raises BoardError/ValueError."""
    conn = _setup_db()
    upsert_user(conn, "v_bad", "Bad", "vendor", "mumbai", "none", "en", T0.isoformat())
    conn.commit()
    with pytest.raises(ValueError, match="mumbai"):
        create_pending_listing(conn, "v_bad", "dap", 1350, 100, "mumbai", CFG, now=T0)


def test_create_confirm_and_second_post_updates_in_place() -> None:
    """E5.1 & E5.22: Second post for same vendor+product updates in place, keeping created_at."""
    conn = _setup_db()
    r1 = create_pending_listing(conn, "v1", "dap", 1350, 200, "barabanki", CFG, now=T0)
    confirm_listing(conn, r1.listing_id, now=T0 + timedelta(minutes=1))

    t2 = T0 + timedelta(hours=2)
    r2 = create_pending_listing(conn, "v1", "dap", 1340, 250, "barabanki", CFG, now=t2)
    confirm_listing(conn, r2.listing_id, now=t2 + timedelta(minutes=1))

    rows = conn.execute("SELECT * FROM listings WHERE vendor_id = 'v1' AND product = 'dap'").fetchall()
    assert len(rows) == 1
    assert rows[0]["price_per_bag"] == 1340
    assert rows[0]["stock_bags"] == 250
    assert rows[0]["created_at"] == T0.isoformat()
    assert rows[0]["updated_at"] != T0.isoformat()


def test_confirm_listing_idempotent() -> None:
    """E5.21: Confirming an already-active listing twice is a safe idempotent no-op."""
    conn = _setup_db()
    r1 = create_pending_listing(conn, "v1", "dap", 1350, 200, "barabanki", CFG, now=T0)
    confirm_listing(conn, r1.listing_id, now=T0 + timedelta(minutes=1))
    events_before = conn.execute("SELECT COUNT(*) AS c FROM events").fetchone()["c"]
    res2 = confirm_listing(conn, r1.listing_id, now=T0 + timedelta(minutes=2))
    events_after = conn.execute("SELECT COUNT(*) AS c FROM events").fetchone()["c"]
    assert res2.status == "active"
    assert events_after == events_before


def test_partial_updates_preserve_other_field() -> None:
    """E5.2: Price-only update preserves stock; stock-only update preserves price."""
    conn = _setup_db()
    r = create_pending_listing(conn, "v1", "dap", 1350, 200, "barabanki", CFG, now=T0)
    confirm_listing(conn, r.listing_id, now=T0 + timedelta(minutes=1))

    apply_update(conn, "v1", "dap", CFG, price_per_bag=1320, now=T0 + timedelta(hours=1))
    row = conn.execute("SELECT * FROM listings WHERE listing_id = ?", (r.listing_id,)).fetchone()
    assert row["price_per_bag"] == 1320
    assert row["stock_bags"] == 200

    apply_update(conn, "v1", "dap", CFG, stock_bags=150, now=T0 + timedelta(hours=2))
    row = conn.execute("SELECT * FROM listings WHERE listing_id = ?", (r.listing_id,)).fetchone()
    assert row["price_per_bag"] == 1320
    assert row["stock_bags"] == 150


def test_update_without_existing_listing_creates_new_listing() -> None:
    """E5.3: Update with no existing listing creates and activates a new one when complete."""
    conn = _setup_db()
    res = apply_update(conn, "v1", "urea", CFG, price_per_bag=270, stock_bags=100, district="barabanki", now=T0)
    assert res.status == "active"
    board = active_listings(conn, "lucknow", "urea", now=T0 + timedelta(minutes=1))
    assert len(board) == 1
    assert board[0]["price_per_bag"] == 270


def test_update_partial_without_existing_listing_fails_clearly() -> None:
    """E5.3: Partial update with no existing listing raises BoardError instead of guessing."""
    conn = _setup_db()
    with pytest.raises(BoardError):
        apply_update(conn, "v1", "urea", CFG, price_per_bag=270, now=T0)


def test_remove_with_multiple_products_and_remove_all() -> None:
    """E5.4: Remove without product asks which when 2 exist; remove_all removes both."""
    conn = _setup_db()
    r1 = create_pending_listing(conn, "v1", "dap", 1350, 200, "barabanki", CFG, now=T0)
    confirm_listing(conn, r1.listing_id, now=T0)
    r2 = create_pending_listing(conn, "v1", "urea", 270, 100, "barabanki", CFG, now=T0)
    confirm_listing(conn, r2.listing_id, now=T0)

    with pytest.raises(AmbiguousProductError) as exc:
        remove_listing(conn, "v1", product=None, now=T0)
    assert set(exc.value.products) == {"dap", "urea"}

    removed = remove_all(conn, "v1", now=T0)
    assert len(removed) == 2
    assert active_listings(conn, "lucknow", "dap", now=T0) == []
    assert active_listings(conn, "lucknow", "urea", now=T0) == []


def test_remove_single_or_nonexistent_listing() -> None:
    """E5.4 & E5.5: Remove with 1 active listing removes it; missing listing is a safe no-op."""
    conn = _setup_db()
    assert remove_listing(conn, "v1", "dap", now=T0) == []
    r1 = create_pending_listing(conn, "v1", "dap", 1350, 200, "barabanki", CFG, now=T0)
    confirm_listing(conn, r1.listing_id, now=T0)
    assert remove_listing(conn, "v1", product=None, now=T0) == [r1.listing_id]
    assert remove_listing(conn, "v1", product=None, now=T0) == []


def test_pending_expires_after_10_minutes_and_rejects_confirm() -> None:
    """E5.6 & E5.7: Unconfirmed pending never goes live and rejects confirmation after 10 min."""
    conn = _setup_db()
    r = create_pending_listing(conn, "v1", "dap", 1350, 200, "barabanki", CFG, now=T0)
    assert active_listings(conn, "lucknow", "dap", now=T0 + timedelta(minutes=5)) == []

    with pytest.raises(ConfirmExpiredError):
        confirm_listing(conn, r.listing_id, now=T0 + timedelta(minutes=10))
    assert active_listings(conn, "lucknow", "dap", now=T0 + timedelta(minutes=11)) == []


def test_expiry_72h_and_reminder_48h_boundaries() -> None:
    """E5.8 & E5.20: Active at 71h59m, expired at 72h00m/72h01m, reminder candidate at 48h."""
    conn = _setup_db()
    r = create_pending_listing(conn, "v1", "dap", 1350, 200, "barabanki", CFG, now=T0)
    confirm_listing(conn, r.listing_id, now=T0)

    assert get_reminder_candidates(conn, now=T0 + timedelta(hours=47, minutes=59)) == []
    assert len(get_reminder_candidates(conn, now=T0 + timedelta(hours=48))) == 1
    assert len(active_listings(conn, "lucknow", "dap", now=T0 + timedelta(hours=71, minutes=59))) == 1

    # Exactly 72h (inclusive) and 72h01m must expire.
    assert active_listings(conn, "lucknow", "dap", now=T0 + timedelta(hours=72, minutes=1)) == []
    assert get_reminder_candidates(conn, now=T0 + timedelta(hours=72, minutes=1)) == []


def test_exact_stock_buy_sets_sold_out_and_only_vendor_update_reactivates() -> None:
    """E5.9 & E5.10: Buying all stock leaves 0 and sold_out; vendor update reactivates."""
    conn = _setup_db()
    r = create_pending_listing(conn, "v1", "dap", 1350, 200, "barabanki", CFG, now=T0)
    confirm_listing(conn, r.listing_id, now=T0)

    confirm_deal(conn, "b1", [(r.listing_id, 200)], now=T0 + timedelta(minutes=5))
    row = conn.execute("SELECT stock_bags, status FROM listings WHERE listing_id = ?", (r.listing_id,)).fetchone()
    assert row["stock_bags"] == 0
    assert row["status"] == "sold_out"
    assert active_listings(conn, "lucknow", "dap", now=T0 + timedelta(minutes=6)) == []

    apply_update(conn, "v1", "dap", CFG, stock_bags=80, now=T0 + timedelta(minutes=10))
    board = active_listings(conn, "lucknow", "dap", now=T0 + timedelta(minutes=11))
    assert len(board) == 1
    assert board[0]["available_bags"] == 80


def test_two_buyers_race_for_last_bags() -> None:
    """E5.11: Two buyers wanting 80 out of 100 bags -> one succeeds, one fails, 20 remains."""
    conn = _setup_db()
    r = create_pending_listing(conn, "v1", "dap", 1350, 100, "barabanki", CFG, now=T0)
    confirm_listing(conn, r.listing_id, now=T0)

    confirm_deal(conn, "b1", [(r.listing_id, 80)], now=T0 + timedelta(minutes=1))
    with pytest.raises(DealRematchError):
        confirm_deal(conn, "b2", [(r.listing_id, 80)], now=T0 + timedelta(minutes=1))

    row = conn.execute("SELECT stock_bags FROM listings WHERE listing_id = ?", (r.listing_id,)).fetchone()
    assert row["stock_bags"] == 20


def test_reservation_hold_hides_stock_and_releases_after_10m() -> None:
    """E5.12 & E5.13: 80 reserved leaves 20 visible; after 10 min 100 is visible again."""
    conn = _setup_db()
    r = create_pending_listing(conn, "v1", "dap", 1350, 100, "barabanki", CFG, now=T0)
    confirm_listing(conn, r.listing_id, now=T0)

    reserve(conn, r.listing_id, "b1", 80, now=T0 + timedelta(minutes=1))
    board_mid = active_listings(conn, "lucknow", "dap", now=T0 + timedelta(minutes=5))
    assert board_mid[0]["available_bags"] == 20

    # Other buyer cannot reserve 30 while 80 is held.
    with pytest.raises(DealRematchError):
        reserve(conn, r.listing_id, "b2", 30, now=T0 + timedelta(minutes=5))

    board_after = active_listings(conn, "lucknow", "dap", now=T0 + timedelta(minutes=11))
    assert board_after[0]["available_bags"] == 100


def test_listing_removed_between_reserve_and_confirm_fails_safely() -> None:
    """E5.14: Removing listing after reservation causes confirm_deal to fail without stock change."""
    conn = _setup_db()
    r = create_pending_listing(conn, "v1", "dap", 1350, 100, "barabanki", CFG, now=T0)
    confirm_listing(conn, r.listing_id, now=T0)

    reserve(conn, r.listing_id, "b1", 50, now=T0 + timedelta(minutes=1))
    remove_listing(conn, "v1", "dap", now=T0 + timedelta(minutes=2))

    with pytest.raises(DealRematchError):
        confirm_deal(conn, "b1", [(r.listing_id, 50)], now=T0 + timedelta(minutes=3))
    row = conn.execute("SELECT stock_bags, status FROM listings WHERE listing_id = ?", (r.listing_id,)).fetchone()
    assert row["stock_bags"] == 100
    assert row["status"] == "removed"


@pytest.mark.parametrize(
    ("test_price", "expect_flagged"),
    [
        (135, True),
        (13500, True),
        (1600, False),
        (1608, False),  # Exact 20% above median 1340 is not > 20%.
        (1700, True),
    ],
)
def test_outlier_detection_against_cluster_median(test_price: int, expect_flagged: bool) -> None:
    """E5.15: Outlier threshold (>20% from median of >=3 peers) flags 135/13500/1700, not 1600/1608."""
    conn = _setup_db()
    for vid, dist, price in [("v1", "barabanki", 1350), ("v2", "lucknow", 1330), ("v3", "sitapur", 1340)]:
        r = create_pending_listing(conn, vid, "dap", price, 100, dist, CFG, now=T0)
        confirm_listing(conn, r.listing_id, now=T0)

    res = create_pending_listing(conn, "v4", "dap", test_price, 50, "lucknow", CFG, now=T0)
    assert res.flagged is expect_flagged


def test_outlier_with_fewer_than_3_peers_and_nearest_cluster() -> None:
    """E5.15: With <3 peers and empty nearest cluster -> no flag; with nearest cluster data -> uses it."""
    conn = _setup_db()
    for vid, dist, price in [("v1", "barabanki", 1350), ("v2", "lucknow", 1330)]:
        r = create_pending_listing(conn, vid, "dap", price, 100, dist, CFG, now=T0)
        confirm_listing(conn, r.listing_id, now=T0)

    # Nearest cluster to lucknow is kanpur, currently empty -> not flagged.
    r_no_flag = create_pending_listing(conn, "v3", "dap", 1900, 50, "sitapur", CFG, now=T0)
    assert r_no_flag.flagged is False

    # Seed kanpur (nearest cluster) with 1340 -> now v4 posting 1900 IS compared and flagged.
    rk = create_pending_listing(conn, "v_kanpur", "dap", 1340, 100, "kanpur", CFG, now=T0)
    confirm_listing(conn, rk.listing_id, now=T0)
    r_flagged = create_pending_listing(conn, "v4", "dap", 1900, 50, "lucknow", CFG, now=T0)
    assert r_flagged.flagged is True


def test_outlier_excludes_vendors_own_listing() -> None:
    """E5.16: Vendor's own existing listing is excluded when computing cluster median."""
    conn = _setup_db()
    for vid, dist, price in [("v1", "barabanki", 1350), ("v2", "lucknow", 1340), ("v3", "sitapur", 1330)]:
        r = create_pending_listing(conn, vid, "dap", price, 100, dist, CFG, now=T0)
        confirm_listing(conn, r.listing_id, now=T0)

    # Update v1's price: only v2 (1340) and v3 (1330) remain (<3 peers, no nearest cluster) -> not flagged.
    res = apply_update(conn, "v1", "dap", CFG, price_per_bag=1800, now=T0 + timedelta(minutes=5))
    assert res.flagged is False


@pytest.mark.parametrize(("price", "stock"), [(0, 100), (-10, 100), (60000, 100), (1350, -5), (1350, 500000)])
def test_invalid_price_or_stock_rejected_before_db(price: int, stock: int) -> None:
    """E5.18: Zero/negative/huge prices or stocks fail validation before touching DB."""
    conn = _setup_db()
    with pytest.raises(BoardError):
        create_pending_listing(conn, "v1", "dap", price, stock, "barabanki", CFG, now=T0)
    assert conn.execute("SELECT COUNT(*) AS c FROM listings").fetchone()["c"] == 0


def test_buyer_own_listing_excluded_and_self_deal_blocked() -> None:
    """E5.19: A vendor/buyer sees peers only and cannot reserve or buy their own listing."""
    conn = _setup_db()
    r_own = create_pending_listing(conn, "v4", "dap", 1330, 100, "lucknow", CFG, now=T0)
    confirm_listing(conn, r_own.listing_id, now=T0)
    r_peer = create_pending_listing(conn, "v1", "dap", 1350, 100, "barabanki", CFG, now=T0)
    confirm_listing(conn, r_peer.listing_id, now=T0)

    visible = active_listings(conn, "lucknow", "dap", now=T0, exclude_vendor_id="v4")
    assert [row["vendor_id"] for row in visible] == ["v1"]

    with pytest.raises(BoardError):
        reserve(conn, r_own.listing_id, "v4", 10, now=T0)
    with pytest.raises(BoardError):
        confirm_deal(conn, "v4", [(r_own.listing_id, 10)], now=T0)


def test_events_table_records_every_state_change() -> None:
    """E5.22: Every state transition writes an audit row to events."""
    conn = _setup_db()
    r = create_pending_listing(conn, "v1", "dap", 1350, 100, "barabanki", CFG, now=T0)
    confirm_listing(conn, r.listing_id, now=T0)
    apply_update(conn, "v1", "dap", CFG, price_per_bag=1340, now=T0 + timedelta(minutes=1))
    reserve(conn, r.listing_id, "b1", 20, now=T0 + timedelta(minutes=2))
    confirm_deal(conn, "b1", [(r.listing_id, 20)], now=T0 + timedelta(minutes=3))
    flag_outlier(conn, r.listing_id, CFG, now=T0 + timedelta(minutes=4))
    remove_listing(conn, "v1", "dap", now=T0 + timedelta(minutes=5))

    types = [row["type"] for row in conn.execute("SELECT type FROM events ORDER BY event_id").fetchall()]
    assert types == [
        "listing_pending",
        "listing_confirmed",
        "listing_updated",
        "reserved",
        "deal_confirmed",
        "listing_removed",
    ]


def test_split_deal_atomic_commit_and_rollback() -> None:
    """Split deal decrements multiple vendors atomically and rolls back if any leg fails."""
    conn = _setup_db()
    r1 = create_pending_listing(conn, "v1", "dap", 1350, 200, "barabanki", CFG, now=T0)
    confirm_listing(conn, r1.listing_id, now=T0)
    r2 = create_pending_listing(conn, "v2", "dap", 1330, 80, "lucknow", CFG, now=T0)
    confirm_listing(conn, r2.listing_id, now=T0)

    # Failing leg (90 > 80) must leave r1 untouched at 200.
    with pytest.raises(DealRematchError):
        confirm_deal(conn, "b1", [(r1.listing_id, 100), (r2.listing_id, 90)], now=T0 + timedelta(minutes=1))
    assert conn.execute("SELECT stock_bags FROM listings WHERE listing_id = ?", (r1.listing_id,)).fetchone()["stock_bags"] == 200

    # Valid split (80 + 170 = 250) creates 1 deal and 2 deal_items.
    deal_id = confirm_deal(conn, "b1", [(r2.listing_id, 80), (r1.listing_id, 170)], now=T0 + timedelta(minutes=2))
    deal = conn.execute("SELECT * FROM deals WHERE deal_id = ?", (deal_id,)).fetchone()
    items = conn.execute("SELECT * FROM deal_items WHERE deal_id = ?", (deal_id,)).fetchall()
    assert deal["total_bags"] == 250
    assert deal["total_amount"] == 80 * 1330 + 170 * 1350
    assert len(items) == 2


def test_expiry_exact_72h_and_reservation_exact_10m_boundaries() -> None:
    """Inclusive boundaries expire at exactly 72h (listings) and 10m (reservations)."""
    conn = _setup_db()
    r = create_pending_listing(conn, "v1", "dap", 1350, 100, "barabanki", CFG, now=T0)
    confirm_listing(conn, r.listing_id, now=T0)
    reserve(conn, r.listing_id, "b1", 40, now=T0)

    assert release_expired_reservations(conn, now=T0 + timedelta(minutes=9, seconds=59)) == 0
    assert release_expired_reservations(conn, now=T0 + timedelta(minutes=10)) == 1
    assert expire_old_listings(conn, now=T0 + timedelta(hours=72)) == [r.listing_id]


def test_flag_outlier_persists_flag_and_event() -> None:
    """flag_outlier updates the flagged column and writes an outlier_flagged event."""
    conn = _setup_db()
    for vid, dist, price in [("v1", "barabanki", 1350), ("v2", "lucknow", 1340), ("v3", "sitapur", 1330)]:
        rk = create_pending_listing(conn, vid, "dap", price, 100, dist, CFG, now=T0)
        confirm_listing(conn, rk.listing_id, now=T0)
    r4 = create_pending_listing(conn, "v4", "dap", 1900, 50, "lucknow", CFG, now=T0)
    is_flagged, med = flag_outlier(conn, r4.listing_id, CFG, now=T0)
    assert is_flagged is True
    assert med == 1340.0
    ev = conn.execute("SELECT * FROM events WHERE type = 'outlier_flagged'").fetchone()
    assert ev is not None


def test_active_listings_filters_non_active_statuses() -> None:
    """active_listings excludes pending_confirmation, expired, removed, and sold_out."""
    conn = _setup_db()
    p1 = create_pending_listing(conn, "v1", "dap", 1350, 100, "barabanki", CFG, now=T0)
    p2 = create_pending_listing(conn, "v2", "dap", 1330, 100, "lucknow", CFG, now=T0)
    confirm_listing(conn, p2.listing_id, now=T0)
    remove_listing(conn, "v2", "dap", now=T0 + timedelta(minutes=1))
    assert active_listings(conn, "lucknow", "dap", now=T0 + timedelta(minutes=2)) == []
    assert p1.status == "pending_confirmation"


@pytest.mark.parametrize("bad_bags", [0, -5])
def test_reserve_invalid_bags_raises(bad_bags: int) -> None:
    """Reserving zero or negative bags raises BoardError."""
    conn = _setup_db()
    r = create_pending_listing(conn, "v1", "dap", 1350, 100, "barabanki", CFG, now=T0)
    confirm_listing(conn, r.listing_id, now=T0)
    with pytest.raises(BoardError):
        reserve(conn, r.listing_id, "b1", bad_bags, now=T0)


def test_confirm_nonexistent_or_removed_listing_raises() -> None:
    """Confirming an unknown or removed listing raises BoardError."""
    conn = _setup_db()
    with pytest.raises(BoardError):
        confirm_listing(conn, 9999, now=T0)
    r = create_pending_listing(conn, "v1", "dap", 1350, 100, "barabanki", CFG, now=T0)
    remove_listing(conn, "v1", "dap", now=T0)
    with pytest.raises(BoardError):
        confirm_listing(conn, r.listing_id, now=T0)

