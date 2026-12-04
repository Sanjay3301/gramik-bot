"""Candidate scoring, top-3 matching, split plans, partial cover, and cluster fallback."""

from __future__ import annotations

import itertools
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from gramik.board import active_listings
from gramik.config import AppConfig
from gramik.db import get_user
from gramik.geo import cluster_of, distance_between_districts, nearest_clusters

# Scoring weights reflect buyer priorities in UP agri-input trading:
# price competitiveness matters most (50%), proximity cuts transport cost (30%),
# and single-vendor full stock avoids split coordination overhead (20%).
WEIGHT_PRICE = 0.50
WEIGHT_DISTANCE = 0.30
WEIGHT_STOCK = 0.20

MAX_TOP_MATCHES = 3
MAX_SPLIT_VENDORS = 3


@dataclass
class MatchRequest:
    """Normalized buyer matching request."""

    buyer_id: str
    product: str
    qty_bags: int
    buyer_district: str | None = None
    max_price: int | None = None


@dataclass
class MatchOption:
    """Single scored vendor option."""

    listing_id: int
    vendor_id: str
    vendor_name: str
    district: str
    cluster: str
    price_per_bag: int
    available_bags: int
    distance_km: float
    score: float
    reason: str
    created_at: str


@dataclass
class SplitLeg:
    """One vendor allocation inside a multi-vendor split or partial plan."""

    listing_id: int
    vendor_id: str
    vendor_name: str
    district: str
    price_per_bag: int
    bags: int
    distance_km: float


@dataclass
class SplitPlan:
    """Cheapest multi-vendor plan covering the full requested quantity."""

    legs: list[SplitLeg]
    total_bags: int
    total_amount: int
    blended_price: float


@dataclass
class PartialCover:
    """Best-effort local cover when full cluster stock falls short."""

    cluster: str
    available_bags: int
    shortfall_bags: int
    legs: list[SplitLeg]
    nearest_cluster: str | None = None
    nearest_best: MatchOption | None = None


@dataclass
class MatchOutcome:
    """Unified match result returned to the chat engine."""

    kind: Literal["top_matches", "split_plan", "partial_cover", "nearest_cluster", "no_stock", "need_location"]
    options: list[MatchOption] = field(default_factory=list)
    split: SplitPlan | None = None
    partial: PartialCover | None = None
    cluster: str | None = None
    nearest_cluster: str | None = None
    note: str | None = None


def _score_candidates(
    candidates: list[dict[str, Any]],
    requested_qty: int,
    buyer_district: str,
    cfg: AppConfig,
) -> list[MatchOption]:
    """Compute linear 50/30/20 scores and human-readable reasons for candidates."""
    if not candidates:
        return []
    prices = [int(c["price_per_bag"]) for c in candidates]
    dists = [distance_between_districts(buyer_district, str(c["district"]), cfg) for c in candidates]
    min_p, max_p = min(prices), max(prices)
    max_d = max(dists)
    min_d = min(dists)

    scored: list[MatchOption] = []
    for cand, dist in zip(candidates, dists):
        price = int(cand["price_per_bag"])
        avail = int(cand["available_bags"])
        price_score = 1.0 if max_p == min_p else 1.0 - (price - min_p) / (max_p - min_p)
        dist_score = 1.0 if max_d == 0.0 else 1.0 - (dist / max_d)
        stock_score = min(avail, requested_qty) / requested_qty
        w_price = cfg.settings.weight_price
        w_dist = cfg.settings.weight_distance
        w_stock = cfg.settings.weight_stock
        total = w_price * price_score + w_dist * dist_score + w_stock * stock_score

        tags: list[str] = []
        if price == min_p:
            tags.append("sabse sasta")
        if dist == 0.0 or dist == min_d:
            tags.append("nazdeek")
        if avail >= requested_qty:
            tags.append("poora stock")
        reason = ", ".join(tags) if tags else "achha vikalp"

        scored.append(
            MatchOption(
                listing_id=int(cand["listing_id"]),
                vendor_id=str(cand["vendor_id"]),
                vendor_name=str(cand.get("vendor_name", cand["vendor_id"])),
                district=str(cand["district"]),
                cluster=str(cand["cluster"]),
                price_per_bag=price,
                available_bags=avail,
                distance_km=round(dist, 2),
                score=round(total, 6),
                reason=reason,
                created_at=str(cand["created_at"]),
            )
        )

    scored.sort(key=lambda o: (-o.score, o.created_at, o.listing_id))
    return scored


def _resolve_buyer_district(conn: sqlite3.Connection, req: MatchRequest) -> str | None:
    """Use explicit request district or fall back to the buyer's saved profile district."""
    if req.buyer_district:
        return req.buyer_district
    user = get_user(conn, req.buyer_id)
    if user and user["district"]:
        return str(user["district"])
    return None


def _fetch_filtered_candidates(
    conn: sqlite3.Connection,
    cluster: str,
    req: MatchRequest,
    now: datetime | None,
) -> tuple[list[dict[str, Any]], str | None]:
    """Fetch active cluster listings excluding buyer's own and applying optional max_price."""
    cands = active_listings(conn, cluster, req.product, now=now, exclude_vendor_id=req.buyer_id)
    if req.max_price is not None and cands:
        filtered = [c for c in cands if int(c["price_per_bag"]) <= req.max_price]
        if not filtered:
            return [], "all_dropped_by_max_price"
        return filtered, None
    return cands, None


def top_matches(
    conn: sqlite3.Connection,
    req: MatchRequest,
    cfg: AppConfig,
    now: datetime | None = None,
) -> list[MatchOption]:
    """Return up to 3 single-vendor options that fully cover the requested quantity."""
    if req.qty_bags <= 0:
        raise ValueError("Requested quantity must be > 0")
    district = _resolve_buyer_district(conn, req)
    if not district or district not in cfg.locations:
        return []
    cluster = cluster_of(district, cfg)
    cands, _ = _fetch_filtered_candidates(conn, cluster, req, now)
    full = [c for c in cands if int(c["available_bags"]) >= req.qty_bags]
    return _score_candidates(full, req.qty_bags, district, cfg)[:MAX_TOP_MATCHES]


def _allocate_subset(
    subset: tuple[dict[str, Any], ...],
    qty_bags: int,
    buyer_district: str,
    cfg: AppConfig,
) -> SplitPlan | None:
    """Allocate bags greedily across a candidate subset ordered by cheapest price."""
    ordered = sorted(
        subset,
        key=lambda c: (
            int(c["price_per_bag"]),
            distance_between_districts(buyer_district, str(c["district"]), cfg),
            str(c["created_at"]),
            int(c["listing_id"]),
        ),
    )
    remaining = qty_bags
    legs: list[SplitLeg] = []
    total_amount = 0
    for c in ordered:
        if remaining <= 0:
            break
        take = min(remaining, int(c["available_bags"]))
        price = int(c["price_per_bag"])
        dist = round(distance_between_districts(buyer_district, str(c["district"]), cfg), 2)
        legs.append(
            SplitLeg(
                listing_id=int(c["listing_id"]),
                vendor_id=str(c["vendor_id"]),
                vendor_name=str(c.get("vendor_name", c["vendor_id"])),
                district=str(c["district"]),
                price_per_bag=price,
                bags=take,
                distance_km=dist,
            )
        )
        total_amount += take * price
        remaining -= take

    if remaining > 0:
        return None
    return SplitPlan(
        legs=legs,
        total_bags=qty_bags,
        total_amount=total_amount,
        blended_price=round(total_amount / qty_bags, 2),
    )


def _find_best_split(
    cands: list[dict[str, Any]],
    qty_bags: int,
    buyer_district: str,
    cfg: AppConfig,
) -> SplitPlan | None:
    """Find cheapest subset combination covering qty_bags within max_split_vendors."""
    if sum(int(c["available_bags"]) for c in cands) < qty_bags:
        return None
    by_price = sorted(
        cands,
        key=lambda c: (int(c["price_per_bag"]), -int(c["available_bags"]), str(c["created_at"]), int(c["listing_id"])),
    )[:10]
    by_stock = sorted(
        cands,
        key=lambda c: (-int(c["available_bags"]), int(c["price_per_bag"]), str(c["created_at"]), int(c["listing_id"])),
    )[:5]
    seen_ids: set[int] = set()
    ranked: list[dict[str, Any]] = []
    for c in by_price + by_stock:
        lid = int(c["listing_id"])
        if lid not in seen_ids:
            seen_ids.add(lid)
            ranked.append(c)
    best: SplitPlan | None = None
    max_split = cfg.settings.max_split_vendors
    for size in range(2, min(max_split, len(ranked)) + 1):
        for combo in itertools.combinations(ranked, size):
            if sum(int(c["available_bags"]) for c in combo) < qty_bags:
                continue
            plan = _allocate_subset(combo, qty_bags, buyer_district, cfg)
            if plan is None:
                continue
            if best is None or (plan.total_amount, len(plan.legs), sum(l.distance_km for l in plan.legs)) < (
                best.total_amount,
                len(best.legs),
                sum(l.distance_km for l in best.legs),
            ):
                best = plan
    return best


def split_plan(
    conn: sqlite3.Connection,
    req: MatchRequest,
    cfg: AppConfig,
    now: datetime | None = None,
) -> SplitPlan | None:
    """Find the cheapest combination of up to max_split_vendors that covers req.qty_bags."""
    if req.qty_bags <= 0:
        raise ValueError("Requested quantity must be > 0")
    district = _resolve_buyer_district(conn, req)
    if not district or district not in cfg.locations:
        return None
    cluster = cluster_of(district, cfg)
    cands, _ = _fetch_filtered_candidates(conn, cluster, req, now)
    return _find_best_split(cands, req.qty_bags, district, cfg)


def _nearest_cluster_best(
    conn: sqlite3.Connection,
    cluster: str,
    req: MatchRequest,
    buyer_district: str,
    cfg: AppConfig,
    now: datetime | None,
) -> tuple[str | None, MatchOption | None, SplitPlan | None, str | None]:
    """Walk nearest clusters in distance order, checking single-vendor then within-cluster split."""
    drop_note: str | None = None
    for near_cluster in nearest_clusters(cluster, cfg):
        cands, note = _fetch_filtered_candidates(conn, near_cluster, req, now)
        if note:
            drop_note = note
        if not cands:
            continue
        full = [c for c in cands if int(c["available_bags"]) >= req.qty_bags]
        if full:
            scored = _score_candidates(full, req.qty_bags, buyer_district, cfg)
            return near_cluster, scored[0], None, drop_note
        near_split = _find_best_split(cands, req.qty_bags, buyer_district, cfg)
        scored = _score_candidates(cands, req.qty_bags, buyer_district, cfg)
        if near_split is not None:
            return near_cluster, (scored[0] if scored else None), near_split, drop_note
        if scored:
            return near_cluster, scored[0], None, drop_note
    return None, None, None, drop_note


def partial_cover(
    conn: sqlite3.Connection,
    req: MatchRequest,
    cfg: AppConfig,
    now: datetime | None = None,
) -> PartialCover | None:
    """Build a partial-cover plan when cluster stock is positive but short of req.qty_bags."""
    if req.qty_bags <= 0:
        raise ValueError("Requested quantity must be > 0")
    district = _resolve_buyer_district(conn, req)
    if not district or district not in cfg.locations:
        return None
    cluster = cluster_of(district, cfg)
    cands, _ = _fetch_filtered_candidates(conn, cluster, req, now)
    if not cands:
        return None

    ordered = sorted(
        cands,
        key=lambda c: (
            int(c["price_per_bag"]),
            distance_between_districts(district, str(c["district"]), cfg),
            str(c["created_at"]),
            int(c["listing_id"]),
        ),
    )[: cfg.settings.max_split_vendors]
    legs: list[SplitLeg] = []
    avail_sum = 0
    for c in ordered:
        bags = int(c["available_bags"])
        take = min(bags, req.qty_bags - avail_sum)
        if take <= 0:
            break
        legs.append(
            SplitLeg(
                listing_id=int(c["listing_id"]),
                vendor_id=str(c["vendor_id"]),
                vendor_name=str(c.get("vendor_name", c["vendor_id"])),
                district=str(c["district"]),
                price_per_bag=int(c["price_per_bag"]),
                bags=take,
                distance_km=round(distance_between_districts(district, str(c["district"]), cfg), 2),
            )
        )
        avail_sum += take

    shortfall = max(0, req.qty_bags - avail_sum)
    near_cluster, near_best, _, _ = _nearest_cluster_best(conn, cluster, req, district, cfg, now)
    return PartialCover(
        cluster=cluster,
        available_bags=avail_sum,
        shortfall_bags=shortfall,
        legs=legs,
        nearest_cluster=near_cluster,
        nearest_best=near_best,
    )


def match_request(
    conn: sqlite3.Connection,
    req: MatchRequest,
    cfg: AppConfig,
    now: datetime | None = None,
) -> MatchOutcome:
    """Run the full matching cascade: top_matches -> split_plan -> partial_cover -> nearest_cluster -> no_stock."""
    if req.qty_bags <= 0:
        raise ValueError("Requested quantity must be > 0")
    district = _resolve_buyer_district(conn, req)
    if not district or district not in cfg.locations:
        return MatchOutcome(kind="need_location")
    cluster = cluster_of(district, cfg)

    cands, drop_note = _fetch_filtered_candidates(conn, cluster, req, now)
    full = [c for c in cands if int(c["available_bags"]) >= req.qty_bags]
    if full:
        opts = _score_candidates(full, req.qty_bags, district, cfg)[:MAX_TOP_MATCHES]
        return MatchOutcome(kind="top_matches", options=opts, cluster=cluster)

    if cands:
        plan = split_plan(conn, req, cfg, now=now)
        if plan is not None:
            return MatchOutcome(kind="split_plan", split=plan, cluster=cluster)
        part = partial_cover(conn, req, cfg, now=now)
        return MatchOutcome(kind="partial_cover", partial=part, cluster=cluster)

    near_cluster, near_best, near_split, near_note = _nearest_cluster_best(conn, cluster, req, district, cfg, now)
    note = drop_note or near_note
    if near_cluster and (near_best or near_split):
        return MatchOutcome(
            kind="nearest_cluster",
            options=[near_best] if near_best else [],
            split=near_split,
            cluster=cluster,
            nearest_cluster=near_cluster,
            note=note,
        )
    return MatchOutcome(kind="no_stock", cluster=cluster, note=note)
