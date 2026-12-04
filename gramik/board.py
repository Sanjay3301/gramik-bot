"""Rate-board state, reservations, transactions, expiry, and outlier detection."""

from __future__ import annotations

import sqlite3
import statistics
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from gramik.config import AppConfig
from gramik.db import log_event, utc_now_iso
from gramik.geo import cluster_of, nearest_clusters

LISTING_EXPIRY_HOURS = 72
REMINDER_HOURS = 48
PENDING_TTL_MINUTES = 10
RESERVATION_TTL_MINUTES = 10
OUTLIER_THRESHOLD = 0.20
MIN_OUTLIER_PEERS = 3
MAX_PRICE_PER_BAG = 50_000
MAX_STOCK_BAGS = 100_000


class BoardError(ValueError):
    """Base error for rejected board operations (invalid values, missing district, etc.)."""


class UnauthorizedVendorError(BoardError):
    """Raised when vendor identity is missing, unknown, lacks vendor role, or lacks ownership."""


class ConfirmExpiredError(BoardError):
    """Raised when a vendor tries to confirm after the 10-minute pending window."""


class DealRematchError(BoardError):
    """Raised when stock or listing status changed before deal confirmation."""


class AmbiguousProductError(BoardError):
    """Raised when a vendor with multiple active products omits the product name."""

    def __init__(self, products: list[str]) -> None:
        self.products = products
        super().__init__(f"Multiple active products: {', '.join(products)}")


@dataclass
class ListingResult:
    """Summary returned by listing creation, update, or confirmation."""

    listing_id: int
    status: str
    flagged: bool
    median_price: float | None = None


@dataclass(frozen=True)
class VendorValidationResult:
    """Structured outcome for vendor identity and authorization validation."""

    ok: bool
    status: str
    vendor_id: str | None = None
    vendor_name: str | None = None
    role: str | None = None
    duplicate_name_count: int = 0
    reason: str = ""


def validate_vendor_identity(
    conn: sqlite3.Connection,
    vendor_id: str | None,
    *,
    action: str = "listing",
    listing_id: int | None = None,
    claimed_name: str | None = None,
) -> VendorValidationResult:
    """Validate actor vendor_id, role authorization, name consistency, and listing ownership."""
    if not vendor_id or not str(vendor_id).strip():
        return VendorValidationResult(ok=False, status="missing_vendor", reason="Vendor identity is missing")
    vid = str(vendor_id).strip()
    row = conn.execute("SELECT user_id, name, role FROM users WHERE user_id = ?", (vid,)).fetchone()
    if row is None:
        return VendorValidationResult(ok=False, status="unknown_vendor", vendor_id=vid, reason=f"Unknown vendor_id '{vid}'")

    name = str(row["name"])
    role = str(row["role"])
    dup_count = int(conn.execute("SELECT COUNT(*) AS c FROM users WHERE LOWER(name) = LOWER(?)", (name,)).fetchone()["c"])

    if claimed_name is not None and claimed_name.strip().lower() != name.lower():
        return VendorValidationResult(
            ok=False,
            status="incorrect_vendor",
            vendor_id=vid,
            vendor_name=name,
            role=role,
            duplicate_name_count=dup_count,
            reason=f"Vendor identity mismatch: expected '{name}', got '{claimed_name}'",
        )
    if action in ("listing", "update", "remove") and role not in ("vendor", "both"):
        return VendorValidationResult(
            ok=False,
            status="unauthorized_role",
            vendor_id=vid,
            vendor_name=name,
            role=role,
            duplicate_name_count=dup_count,
            reason=f"User '{vid}' has role '{role}', not authorized for {action}",
        )
    if listing_id is not None:
        lrow = conn.execute("SELECT vendor_id FROM listings WHERE listing_id = ?", (listing_id,)).fetchone()
        if lrow is None:
            return VendorValidationResult(
                ok=False,
                status="listing_not_found",
                vendor_id=vid,
                vendor_name=name,
                role=role,
                duplicate_name_count=dup_count,
                reason=f"Listing {listing_id} not found",
            )
        if str(lrow["vendor_id"]) != vid:
            return VendorValidationResult(
                ok=False,
                status="unauthorized_owner",
                vendor_id=vid,
                vendor_name=name,
                role=role,
                duplicate_name_count=dup_count,
                reason=f"Vendor '{vid}' cannot modify listing {listing_id} owned by '{lrow['vendor_id']}'",
            )
    status = "valid_duplicate_name" if dup_count > 1 else "valid"
    return VendorValidationResult(
        ok=True,
        status=status,
        vendor_id=vid,
        vendor_name=name,
        role=role,
        duplicate_name_count=dup_count,
        reason="ok" if dup_count <= 1 else "Multiple users share this display name; resolved by user_id",
    )


def _resolve_now(now: datetime | None) -> datetime:
    """Normalize optional simulated clock timestamp to UTC datetime."""
    dt = now if now is not None else datetime.now(timezone.utc)
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _validate_bounds(price_per_bag: int | None, stock_bags: int | None, cfg: AppConfig | None = None) -> None:
    """Reject non-positive prices, negative stock, or absurdly large values before DB writes."""
    max_price = cfg.settings.max_price_per_bag if cfg else MAX_PRICE_PER_BAG
    max_stock = cfg.settings.max_stock_bags if cfg else MAX_STOCK_BAGS
    if price_per_bag is not None and (price_per_bag <= 0 or price_per_bag > max_price):
        raise BoardError(f"Invalid price_per_bag: {price_per_bag}")
    if stock_bags is not None and (stock_bags < 0 or stock_bags > max_stock):
        raise BoardError(f"Invalid stock_bags: {stock_bags}")


def _cluster_median(
    conn: sqlite3.Connection,
    cluster: str,
    product: str,
    exclude_vendor_id: str,
    now_iso: str,
) -> list[int]:
    """Fetch active peer prices for a product in a cluster, excluding the posting vendor."""
    rows = conn.execute(
        """
        SELECT price_per_bag FROM listings
        WHERE cluster = ? AND product = ? AND status = 'active'
          AND expires_at > ? AND vendor_id != ?
        """,
        (cluster, product, now_iso, exclude_vendor_id),
    ).fetchall()
    return [int(r["price_per_bag"]) for r in rows]


def compute_outlier(
    conn: sqlite3.Connection,
    product: str,
    price_per_bag: int,
    cluster: str,
    vendor_id: str,
    cfg: AppConfig,
    now: datetime | None = None,
) -> tuple[bool, float | None]:
    """Flag price if deviation > configured threshold from cluster median (or nearest cluster when peers < min)."""
    now_iso = utc_now_iso(_resolve_now(now))
    peer_prices = _cluster_median(conn, cluster, product, vendor_id, now_iso)
    threshold = cfg.settings.outlier_threshold
    min_peers = cfg.settings.min_outlier_peers
    if len(peer_prices) >= min_peers:
        med = float(statistics.median(peer_prices))
        return abs(price_per_bag - med) / med > threshold, med

    # Fewer than min_peers locally: fall back to the immediate nearest cluster's median if it exists.
    neighbors = nearest_clusters(cluster, cfg)
    if neighbors:
        near_prices = _cluster_median(conn, neighbors[0], product, vendor_id, now_iso)
        if near_prices:
            med = float(statistics.median(near_prices))
            return abs(price_per_bag - med) / med > threshold, med
    return False, None


def flag_outlier(
    conn: sqlite3.Connection,
    listing_id: int,
    cfg: AppConfig,
    now: datetime | None = None,
) -> tuple[bool, float | None]:
    """Recompute and persist the outlier flag for an existing listing row."""
    dt = _resolve_now(now)
    row = conn.execute("SELECT * FROM listings WHERE listing_id = ?", (listing_id,)).fetchone()
    if row is None:
        raise BoardError(f"Listing {listing_id} not found")
    is_flagged, med = compute_outlier(
        conn, row["product"], int(row["price_per_bag"]), row["cluster"], row["vendor_id"], cfg, dt
    )
    conn.execute("UPDATE listings SET flagged = ? WHERE listing_id = ?", (1 if is_flagged else 0, listing_id))
    if is_flagged:
        log_event(conn, utc_now_iso(dt), row["vendor_id"], "outlier_flagged", {"listing_id": listing_id, "median": med})
    conn.commit()
    return is_flagged, med


def create_pending_listing(
    conn: sqlite3.Connection,
    vendor_id: str,
    product: str,
    price_per_bag: int,
    stock_bags: int,
    district: str,
    cfg: AppConfig,
    now: datetime | None = None,
) -> ListingResult:
    """Create or update a pending_confirmation listing with a configurable confirmation window."""
    auth = validate_vendor_identity(conn, vendor_id, action="listing")
    if not auth.ok:
        raise UnauthorizedVendorError(auth.reason)
    if product not in cfg.products:
        raise BoardError(f"Unsupported product '{product}'")
    _validate_bounds(price_per_bag, stock_bags, cfg)
    cluster = cluster_of(district, cfg)
    dt = _resolve_now(now)
    now_iso = utc_now_iso(dt)
    pending_exp = utc_now_iso(dt + timedelta(minutes=cfg.settings.pending_ttl_minutes))
    is_flagged, med = compute_outlier(conn, product, price_per_bag, cluster, vendor_id, cfg, dt)

    existing = conn.execute(
        "SELECT listing_id FROM listings WHERE vendor_id = ? AND product = ? AND status IN ('active', 'pending_confirmation')",
        (vendor_id, product),
    ).fetchone()
    if existing is not None:
        lid = int(existing["listing_id"])
        conn.execute(
            """
            UPDATE listings SET price_per_bag = ?, stock_bags = ?, district = ?, cluster = ?,
                status = 'pending_confirmation', flagged = ?, updated_at = ?, expires_at = ?
            WHERE listing_id = ?
            """,
            (price_per_bag, stock_bags, district, cluster, 1 if is_flagged else 0, now_iso, pending_exp, lid),
        )
    else:
        cur = conn.execute(
            """
            INSERT INTO listings (
                vendor_id, product, price_per_bag, stock_bags, district, cluster,
                status, flagged, created_at, updated_at, expires_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'pending_confirmation', ?, ?, ?, ?)
            """,
            (vendor_id, product, price_per_bag, stock_bags, district, cluster, 1 if is_flagged else 0, now_iso, now_iso, pending_exp),
        )
        lid = int(cur.lastrowid)

    log_event(conn, now_iso, vendor_id, "listing_pending", {"listing_id": lid, "product": product, "price": price_per_bag, "stock": stock_bags, "flagged": is_flagged})
    conn.commit()
    return ListingResult(listing_id=lid, status="pending_confirmation", flagged=is_flagged, median_price=med)


def confirm_listing(
    conn: sqlite3.Connection,
    listing_id: int,
    now: datetime | None = None,
    cfg: AppConfig | None = None,
) -> ListingResult:
    """Confirm a pending listing into active status (idempotent if already active)."""
    dt = _resolve_now(now)
    now_iso = utc_now_iso(dt)
    row = conn.execute("SELECT * FROM listings WHERE listing_id = ?", (listing_id,)).fetchone()
    if row is None:
        raise BoardError(f"Listing {listing_id} not found")
    if row["status"] == "active":
        return ListingResult(listing_id=listing_id, status="active", flagged=bool(row["flagged"]))
    if row["status"] != "pending_confirmation":
        raise BoardError(f"Listing {listing_id} cannot be confirmed from status '{row['status']}'")
    if now_iso >= row["expires_at"]:
        conn.execute("UPDATE listings SET status = 'expired', updated_at = ? WHERE listing_id = ?", (now_iso, listing_id))
        log_event(conn, now_iso, row["vendor_id"], "pending_expired", {"listing_id": listing_id})
        conn.commit()
        raise ConfirmExpiredError("Pending confirmation expired")

    expiry_hours = cfg.settings.listing_expiry_hours if cfg else LISTING_EXPIRY_HOURS
    active_exp = utc_now_iso(dt + timedelta(hours=expiry_hours))
    conn.execute(
        "UPDATE listings SET status = 'active', updated_at = ?, expires_at = ? WHERE listing_id = ?",
        (now_iso, active_exp, listing_id),
    )
    log_event(conn, now_iso, row["vendor_id"], "listing_confirmed", {"listing_id": listing_id, "expires_at": active_exp})
    conn.commit()
    return ListingResult(listing_id=listing_id, status="active", flagged=bool(row["flagged"]))


def apply_update(
    conn: sqlite3.Connection,
    vendor_id: str,
    product: str,
    cfg: AppConfig,
    price_per_bag: int | None = None,
    stock_bags: int | None = None,
    district: str | None = None,
    now: datetime | None = None,
    target_listing_id: int | None = None,
) -> ListingResult:
    """Apply partial price/stock updates in place, reactivating sold_out or creating if missing."""
    auth = validate_vendor_identity(conn, vendor_id, action="update", listing_id=target_listing_id)
    if not auth.ok:
        raise UnauthorizedVendorError(auth.reason)
    _validate_bounds(price_per_bag, stock_bags, cfg)
    if price_per_bag is None and stock_bags is None:
        raise BoardError("Update requires at least price_per_bag or stock_bags")

    dt = _resolve_now(now)
    now_iso = utc_now_iso(dt)
    active_exp = utc_now_iso(dt + timedelta(hours=cfg.settings.listing_expiry_hours))

    row = conn.execute(
        "SELECT * FROM listings WHERE vendor_id = ? AND product = ? AND status = 'active'",
        (vendor_id, product),
    ).fetchone()
    if row is None:
        row = conn.execute(
            "SELECT * FROM listings WHERE vendor_id = ? AND product = ? AND status = 'sold_out' ORDER BY listing_id DESC LIMIT 1",
            (vendor_id, product),
        ).fetchone()

    if row is None:
        if price_per_bag is None or stock_bags is None or district is None:
            raise BoardError("No existing listing found; price, stock, and district are required to create one")
        pending = create_pending_listing(conn, vendor_id, product, price_per_bag, stock_bags, district, cfg, dt)
        return confirm_listing(conn, pending.listing_id, dt)

    new_price = int(price_per_bag if price_per_bag is not None else row["price_per_bag"])
    new_stock = int(stock_bags if stock_bags is not None else row["stock_bags"])
    new_district = district or row["district"]
    new_cluster = cluster_of(new_district, cfg)
    new_status = "sold_out" if new_stock == 0 else "active"
    is_flagged, med = compute_outlier(conn, product, new_price, new_cluster, vendor_id, cfg, dt)
    lid = int(row["listing_id"])

    conn.execute(
        """
        UPDATE listings SET price_per_bag = ?, stock_bags = ?, district = ?, cluster = ?,
            status = ?, flagged = ?, updated_at = ?, expires_at = ?
        WHERE listing_id = ?
        """,
        (new_price, new_stock, new_district, new_cluster, new_status, 1 if is_flagged else 0, now_iso, active_exp, lid),
    )
    log_event(conn, now_iso, vendor_id, "listing_updated", {"listing_id": lid, "price": new_price, "stock": new_stock, "status": new_status})
    conn.commit()
    return ListingResult(listing_id=lid, status=new_status, flagged=is_flagged, median_price=med)


def remove_listing(
    conn: sqlite3.Connection,
    vendor_id: str,
    product: str | None = None,
    now: datetime | None = None,
    target_listing_id: int | None = None,
) -> list[int]:
    """Remove a vendor's live listing for product (or sole active listing if product omitted)."""
    auth = validate_vendor_identity(conn, vendor_id, action="remove", listing_id=target_listing_id)
    if not auth.ok:
        raise UnauthorizedVendorError(auth.reason)
    dt = _resolve_now(now)
    now_iso = utc_now_iso(dt)
    if product is None:
        rows = conn.execute(
            "SELECT listing_id, product FROM listings WHERE vendor_id = ? AND status IN ('active', 'pending_confirmation')",
            (vendor_id,),
        ).fetchall()
        if not rows:
            return []
        if len(rows) > 1:
            raise AmbiguousProductError([str(r["product"]) for r in rows])
        target_ids = [int(rows[0]["listing_id"])]
    else:
        rows = conn.execute(
            "SELECT listing_id FROM listings WHERE vendor_id = ? AND product = ? AND status IN ('active', 'pending_confirmation')",
            (vendor_id, product),
        ).fetchall()
        target_ids = [int(r["listing_id"]) for r in rows]

    for lid in target_ids:
        conn.execute("UPDATE listings SET status = 'removed', updated_at = ? WHERE listing_id = ?", (now_iso, lid))
        log_event(conn, now_iso, vendor_id, "listing_removed", {"listing_id": lid})
    if target_ids:
        conn.commit()
    return target_ids


def remove_all(conn: sqlite3.Connection, vendor_id: str, now: datetime | None = None) -> list[int]:
    """Remove all active and pending listings belonging to vendor_id."""
    auth = validate_vendor_identity(conn, vendor_id, action="remove")
    if not auth.ok:
        raise UnauthorizedVendorError(auth.reason)
    dt = _resolve_now(now)
    now_iso = utc_now_iso(dt)
    rows = conn.execute(
        "SELECT listing_id FROM listings WHERE vendor_id = ? AND status IN ('active', 'pending_confirmation')",
        (vendor_id,),
    ).fetchall()
    removed_ids = [int(r["listing_id"]) for r in rows]
    for lid in removed_ids:
        conn.execute("UPDATE listings SET status = 'removed', updated_at = ? WHERE listing_id = ?", (now_iso, lid))
        log_event(conn, now_iso, vendor_id, "listing_removed", {"listing_id": lid})
    if removed_ids:
        conn.commit()
    return removed_ids


def expire_old_listings(conn: sqlite3.Connection, now: datetime | None = None) -> list[int]:
    """Mark active (>=72h) and pending (>=10m) listings past expires_at as expired (inclusive)."""
    dt = _resolve_now(now)
    now_iso = utc_now_iso(dt)
    rows = conn.execute(
        "SELECT listing_id, vendor_id FROM listings WHERE status IN ('active', 'pending_confirmation') AND expires_at <= ?",
        (now_iso,),
    ).fetchall()
    expired_ids = [int(r["listing_id"]) for r in rows]
    for r in rows:
        lid = int(r["listing_id"])
        conn.execute("UPDATE listings SET status = 'expired', updated_at = ? WHERE listing_id = ?", (now_iso, lid))
        log_event(conn, now_iso, r["vendor_id"], "listing_expired", {"listing_id": lid})
    if expired_ids:
        conn.commit()
    return expired_ids


def get_reminder_candidates(
    conn: sqlite3.Connection,
    now: datetime | None = None,
    reminder_hours: int = REMINDER_HOURS,
) -> list[sqlite3.Row]:
    """Return active listings at least reminder_hours old (inclusive) that have not expired yet."""
    dt = _resolve_now(now)
    expire_old_listings(conn, dt)
    cutoff_iso = utc_now_iso(dt - timedelta(hours=reminder_hours))
    now_iso = utc_now_iso(dt)
    return conn.execute(
        "SELECT * FROM listings WHERE status = 'active' AND updated_at <= ? AND expires_at > ?",
        (cutoff_iso, now_iso),
    ).fetchall()


def release_expired_reservations(conn: sqlite3.Connection, now: datetime | None = None) -> int:
    """Release expired reservation holds (inclusive at 10m) and log each release."""
    dt = _resolve_now(now)
    now_iso = utc_now_iso(dt)
    rows = conn.execute(
        "SELECT res_id, buyer_id, listing_id FROM reservations WHERE status = 'active' AND expires_at <= ?",
        (now_iso,),
    ).fetchall()
    for r in rows:
        conn.execute("UPDATE reservations SET status = 'expired' WHERE res_id = ?", (int(r["res_id"]),))
        log_event(conn, now_iso, r["buyer_id"], "reservation_expired", {"res_id": int(r["res_id"]), "listing_id": int(r["listing_id"])})
    if rows:
        conn.commit()
    return len(rows)


def _reserved_bags(conn: sqlite3.Connection, listing_id: int, now_iso: str, exclude_buyer_id: str | None = None) -> int:
    """Sum active unexpired reservations on a listing (optionally excluding one buyer)."""
    if exclude_buyer_id is not None:
        row = conn.execute(
            "SELECT COALESCE(SUM(bags), 0) AS total FROM reservations WHERE listing_id = ? AND status = 'active' AND expires_at > ? AND buyer_id != ?",
            (listing_id, now_iso, exclude_buyer_id),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT COALESCE(SUM(bags), 0) AS total FROM reservations WHERE listing_id = ? AND status = 'active' AND expires_at > ?",
            (listing_id, now_iso),
        ).fetchone()
    return int(row["total"])


def active_listings(
    conn: sqlite3.Connection,
    cluster: str,
    product: str,
    now: datetime | None = None,
    exclude_vendor_id: str | None = None,
) -> list[dict[str, Any]]:
    """Return active listings in cluster for product with available (unreserved) stock > 0."""
    dt = _resolve_now(now)
    expire_old_listings(conn, dt)
    release_expired_reservations(conn, dt)
    now_iso = utc_now_iso(dt)

    rows = conn.execute(
        """
        SELECT l.*, u.name AS vendor_name
        FROM listings l
        JOIN users u ON u.user_id = l.vendor_id
        WHERE l.cluster = ? AND l.product = ? AND l.status = 'active' AND l.expires_at > ?
        ORDER BY l.created_at ASC, l.listing_id ASC
        """,
        (cluster, product, now_iso),
    ).fetchall()

    results: list[dict[str, Any]] = []
    for r in rows:
        if exclude_vendor_id is not None and r["vendor_id"] == exclude_vendor_id:
            continue
        held = _reserved_bags(conn, int(r["listing_id"]), now_iso)
        avail = int(r["stock_bags"]) - held
        if avail <= 0:
            continue
        item = dict(r)
        item["available_bags"] = avail
        results.append(item)
    return results


def reserve(
    conn: sqlite3.Connection,
    listing_id: int,
    buyer_id: str,
    bags: int,
    now: datetime | None = None,
    ttl_minutes: int = RESERVATION_TTL_MINUTES,
) -> int:
    """Place an atomic reservation hold on available stock for a buyer."""
    if bags <= 0:
        raise BoardError("Reservation bags must be > 0")
    dt = _resolve_now(now)
    now_iso = utc_now_iso(dt)
    res_exp = utc_now_iso(dt + timedelta(minutes=ttl_minutes))

    # Serialize concurrent reservation attempts with BEGIN IMMEDIATE.
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("UPDATE reservations SET status = 'expired' WHERE status = 'active' AND expires_at <= ?", (now_iso,))
        row = conn.execute("SELECT * FROM listings WHERE listing_id = ?", (listing_id,)).fetchone()
        if row is None or row["status"] != "active" or row["expires_at"] <= now_iso:
            raise DealRematchError(f"Listing {listing_id} is no longer active")
        if row["vendor_id"] == buyer_id:
            raise BoardError("Vendor cannot reserve own listing")
        avail = int(row["stock_bags"]) - _reserved_bags(conn, listing_id, now_iso)
        if avail < bags:
            raise DealRematchError(f"Only {avail} bags available on listing {listing_id}")

        cur = conn.execute(
            "INSERT INTO reservations (listing_id, buyer_id, bags, expires_at, status) VALUES (?, ?, ?, ?, 'active')",
            (listing_id, buyer_id, bags, res_exp),
        )
        res_id = int(cur.lastrowid)
        log_event(conn, now_iso, buyer_id, "reserved", {"res_id": res_id, "listing_id": listing_id, "bags": bags})
        conn.commit()
        return res_id
    except Exception:
        conn.rollback()
        raise


def _verify_deal_allocations(
    conn: sqlite3.Connection,
    buyer_id: str,
    allocations: list[tuple[int, int]],
    now_iso: str,
) -> tuple[str, int, int, list[tuple[int, str, int, int, int]]]:
    """Verify listing status, stock availability, and self-deal guard inside a transaction."""
    verified: list[tuple[int, str, int, int, int]] = []
    product_name: str | None = None
    total_bags = 0
    total_amount = 0

    for listing_id, bags in allocations:
        if bags <= 0:
            raise BoardError("Allocation bags must be > 0")
        row = conn.execute("SELECT * FROM listings WHERE listing_id = ?", (listing_id,)).fetchone()
        if row is None or row["status"] != "active" or row["expires_at"] <= now_iso:
            raise DealRematchError(f"Listing {listing_id} is no longer active")
        if row["vendor_id"] == buyer_id:
            raise BoardError("Buyer cannot buy own listing")
        if product_name is None:
            product_name = str(row["product"])
        elif row["product"] != product_name:
            raise BoardError("All allocations in a deal must be for the same product")

        held_by_others = _reserved_bags(conn, listing_id, now_iso, exclude_buyer_id=buyer_id)
        avail = int(row["stock_bags"]) - held_by_others
        if avail < bags:
            raise DealRematchError(f"Insufficient stock on listing {listing_id}: {avail} < {bags}")

        new_stock = int(row["stock_bags"]) - bags
        price = int(row["price_per_bag"])
        verified.append((listing_id, str(row["vendor_id"]), bags, price, new_stock))
        total_bags += bags
        total_amount += bags * price

    assert product_name is not None
    return product_name, total_bags, total_amount, verified


def confirm_deal(
    conn: sqlite3.Connection,
    buyer_id: str,
    allocations: list[tuple[int, int]],
    now: datetime | None = None,
    idempotency_key: str | None = None,
) -> int:
    """Confirm a deal across allocations in ONE atomic transaction (idempotent if key repeated)."""
    if not allocations:
        raise BoardError("No allocations provided for deal")
    if not buyer_id or not str(buyer_id).strip():
        raise BoardError("buyer_id is required")
    dt = _resolve_now(now)
    now_iso = utc_now_iso(dt)

    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        if idempotency_key is not None:
            existing = conn.execute(
                "SELECT deal_id FROM deals WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if existing is not None:
                conn.rollback()
                return int(existing["deal_id"])
        conn.execute("UPDATE reservations SET status = 'expired' WHERE status = 'active' AND expires_at <= ?", (now_iso,))
        product_name, total_bags, total_amount, verified = _verify_deal_allocations(
            conn, buyer_id, allocations, now_iso
        )
        cur = conn.execute(
            "INSERT INTO deals (buyer_id, product, total_bags, total_amount, created_at, idempotency_key) VALUES (?, ?, ?, ?, ?, ?)",
            (buyer_id, product_name, total_bags, total_amount, now_iso, idempotency_key),
        )
        deal_id = int(cur.lastrowid)

        for listing_id, vendor_id, bags, price, new_stock in verified:
            new_status = "sold_out" if new_stock == 0 else "active"
            upd = conn.execute(
                "UPDATE listings SET stock_bags = ?, status = ?, updated_at = ? WHERE listing_id = ? AND status = 'active' AND stock_bags >= ?",
                (new_stock, new_status, now_iso, listing_id, bags),
            )
            if upd.rowcount != 1:
                raise DealRematchError(f"Concurrent stock update on listing {listing_id}")
            conn.execute(
                "UPDATE reservations SET status = 'consumed' WHERE listing_id = ? AND buyer_id = ? AND status = 'active'",
                (listing_id, buyer_id),
            )
            conn.execute(
                "INSERT INTO deal_items (deal_id, listing_id, vendor_id, bags, price_per_bag) VALUES (?, ?, ?, ?, ?)",
                (deal_id, listing_id, vendor_id, bags, price),
            )

        log_event(conn, now_iso, buyer_id, "deal_confirmed", {"deal_id": deal_id, "product": product_name, "total_bags": total_bags, "total_amount": total_amount})
        conn.commit()
        return deal_id
    except Exception:
        conn.rollback()
        raise
