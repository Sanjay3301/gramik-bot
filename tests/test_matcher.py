"""Unit tests for candidate scoring, split plans, partial cover, and fallback (Phase 6)."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from gramik.board import (
    DealRematchError,
    confirm_deal,
    confirm_listing,
    create_pending_listing,
    remove_listing,
    reserve,
)
from gramik.config import load_config
from gramik.db import get_connection, init_db, upsert_user
from gramik.matcher import MatchRequest, match_request, partial_cover, split_plan, top_matches

CFG = load_config()
T0 = datetime(2026, 6, 1, 8, 0, 0, tzinfo=timezone.utc)


def _setup_db() -> sqlite3.Connection:
    """Create an initialized DB with vendors across clusters and buyers."""
    conn = get_connection(":memory:")
    init_db(conn)
    users = [
        ("va", "Vendor A", "vendor", "barabanki", "lucknow"),
        ("vb", "Vendor B", "vendor", "lucknow", "lucknow"),
        ("vc", "Vendor C", "vendor", "sitapur", "lucknow"),
        ("vd", "Vendor D", "vendor", "lucknow", "lucknow"),
        ("ve", "Vendor E", "both", "unnao", "lucknow"),
        ("vk", "Kanpur Vendor", "vendor", "kanpur", "kanpur"),
        ("vp", "Prayagraj Vendor", "vendor", "prayagraj", "prayagraj"),
        ("b_lko", "Lucknow Buyer", "buyer", "lucknow", "lucknow"),
        ("b_agr", "Agra Buyer", "buyer", "agra", "agra"),
        ("b_noloc", "NoLoc Buyer", "buyer", "", ""),
    ]
    for uid, name, role, dist, clus in users:
        upsert_user(conn, uid, name, role, dist, clus, "hinglish", T0.isoformat())
    conn.commit()
    return conn


def _add_active(
    conn: sqlite3.Connection,
    vendor_id: str,
    product: str,
    price: int,
    stock: int,
    district: str,
    offset_min: int = 0,
) -> int:
    """Helper to create and confirm an active listing at T0 + offset_min."""
    ts = T0 + timedelta(minutes=offset_min)
    res = create_pending_listing(conn, vendor_id, product, price, stock, district, CFG, now=ts)
    confirm_listing(conn, res.listing_id, now=ts)
    return res.listing_id


def test_brief_table_dap_250_split_plan() -> None:
    """Brief table: A (Barabanki 200 @1350) + B (Lucknow 80 @1330) -> split 80+170, total 335900."""
    conn = _setup_db()
    _add_active(conn, "va", "dap", 1350, 200, "barabanki", 1)
    _add_active(conn, "vb", "dap", 1330, 80, "lucknow", 2)

    req = MatchRequest(buyer_id="b_lko", product="dap", qty_bags=250, buyer_district="lucknow")
    assert top_matches(conn, req, CFG, now=T0 + timedelta(minutes=5)) == []

    outcome = match_request(conn, req, CFG, now=T0 + timedelta(minutes=5))
    assert outcome.kind == "split_plan"
    assert outcome.split is not None
    assert outcome.split.total_bags == 250
    assert outcome.split.total_amount == 335900
    assert outcome.split.blended_price == pytest.approx(1343.6)
    legs = {leg.vendor_id: leg.bags for leg in outcome.split.legs}
    assert legs == {"vb": 80, "va": 170}


def test_brief_table_dap_300_partial_cover() -> None:
    """E6.5: DAP 300 bags with 280 local -> partial cover 280, short 20, nearest cluster hint."""
    conn = _setup_db()
    _add_active(conn, "va", "dap", 1350, 200, "barabanki", 1)
    _add_active(conn, "vb", "dap", 1330, 80, "lucknow", 2)
    _add_active(conn, "vk", "dap", 1360, 100, "kanpur", 3)

    req = MatchRequest(buyer_id="b_lko", product="dap", qty_bags=300, buyer_district="lucknow")
    outcome = match_request(conn, req, CFG, now=T0 + timedelta(minutes=5))
    assert outcome.kind == "partial_cover"
    assert outcome.partial is not None
    assert outcome.partial.available_bags == 280
    assert outcome.partial.shortfall_bags == 20
    assert outcome.partial.nearest_cluster == "kanpur"
    assert outcome.partial.nearest_best is not None


def test_brief_table_urea_250_single_vendor_beats_insufficient_cheaper() -> None:
    """E6.11: C (Sitapur 500 @270) covers 250 alone; D (Lucknow 150 @265) excluded from top_matches."""
    conn = _setup_db()
    _add_active(conn, "vc", "urea", 270, 500, "sitapur", 1)
    _add_active(conn, "vd", "urea", 265, 150, "lucknow", 2)

    req = MatchRequest(buyer_id="b_lko", product="urea", qty_bags=250, buyer_district="lucknow")
    opts = top_matches(conn, req, CFG, now=T0 + timedelta(minutes=5))
    assert len(opts) == 1
    assert opts[0].vendor_id == "vc"
    assert "poora stock" in opts[0].reason


def test_only_one_vendor_no_padding() -> None:
    """E6.1: Single covering vendor returns 1 option with no padding."""
    conn = _setup_db()
    _add_active(conn, "va", "dap", 1350, 300, "barabanki", 1)
    req = MatchRequest(buyer_id="b_lko", product="dap", qty_bags=100, buyer_district="lucknow")
    opts = top_matches(conn, req, CFG, now=T0 + timedelta(minutes=2))
    assert len(opts) == 1


def test_exactly_3_and_more_than_3_capped_at_top_3() -> None:
    """E6.2: Four covering vendors return top 3 only."""
    conn = _setup_db()
    _add_active(conn, "va", "dap", 1350, 200, "barabanki", 1)
    _add_active(conn, "vb", "dap", 1330, 200, "lucknow", 2)
    _add_active(conn, "vc", "dap", 1360, 200, "sitapur", 3)
    _add_active(conn, "vd", "dap", 1340, 200, "lucknow", 4)

    req = MatchRequest(buyer_id="b_lko", product="dap", qty_bags=100, buyer_district="lucknow")
    opts = top_matches(conn, req, CFG, now=T0 + timedelta(minutes=5))
    assert len(opts) == 3
    assert [o.vendor_id for o in opts] == ["vb", "vd", "va"]


def test_split_uses_three_vendors_and_never_exceeds_three() -> None:
    """E6.4: Split covers using 3 vendors and refuses a 4-vendor split."""
    conn = _setup_db()
    _add_active(conn, "va", "dap", 1320, 100, "barabanki", 1)
    _add_active(conn, "vb", "dap", 1330, 100, "lucknow", 2)
    _add_active(conn, "vc", "dap", 1340, 100, "sitapur", 3)
    _add_active(conn, "vd", "dap", 1350, 100, "lucknow", 4)

    req3 = MatchRequest(buyer_id="b_lko", product="dap", qty_bags=250, buyer_district="lucknow")
    plan3 = split_plan(conn, req3, CFG, now=T0 + timedelta(minutes=5))
    assert plan3 is not None
    assert len(plan3.legs) == 3
    assert plan3.total_amount == 100 * 1320 + 100 * 1330 + 50 * 1340

    # 350 bags needs 4 vendors -> split_plan returns None, match_request falls back to partial_cover.
    req4 = MatchRequest(buyer_id="b_lko", product="dap", qty_bags=350, buyer_district="lucknow")
    assert split_plan(conn, req4, CFG, now=T0 + timedelta(minutes=5)) is None
    assert match_request(conn, req4, CFG, now=T0 + timedelta(minutes=5)).kind == "partial_cover"


def test_empty_cluster_falls_back_to_nearest_then_next_nearest() -> None:
    """E6.6 & E6.7: Empty Agra cluster falls back to Kanpur, and if Kanpur empty -> Lucknow."""
    conn = _setup_db()
    _add_active(conn, "va", "dap", 1350, 200, "barabanki", 1)

    req = MatchRequest(buyer_id="b_agr", product="dap", qty_bags=100, buyer_district="agra")
    # Kanpur is empty -> falls through to Lucknow cluster.
    out_lko = match_request(conn, req, CFG, now=T0 + timedelta(minutes=5))
    assert out_lko.kind == "nearest_cluster"
    assert out_lko.cluster == "agra"
    assert out_lko.nearest_cluster == "lucknow"

    # Now add Kanpur (closer to Agra than Lucknow) -> Kanpur is returned first.
    _add_active(conn, "vk", "dap", 1360, 200, "kanpur", 2)
    out_knp = match_request(conn, req, CFG, now=T0 + timedelta(minutes=5))
    assert out_knp.kind == "nearest_cluster"
    assert out_knp.nearest_cluster == "kanpur"


def test_all_clusters_empty_returns_no_stock() -> None:
    """E6.7: When every cluster has zero stock, returns no_stock."""
    conn = _setup_db()
    req = MatchRequest(buyer_id="b_agr", product="mop", qty_bags=50, buyer_district="agra")
    out = match_request(conn, req, CFG, now=T0)
    assert out.kind == "no_stock"
    assert out.options == []


@pytest.mark.parametrize("bad_qty", [0, -10])
def test_zero_or_negative_qty_rejected_before_matching(bad_qty: int) -> None:
    """E6.8: Non-positive requested quantity raises ValueError before matching."""
    conn = _setup_db()
    req = MatchRequest(buyer_id="b_lko", product="dap", qty_bags=bad_qty, buyer_district="lucknow")
    with pytest.raises(ValueError):
        match_request(conn, req, CFG, now=T0)


def test_deterministic_tie_breaking_earliest_first() -> None:
    """E6.9: Equal price and distance break deterministically by earliest created_at across 10 runs."""
    conn = _setup_db()
    _add_active(conn, "vd", "dap", 1350, 200, "lucknow", 10)  # later
    _add_active(conn, "vb", "dap", 1350, 200, "lucknow", 1)   # earlier

    req = MatchRequest(buyer_id="b_lko", product="dap", qty_bags=100, buyer_district="lucknow")
    orders = [
        [o.vendor_id for o in top_matches(conn, req, CFG, now=T0 + timedelta(minutes=15))]
        for _ in range(10)
    ]
    assert all(order == ["vb", "vd"] for order in orders)


def test_price_vs_distance_tradeoff_and_reason_tags() -> None:
    """E6.10: Weights decide between slightly dearer local vs much cheaper distant vendor."""
    conn = _setup_db()
    _add_active(conn, "vc", "dap", 1300, 200, "sitapur", 1)   # far (~85km)
    _add_active(conn, "vb", "dap", 1320, 200, "lucknow", 2)   # same district, slightly dearer
    _add_active(conn, "va", "dap", 1500, 200, "barabanki", 3) # expensive anchor

    req = MatchRequest(buyer_id="b_lko", product="dap", qty_bags=100, buyer_district="lucknow")
    opts = top_matches(conn, req, CFG, now=T0 + timedelta(minutes=5))
    assert opts[0].vendor_id == "vb"
    assert "nazdeek" in opts[0].reason
    assert "sabse sasta" in opts[1].reason


def test_unknown_buyer_location_uses_profile_or_asks() -> None:
    """E6.12: Missing district falls back to user profile, or returns need_location if blank."""
    conn = _setup_db()
    _add_active(conn, "vb", "dap", 1350, 200, "lucknow", 1)

    req_profile = MatchRequest(buyer_id="b_lko", product="dap", qty_bags=50, buyer_district=None)
    assert match_request(conn, req_profile, CFG, now=T0 + timedelta(minutes=2)).kind == "top_matches"

    req_noloc = MatchRequest(buyer_id="b_noloc", product="dap", qty_bags=50, buyer_district=None)
    assert match_request(conn, req_noloc, CFG, now=T0 + timedelta(minutes=2)).kind == "need_location"


def test_buyer_own_listing_excluded_from_matches() -> None:
    """E6.13: Buyer's own listing never appears in their match results."""
    conn = _setup_db()
    _add_active(conn, "ve", "dap", 1300, 200, "unnao", 1)
    _add_active(conn, "va", "dap", 1350, 200, "barabanki", 2)

    req = MatchRequest(buyer_id="ve", product="dap", qty_bags=100, buyer_district="unnao")
    opts = top_matches(conn, req, CFG, now=T0 + timedelta(minutes=5))
    assert [o.vendor_id for o in opts] == ["va"]


def test_reserved_pending_removed_expired_sold_out_excluded() -> None:
    """E6.14, E6.15, E6.16: Pending, removed, expired, sold_out, and reserved stock excluded."""
    conn = _setup_db()
    # Pending (never confirmed, including outlier)
    create_pending_listing(conn, "va", "dap", 135, 200, "barabanki", CFG, now=T0)
    # Active then removed
    lid_b = _add_active(conn, "vb", "dap", 1330, 200, "lucknow", 1)
    remove_listing(conn, "vb", "dap", now=T0 + timedelta(minutes=2))
    # Active then sold_out
    lid_c = _add_active(conn, "vc", "dap", 1340, 100, "sitapur", 3)
    confirm_deal(conn, "b_agr", [(lid_c, 100)], now=T0 + timedelta(minutes=4))
    # Active with 100 bags, 70 reserved by b_agr -> only 30 available
    lid_d = _add_active(conn, "vd", "dap", 1350, 100, "lucknow", 5)
    reserve(conn, lid_d, "b_agr", 70, now=T0 + timedelta(minutes=6))

    req = MatchRequest(buyer_id="b_lko", product="dap", qty_bags=50, buyer_district="lucknow")
    assert top_matches(conn, req, CFG, now=T0 + timedelta(minutes=7)) == []
    part = partial_cover(conn, req, CFG, now=T0 + timedelta(minutes=7))
    assert part is not None
    assert part.available_bags == 30

    # After 73h even lid_d is expired -> no stock in cluster.
    assert match_request(conn, req, CFG, now=T0 + timedelta(hours=73)).kind == "no_stock"


def test_max_price_filter_drops_dearer_options_and_notes_when_all_dropped() -> None:
    """E6.17: max_price drops dearer listings and records note when all options are filtered out."""
    conn = _setup_db()
    _add_active(conn, "va", "dap", 1400, 200, "barabanki", 1)
    _add_active(conn, "vb", "dap", 1330, 200, "lucknow", 2)

    req_ok = MatchRequest(buyer_id="b_lko", product="dap", qty_bags=100, buyer_district="lucknow", max_price=1350)
    opts = top_matches(conn, req_ok, CFG, now=T0 + timedelta(minutes=5))
    assert [o.vendor_id for o in opts] == ["vb"]

    req_strict = MatchRequest(buyer_id="b_lko", product="dap", qty_bags=100, buyer_district="lucknow", max_price=1200)
    out = match_request(conn, req_strict, CFG, now=T0 + timedelta(minutes=5))
    assert out.kind == "no_stock"
    assert out.note == "all_dropped_by_max_price"


def test_sold_out_rematch_returns_next_available_option() -> None:
    """E6.18: When picked option sells out before confirm_deal, re-matching returns remaining vendor."""
    conn = _setup_db()
    lid_b = _add_active(conn, "vb", "dap", 1330, 100, "lucknow", 1)
    _add_active(conn, "va", "dap", 1350, 200, "barabanki", 2)

    req = MatchRequest(buyer_id="b_lko", product="dap", qty_bags=100, buyer_district="lucknow")
    first = match_request(conn, req, CFG, now=T0 + timedelta(minutes=5))
    assert first.options[0].listing_id == lid_b

    # Another buyer grabs vb first -> b_lko's confirm fails -> rematch gives va.
    confirm_deal(conn, "b_agr", [(lid_b, 100)], now=T0 + timedelta(minutes=6))
    with pytest.raises(DealRematchError):
        confirm_deal(conn, "b_lko", [(lid_b, 100)], now=T0 + timedelta(minutes=7))

    rematch = match_request(conn, req, CFG, now=T0 + timedelta(minutes=7))
    assert rematch.kind == "top_matches"
    assert [o.vendor_id for o in rematch.options] == ["va"]


def test_split_picks_cheapest_combination_ignoring_small_expensive_subset() -> None:
    """Split search finds global cheapest 3-vendor combination even when top-3 cheapest fall short."""
    conn = _setup_db()
    _add_active(conn, "va", "dap", 1300, 50, "barabanki", 1)
    _add_active(conn, "vb", "dap", 1310, 50, "lucknow", 2)
    _add_active(conn, "vc", "dap", 1320, 50, "sitapur", 3)
    _add_active(conn, "vd", "dap", 1350, 200, "lucknow", 4)

    req = MatchRequest(buyer_id="b_lko", product="dap", qty_bags=250, buyer_district="lucknow")
    plan = split_plan(conn, req, CFG, now=T0 + timedelta(minutes=5))
    assert plan is not None
    assert len(plan.legs) == 3
    assert {leg.vendor_id: leg.bags for leg in plan.legs} == {"va": 50, "vb": 50, "vd": 150}
    assert plan.total_amount == 50 * 1300 + 50 * 1310 + 150 * 1350


def test_top_matches_single_vendor_exact_qty_and_reason_tags() -> None:
    """Single vendor with exact requested stock gets score 1.0 and all three reason tags."""
    conn = _setup_db()
    _add_active(conn, "vb", "dap", 1350, 100, "lucknow", 1)
    req = MatchRequest(buyer_id="b_lko", product="dap", qty_bags=100, buyer_district="lucknow")
    opts = top_matches(conn, req, CFG, now=T0 + timedelta(minutes=2))
    assert len(opts) == 1
    assert opts[0].score == 1.0
    assert "sabse sasta" in opts[0].reason
    assert "nazdeek" in opts[0].reason
    assert "poora stock" in opts[0].reason


def test_tie_break_on_same_created_at_uses_listing_id() -> None:
    """When price, distance, and created_at match, lower listing_id wins deterministically."""
    conn = _setup_db()
    lid_b = _add_active(conn, "vb", "dap", 1350, 100, "lucknow", 1)
    lid_d = _add_active(conn, "vd", "dap", 1350, 100, "lucknow", 1)
    req = MatchRequest(buyer_id="b_lko", product="dap", qty_bags=50, buyer_district="lucknow")
    opts = top_matches(conn, req, CFG, now=T0 + timedelta(minutes=2))
    assert [o.listing_id for o in opts] == [lid_b, lid_d]


@pytest.mark.parametrize(
    ("product", "qty", "expected_kind"),
    [
        ("dap", 50, "top_matches"),
        ("dap", 250, "split_plan"),
        ("dap", 400, "partial_cover"),
        ("urea", 100, "nearest_cluster"),
        ("npk", 50, "no_stock"),
    ],
)
def test_match_cascade_outcomes_matrix(product: str, qty: int, expected_kind: str) -> None:
    """Matching cascade transitions cleanly through top_matches, split, partial, nearest, no_stock."""
    conn = _setup_db()
    _add_active(conn, "va", "dap", 1350, 150, "barabanki", 1)
    _add_active(conn, "vb", "dap", 1330, 150, "lucknow", 2)
    _add_active(conn, "vk", "urea", 270, 200, "kanpur", 3)

    req = MatchRequest(buyer_id="b_lko", product=product, qty_bags=qty, buyer_district="lucknow")
    out = match_request(conn, req, CFG, now=T0 + timedelta(minutes=5))
    assert out.kind == expected_kind


def test_partial_cover_when_all_other_clusters_empty() -> None:
    """Partial cover still reports local stock and shortfall even when no neighbor has stock."""
    conn = _setup_db()
    _add_active(conn, "vb", "mop", 1200, 60, "lucknow", 1)
    req = MatchRequest(buyer_id="b_lko", product="mop", qty_bags=100, buyer_district="lucknow")
    out = match_request(conn, req, CFG, now=T0 + timedelta(minutes=2))
    assert out.kind == "partial_cover"
    assert out.partial is not None
    assert out.partial.available_bags == 60
    assert out.partial.shortfall_bags == 40
    assert out.partial.nearest_cluster is None


def test_max_price_applies_to_nearest_cluster_fallback() -> None:
    """max_price also filters out dearer options in nearest-cluster fallback."""
    conn = _setup_db()
    _add_active(conn, "vk", "dap", 1500, 100, "kanpur", 1)
    _add_active(conn, "vp", "dap", 1300, 100, "prayagraj", 2)

    req = MatchRequest(buyer_id="b_agr", product="dap", qty_bags=50, buyer_district="agra", max_price=1350)
    out = match_request(conn, req, CFG, now=T0 + timedelta(minutes=3))
    assert out.kind == "nearest_cluster"
    assert out.nearest_cluster == "prayagraj"
    assert out.options[0].price_per_bag == 1300


def test_split_prefers_cheaper_two_vendor_over_costlier_three_vendor() -> None:
    """Split optimizer picks total cheapest combination across 2-3 vendor subsets."""
    conn = _setup_db()
    _add_active(conn, "va", "dap", 1300, 150, "barabanki", 1)
    _add_active(conn, "vb", "dap", 1310, 100, "lucknow", 2)
    _add_active(conn, "vc", "dap", 1400, 100, "sitapur", 3)

    req = MatchRequest(buyer_id="b_lko", product="dap", qty_bags=250, buyer_district="lucknow")
    plan = split_plan(conn, req, CFG, now=T0 + timedelta(minutes=5))
    assert plan is not None
    assert {leg.vendor_id: leg.bags for leg in plan.legs} == {"va": 150, "vb": 100}
    assert plan.total_amount == 150 * 1300 + 100 * 1310


def test_unknown_district_string_returns_need_location() -> None:
    """Unrecognized buyer district returns need_location safely."""
    conn = _setup_db()
    req = MatchRequest(buyer_id="b_lko", product="dap", qty_bags=50, buyer_district="mumbai")
    out = match_request(conn, req, CFG, now=T0)
    assert out.kind == "need_location"


@pytest.mark.parametrize("bad_qty", [0, -1])
def test_top_matches_and_split_reject_non_positive_qty(bad_qty: int) -> None:
    """Direct calls to top_matches and split_plan reject qty <= 0."""
    conn = _setup_db()
    req = MatchRequest(buyer_id="b_lko", product="dap", qty_bags=bad_qty, buyer_district="lucknow")
    with pytest.raises(ValueError):
        top_matches(conn, req, CFG, now=T0)
    with pytest.raises(ValueError):
        split_plan(conn, req, CFG, now=T0)

