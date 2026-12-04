"""Comprehensive audit compliance tests for vendor auth, concurrency, config rules, and matching (Phases 4-10)."""

from __future__ import annotations

import json
import shutil
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from gramik.board import (
    UnauthorizedVendorError,
    active_listings,
    apply_update,
    compute_outlier,
    confirm_deal,
    confirm_listing,
    create_pending_listing,
    expire_old_listings,
    remove_listing,
    validate_vendor_identity,
)
from gramik.chat import handle_message
from gramik.config import DEFAULT_CONFIG_DIR, load_config
from gramik.db import get_connection, init_db, upsert_user
from gramik.geo import distance_between_districts, nearest_clusters
from gramik.matcher import MatchRequest, match_request, split_plan

CFG = load_config()
T0 = datetime(2026, 6, 1, 8, 0, 0, tzinfo=timezone.utc)


def _setup_conn(db_path: Path | str = ":memory:") -> sqlite3.Connection:
    conn = get_connection(db_path)
    init_db(conn)
    users = [
        ("v1", "Ramesh Traders", "vendor", "barabanki", "lucknow", "hinglish"),
        ("v1_dup", "Ramesh Traders", "vendor", "sitapur", "lucknow", "hinglish"),
        ("v2", "Surya Agro", "vendor", "lucknow", "lucknow", "hinglish"),
        ("v3", "Awadh Krishi", "both", "unnao", "lucknow", "hinglish"),
        ("v4", "Hardoi Agro", "vendor", "hardoi", "lucknow", "hinglish"),
        ("b1", "Buyer One", "buyer", "lucknow", "lucknow", "hinglish"),
        ("b2", "Buyer Two", "buyer", "barabanki", "lucknow", "hinglish"),
    ]
    for uid, name, role, dist, clus, lang in users:
        upsert_user(conn, uid, name, role, dist, clus, lang, T0.isoformat())
    conn.commit()
    return conn


def test_vendor_identity_and_cross_vendor_tamper_guards() -> None:
    """Phase 4: Valid, missing, unknown, incorrect, duplicate-name, buyer-role, and cross-vendor guards."""
    conn = _setup_conn()
    r = create_pending_listing(conn, "v1", "dap", 1350, 100, "barabanki", CFG, now=T0)
    confirm_listing(conn, r.listing_id, now=T0)

    assert validate_vendor_identity(conn, "", action="listing").status == "missing_vendor"
    assert validate_vendor_identity(conn, "ghost_v", action="listing").status == "unknown_vendor"
    assert validate_vendor_identity(conn, "v1", action="listing", claimed_name="Fake Traders").status == "incorrect_vendor"
    assert validate_vendor_identity(conn, "b1", action="update").status == "unauthorized_role"

    # Duplicate display names ("Ramesh Traders") still validate cleanly and isolate by user_id.
    res_dup = validate_vendor_identity(conn, "v1_dup", action="listing", claimed_name="Ramesh Traders")
    assert res_dup.ok and res_dup.status == "valid_duplicate_name" and res_dup.duplicate_name_count == 2

    # Another vendor cannot update or remove v1's listing_id or modify v1's stock.
    with pytest.raises(UnauthorizedVendorError):
        apply_update(conn, "v1_dup", "dap", CFG, price_per_bag=999, target_listing_id=r.listing_id, now=T0)
    with pytest.raises(UnauthorizedVendorError):
        remove_listing(conn, "v2", "dap", now=T0, target_listing_id=r.listing_id)
    with pytest.raises(UnauthorizedVendorError):
        create_pending_listing(conn, "b1", "dap", 1350, 50, "lucknow", CFG, now=T0)

    assert active_listings(conn, "lucknow", "dap", now=T0)[0]["price_per_bag"] == 1350
    conn.close()


def test_idempotent_confirm_deal_prevents_double_deduction() -> None:
    """Phase 7: Repeating confirm_deal with the same idempotency_key returns original deal_id safely."""
    conn = _setup_conn()
    r = create_pending_listing(conn, "v1", "dap", 1350, 100, "barabanki", CFG, now=T0)
    confirm_listing(conn, r.listing_id, now=T0)

    d1 = confirm_deal(conn, "b1", [(r.listing_id, 40)], now=T0 + timedelta(minutes=1), idempotency_key="deal_req_42")
    d2 = confirm_deal(conn, "b1", [(r.listing_id, 40)], now=T0 + timedelta(minutes=1), idempotency_key="deal_req_42")
    assert d1 == d2
    stock = conn.execute("SELECT stock_bags FROM listings WHERE listing_id = ?", (r.listing_id,)).fetchone()["stock_bags"]
    assert stock == 60
    assert conn.execute("SELECT COUNT(*) AS c FROM deals").fetchone()["c"] == 1
    conn.close()


def test_multithreaded_concurrent_purchase_100_bags_two_80_bag_buyers(tmp_path: Path) -> None:
    """Phase 7: Two concurrent threads attempting 80 bags each from 100 bags -> exactly 1 succeeds, 20 remain."""
    db_file = tmp_path / "race.db"
    setup_conn = _setup_conn(db_file)
    r = create_pending_listing(setup_conn, "v1", "dap", 1350, 100, "barabanki", CFG, now=T0)
    confirm_listing(setup_conn, r.listing_id, now=T0)
    lid = r.listing_id
    setup_conn.close()

    def _attempt_buy(buyer_id: str) -> str:
        c = get_connection(db_file)
        try:
            confirm_deal(c, buyer_id, [(lid, 80)], now=T0 + timedelta(minutes=1))
            return "ok"
        except Exception as exc:
            return type(exc).__name__
        finally:
            c.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(_attempt_buy, ["b1", "b2"]))

    assert outcomes.count("ok") == 1
    assert outcomes.count("DealRematchError") == 1

    check = get_connection(db_file)
    row = check.execute("SELECT stock_bags FROM listings WHERE listing_id = ?", (lid,)).fetchone()
    assert row["stock_bags"] == 20
    check.close()


def test_cancelled_buy_does_not_deduct_stock_and_sold_out_excluded() -> None:
    """Phase 6: Cancelling at awaiting_buy_pick preserves stock; 0-stock listing becomes sold_out."""
    conn = _setup_conn()
    r = create_pending_listing(conn, "v1", "dap", 1350, 50, "barabanki", CFG, now=T0)
    confirm_listing(conn, r.listing_id, now=T0)

    handle_message(conn, "b1", "DAP 50 bag chahiye Lucknow", "cb1", CFG, now=T0 + timedelta(minutes=1))
    handle_message(conn, "b1", "nahi", "cb2", CFG, now=T0 + timedelta(minutes=2))
    assert active_listings(conn, "lucknow", "dap", now=T0 + timedelta(minutes=2))[0]["stock_bags"] == 50

    confirm_deal(conn, "b1", [(r.listing_id, 50)], now=T0 + timedelta(minutes=3))
    assert active_listings(conn, "lucknow", "dap", now=T0 + timedelta(minutes=4)) == []
    status = conn.execute("SELECT status FROM listings WHERE listing_id = ?", (r.listing_id,)).fetchone()["status"]
    assert status == "sold_out"
    conn.close()


def test_configurable_settings_override_expiry_outlier_and_split_limit(tmp_path: Path) -> None:
    """Phases 6, 8, 10: settings.json controls expiry hours, outlier threshold, and max_split_vendors."""
    cfg_dir = tmp_path / "cfg"
    shutil.copytree(DEFAULT_CONFIG_DIR, cfg_dir)
    settings = json.loads((cfg_dir / "settings.json").read_text(encoding="utf-8"))
    settings["listing_expiry_hours"] = 24
    settings["outlier_threshold"] = 0.10
    settings["max_split_vendors"] = 4
    (cfg_dir / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
    custom_cfg = load_config(cfg_dir)

    conn = _setup_conn()
    # Custom 24h expiry triggers at +24h instead of 72h.
    l_ids = []
    for vid, dist, price, stock in [
        ("v1", "barabanki", 1350, 100),
        ("v2", "lucknow", 1340, 100),
        ("v3", "unnao", 1330, 100),
        ("v4", "hardoi", 1360, 100),
    ]:
        res = create_pending_listing(conn, vid, "dap", price, stock, dist, custom_cfg, now=T0)
        confirm_listing(conn, res.listing_id, now=T0, cfg=custom_cfg)
        l_ids.append(res.listing_id)

    # 350 bags needs all 4 vendors -> succeeds when max_split_vendors=4, returns None when default 3.
    req = MatchRequest("b1", "dap", 350, "lucknow")
    plan4 = split_plan(conn, req, custom_cfg, now=T0 + timedelta(minutes=1))
    assert plan4 is not None and len(plan4.legs) == 4 and plan4.total_bags == 350
    assert split_plan(conn, req, CFG, now=T0 + timedelta(minutes=1)) is None

    # Outlier threshold 10%: median of [1330, 1340, 1360] = 1340; 1500 is +11.9% -> flagged under 10%, not under 20%.
    flagged_custom, _ = compute_outlier(conn, "dap", 1500, "lucknow", "v1", custom_cfg, now=T0)
    flagged_default, _ = compute_outlier(conn, "dap", 1500, "lucknow", "v1", CFG, now=T0)
    assert flagged_custom is True and flagged_default is False

    # 24h custom expiry:
    assert expire_old_listings(conn, now=T0 + timedelta(hours=24)) == l_ids
    conn.close()


def test_cluster_nearest_lists_match_haversine_distances() -> None:
    """Phase 9: clusters.json nearest hub list matches geo.nearest_clusters and distance is symmetric."""
    assert len(CFG.clusters) == 8
    assert len(CFG.locations) == 25
    for key, spec in CFG.clusters.items():
        assert tuple(nearest_clusters(key, CFG)[:3]) == spec.nearest
    assert distance_between_districts("lucknow", "kanpur", CFG) == pytest.approx(
        distance_between_districts("kanpur", "lucknow", CFG)
    )


def test_matching_worked_numerical_formula_and_tiebreak() -> None:
    """Phase 8: Verify exact linear 50/30/20 score calculation and deterministic tie-breaking."""
    conn = _setup_conn()
    # Two vendors in Lucknow cluster for b1 (lucknow):
    # v2 in lucknow (0 km) at 1400 (100 bags)
    # v1 in barabanki (~25.4 km) at 1300 (100 bags)
    r1 = create_pending_listing(conn, "v1", "dap", 1300, 100, "barabanki", CFG, now=T0)
    confirm_listing(conn, r1.listing_id, now=T0)
    r2 = create_pending_listing(conn, "v2", "dap", 1400, 100, "lucknow", CFG, now=T0)
    confirm_listing(conn, r2.listing_id, now=T0)

    out = match_request(conn, MatchRequest("b1", "dap", 50, "lucknow"), CFG, now=T0 + timedelta(minutes=1))
    assert out.kind == "top_matches"
    # Cheapest barabanki gets price_score=1.0, dist_score=0.0, stock_score=1.0 -> 0.50 + 0.0 + 0.20 = 0.70
    # Lucknow dearer gets price_score=0.0, dist_score=1.0, stock_score=1.0 -> 0.0 + 0.30 + 0.20 = 0.50
    assert out.options[0].vendor_id == "v1" and out.options[0].score == pytest.approx(0.7, abs=1e-6)
    assert out.options[1].vendor_id == "v2" and out.options[1].score == pytest.approx(0.5, abs=1e-6)
    conn.close()


def test_chat_vendor_authorization_cannot_be_bypassed_end_to_end() -> None:
    """E2E chat.handle_message: unknown users get buyer-only role, never vendor privileges; confirm re-checks auth."""
    conn = _setup_conn()

    # Seed an active listing owned by v1 (barabanki) and v1_dup (sitapur, same display name 'Ramesh Traders').
    r1 = create_pending_listing(conn, "v1", "dap", 1350, 100, "barabanki", CFG, now=T0)
    confirm_listing(conn, r1.listing_id, now=T0)
    r_dup = create_pending_listing(conn, "v1_dup", "dap", 1400, 90, "sitapur", CFG, now=T0)
    confirm_listing(conn, r_dup.listing_id, now=T0)

    # 1. Unknown caller cannot create listing, update, or remove.
    rep_unk_list = handle_message(conn, "ghost_user", "DAP 1350 me 50 bag hai Lucknow", "m1", CFG, now=T0)
    assert "vendor" in rep_unk_list[0][1].lower() or "registered" in rep_unk_list[0][1].lower()
    row_ghost = conn.execute("SELECT role FROM users WHERE user_id = 'ghost_user'").fetchone()
    assert row_ghost is None  # not auto-provisioned with vendor/both role on vendor action

    rep_unk_upd = handle_message(conn, "ghost_user", "DAP ab 1200 kar do", "m2", CFG, now=T0)
    assert "vendor" in rep_unk_upd[0][1].lower() or "registered" in rep_unk_upd[0][1].lower()
    rep_unk_rem = handle_message(conn, "ghost_user", "DAP hata do", "m3", CFG, now=T0)
    assert "vendor" in rep_unk_rem[0][1].lower() or "registered" in rep_unk_rem[0][1].lower()

    # When unknown caller sends a buyer/general message, auto-provisioning assigns ONLY role='buyer'.
    handle_message(conn, "ghost_user", "DAP ka rate kya hai Lucknow", "m4", CFG, now=T0)
    row_ghost = conn.execute("SELECT role FROM users WHERE user_id = 'ghost_user'").fetchone()
    assert row_ghost is not None and row_ghost[0] == "buyer"

    # 2. Buyer-only user (b1 and newly auto-created ghost_user) is blocked from listing/update/remove.
    for uid, idx in [("b1", "a"), ("ghost_user", "b")]:
        r_l = handle_message(conn, uid, "Urea 270 me 50 bag hai Lucknow", f"bl_{idx}", CFG, now=T0)
        r_u = handle_message(conn, uid, "DAP ab 1200 kar do", f"bu_{idx}", CFG, now=T0)
        r_r = handle_message(conn, uid, "DAP band hai", f"br_{idx}", CFG, now=T0)
        assert "vendor" in r_l[0][1].lower()
        assert "vendor" in r_u[0][1].lower()
        assert "vendor" in r_r[0][1].lower()

    # 3. Duplicate vendor display name isolation + cross-vendor tamper protection.
    # v2 has no DAP listing -> update/remove does not modify v1's or v1_dup's listing.
    handle_message(conn, "v2", "DAP ab 1111 kar do", "xv1", CFG, now=T0)
    assert tuple(conn.execute("SELECT price_per_bag, stock_bags FROM listings WHERE listing_id = ?", (r1.listing_id,)).fetchone()) == (1350, 100)
    assert tuple(conn.execute("SELECT price_per_bag, stock_bags FROM listings WHERE listing_id = ?", (r_dup.listing_id,)).fetchone()) == (1400, 90)

    # v1 updating own DAP modifies ONLY r1, leaving v1_dup's listing untouched.
    handle_message(conn, "v1", "DAP ab 1360 kar do", "v1u1", CFG, now=T0)
    handle_message(conn, "v1", "haan", "v1u2", CFG, now=T0)
    assert conn.execute("SELECT price_per_bag FROM listings WHERE listing_id = ?", (r1.listing_id,)).fetchone()[0] == 1360
    assert conn.execute("SELECT price_per_bag FROM listings WHERE listing_id = ?", (r_dup.listing_id,)).fetchone()[0] == 1400

    # 4. Confirmation-stage re-check: demote v2 to 'buyer' after pending listing prompt, before 'haan'.
    rep_v2 = handle_message(conn, "v2", "Urea 270 me 60 bag hai Lucknow", "c1", CFG, now=T0)
    assert "confirm" in rep_v2[0][1].lower() or "haan" in rep_v2[0][1].lower()
    conn.execute("UPDATE users SET role = 'buyer' WHERE user_id = 'v2'")
    conn.commit()
    rep_demoted = handle_message(conn, "v2", "haan", "c2", CFG, now=T0)
    assert "vendor" in rep_demoted[0][1].lower()
    assert conn.execute("SELECT COUNT(*) FROM listings WHERE vendor_id = 'v2' AND status = 'active'").fetchone()[0] == 0
    conn.close()


def test_chat_fractional_quantity_preserved_until_clarified() -> None:
    """Fractional bags (direct or kg/qtl conversion) prompt clarification without silent truncation on update/list/buy."""
    conn = _setup_conn()
    r = create_pending_listing(conn, "v1", "dap", 1350, 100, "barabanki", CFG, now=T0)
    confirm_listing(conn, r.listing_id, now=T0)

    # Update with direct 2.5 bags must NOT truncate to 2.
    rep1 = handle_message(conn, "v1", "DAP stock 2.5 bag ho gaya", "fu1", CFG, now=T0)
    assert ("poore bags" in rep1[0][1].lower() or "whole bags" in rep1[0][1].lower())
    assert "2 (100kg)" in rep1[0][1] and "3 (150kg)" in rep1[0][1]
    assert tuple(conn.execute("SELECT price_per_bag, stock_bags FROM listings WHERE listing_id = ?", (r.listing_id,)).fetchone()) == (1350, 100)

    # Re-sending another fractional value is rejected without truncating and preserves DB state.
    rep2 = handle_message(conn, "v1", "2.5", "fu2", CFG, now=T0)
    assert "kitne bag" in rep2[0][1].lower() or "how many bags" in rep2[0][1].lower() or "whole" in rep2[0][1].lower()
    assert conn.execute("SELECT stock_bags FROM listings WHERE listing_id = ?", (r.listing_id,)).fetchone()[0] == 100

    # Valid whole integer updates via pending confirmation -> 'haan' commits 3 bags.
    rep3 = handle_message(conn, "v1", "3", "fu3", CFG, now=T0)
    assert "3" in rep3[0][1]
    handle_message(conn, "v1", "haan", "fu4", CFG, now=T0)
    assert conn.execute("SELECT stock_bags FROM listings WHERE listing_id = ?", (r.listing_id,)).fetchone()[0] == 3

    # Update with 420 kg DAP (420 / 50 = 8.4 bags) triggers fractional clarification without truncating to 8.
    rep4 = handle_message(conn, "v1", "DAP stock 420 kg ho gaya", "fu5", CFG, now=T0)
    assert "8 (400kg)" in rep4[0][1] and "9 (450kg)" in rep4[0][1]
    assert conn.execute("SELECT stock_bags FROM listings WHERE listing_id = ?", (r.listing_id,)).fetchone()[0] == 3
    handle_message(conn, "v1", "nahi", "fu6", CFG, now=T0)

    # Buy request with 420 kg DAP (8.4 bags) asks for whole bags before matching.
    rep_buy = handle_message(conn, "b1", "420 kg DAP chahiye Lucknow", "fb1", CFG, now=T0)
    assert "8 (400kg)" in rep_buy[0][1] and "9 (450kg)" in rep_buy[0][1]
    conn.close()


def test_chat_multi_product_buy_two_three_four_and_mixed_no_stock() -> None:
    """Multi-product buy messages evaluate all items independently and confirm sequentially with atomic stock deduction."""
    conn = _setup_conn()
    for prod, price, stock, vid, dist in [
        ("dap", 1350, 100, "v2", "lucknow"),
        ("urea", 270, 120, "v2", "lucknow"),
        ("mop", 1600, 80, "v1", "barabanki"),
    ]:
        res = create_pending_listing(conn, vid, prod, price, stock, dist, CFG, now=T0)
        confirm_listing(conn, res.listing_id, now=T0)

    # 3-product buy (all 3 have active stock -> sequential confirmation prompts).
    rep3 = handle_message(conn, "b1", "Need 20 bags DAP, 30 bags Urea and 10 bags MOP in Lucknow", "mp3_1", CFG, now=T0)
    assert len(rep3) == 1
    assert "1/3" in rep3[0][1] and "DAP" in rep3[0][1]

    # Confirm item 1 (DAP) -> deducts 20 DAP, automatically prompts item 2 (Urea).
    rep3_c1 = handle_message(conn, "b1", "1", "mp3_2", CFG, now=T0)
    assert "Deal" in rep3_c1[0][1] and "DAP" in rep3_c1[0][1]
    assert any("2/3" in txt and "Urea" in txt for _, txt in rep3_c1)

    # Confirm item 2 (Urea) -> deducts 30 Urea, automatically prompts item 3 (MOP).
    rep3_c2 = handle_message(conn, "b1", "1", "mp3_3", CFG, now=T0)
    assert any("3/3" in txt and "MOP" in txt for _, txt in rep3_c2)

    # Confirm item 3 (MOP) -> completes all 3 deals.
    rep3_c3 = handle_message(conn, "b1", "1", "mp3_4", CFG, now=T0)
    assert "Deal" in rep3_c3[0][1] and "MOP" in rep3_c3[0][1]

    assert conn.execute("SELECT stock_bags FROM listings WHERE product = 'dap' AND vendor_id = 'v2'").fetchone()[0] == 80
    assert conn.execute("SELECT stock_bags FROM listings WHERE product = 'urea' AND vendor_id = 'v2'").fetchone()[0] == 90
    assert conn.execute("SELECT stock_bags FROM listings WHERE product = 'mop' AND vendor_id = 'v1'").fetchone()[0] == 70

    # 4-product buy where SSP has NO stock -> DAP, Urea, MOP confirmed sequentially and SSP reported unavailable separately.
    rep4 = handle_message(
        conn,
        "b2",
        "Need 10 bags DAP, 10 bags Urea, 10 bags MOP and 10 bags SSP in Lucknow",
        "mp4_1",
        CFG,
        now=T0,
    )
    joined4 = "\n".join(txt for _, txt in rep4)
    assert "SSP" in joined4 and "no" in joined4.lower()
    assert "1/3" in joined4 and "DAP" in joined4
    conn.close()


def test_nearest_cluster_within_cluster_split_fallback_no_auto_confirm() -> None:
    """Agra buyer with 0 local stock falls back to Kanpur within-cluster split, shows distance, waits for confirm."""
    conn = _setup_conn()
    upsert_user(conn, "kv1", "Kanpur One", "vendor", "kanpur", "kanpur", "en", T0.isoformat())
    upsert_user(conn, "kv2", "Kanpur Two", "vendor", "kanpur", "kanpur", "en", T0.isoformat())
    upsert_user(conn, "ab1", "Agra Buyer", "buyer", "agra", "agra", "en", T0.isoformat())
    for vid, price, stock in [("kv1", 1320, 80), ("kv2", 1350, 80)]:
        res = create_pending_listing(conn, vid, "dap", price, stock, "kanpur", CFG, now=T0)
        confirm_listing(conn, res.listing_id, now=T0)

    rep = handle_message(conn, "ab1", "Need 150 bags DAP in Agra", "nc1", CFG, now=T0)
    msg = rep[0][1]
    assert "kanpur" in msg.lower()
    assert "split" in msg.lower()
    assert "km" in msg.lower()
    assert conn.execute("SELECT COUNT(*) FROM deals").fetchone()[0] == 0

    rep_ok = handle_message(conn, "ab1", "split theek hai", "nc2", CFG, now=T0)
    assert "Deal" in rep_ok[0][1]
    assert conn.execute("SELECT SUM(total_bags) FROM deals").fetchone()[0] == 150
    conn.close()


def test_unsupported_district_and_parser_generalization_guards() -> None:
    """Unsupported city asks clarification (no profile_dist fallback); negated buy / 'Mandi band' / comma specs work."""
    from gramik.parser import parse_message

    conn = _setup_conn()
    res = create_pending_listing(conn, "v2", "dap", 1350, 100, "lucknow", CFG, now=T0)
    confirm_listing(conn, res.listing_id, now=T0)

    # Buyer b1 lives in lucknow, but asks for Aligarh (out of 25 configured districts) -> must NOT match lucknow!
    rep = handle_message(conn, "b1", "Need 50 bags DAP in Aligarh", "uc1", CFG, now=T0)
    assert "deal" not in rep[0][1].lower() and ("district" in rep[0][1].lower() or "city" in rep[0][1].lower() or "mandi" in rep[0][1].lower())

    p_neg = parse_message("DAP chahiye nahi, sirf bhav batao", CFG)
    assert p_neg.intent == "price_check" and p_neg.items[0].product == "dap"

    p_band = parse_message("Mandi band hai aaj?", CFG)
    assert p_band.intent == "unknown"

    p_comma = parse_message("Selling Urea at 600 per quintal, 450 kg ready in Gonda", CFG)
    assert p_comma.intent == "listing" and len(p_comma.items) == 1
    assert p_comma.items[0].product == "urea" and p_comma.items[0].price_per_bag == 270 and p_comma.items[0].qty_bags == 10
    assert p_comma.items[0].location == "gonda"

    p_rng = parse_message("DAP 1350 ya 1400 me 20 bag hai Lucknow", CFG)
    assert p_rng.intent == "listing" and p_rng.items[0].price_per_bag == 1350 and "approximate" in p_rng.notes
    conn.close()


def test_hinglish_natural_updates_transposition_and_outlier_validation() -> None:
    """E2E Surya Agro update bugfix: Hinglish phrasing, single/multi target, DPA transposition, 3000 outlier, cancel."""
    from gramik.parser import FUZZY_THRESHOLD, find_products, parse_message

    assert FUZZY_THRESHOLD == 80
    assert find_products("DPA bag ka", CFG)[0] == ["dap"]
    p_missing = parse_message("mujhe mere bag ka price change krna hai", CFG)
    assert p_missing.intent == "update" and p_missing.language == "hinglish" and "unknown_product" not in p_missing.notes
    p_unsup = parse_message("zinc ka price 3000 krna hai", CFG)
    assert "unknown_product" in p_unsup.notes

    conn = _setup_conn()
    # Seed 3 cluster peers in lucknow cluster so compute_outlier triggers on extreme rates.
    for vid, dist, p_val in [("v1", "barabanki", 1330), ("v3", "unnao", 1350), ("v4", "hardoi", 1360)]:
        peer = create_pending_listing(conn, vid, "dap", p_val, 80, dist, CFG, now=T0)
        confirm_listing(conn, peer.listing_id, now=T0)

    # Surya Agro (v2) has 1 active DAP listing at Rs 1330, 75 bags in Lucknow.
    surya = create_pending_listing(conn, "v2", "dap", 1330, 75, "lucknow", CFG, now=T0)
    confirm_listing(conn, surya.listing_id, now=T0)

    # 1. Request price change with no number -> proposes DAP, asks new price, blocks empty 'haan'.
    r1 = handle_message(conn, "v2", "mujhe mere bag ka price change krna hai", "hu1", CFG, now=T0)
    assert "dap" in r1[0][1].lower() and "1330" in r1[0][1]
    assert "confirm? yes / no" not in r1[0][1].lower() and "sahi hai?" not in r1[0][1].lower()

    r_no_noop = handle_message(conn, "v2", "haan", "hu2", CFG, now=T0)
    assert "live" not in r_no_noop[0][1].lower() and "update ho gaya" not in r_no_noop[0][1].lower()
    assert conn.execute("SELECT price_per_bag FROM listings WHERE listing_id = ?", (surya.listing_id,)).fetchone()[0] == 1330

    # Follow-up "DPA bag ka" preserves context, "1400 krdo" shows readback, "haan" commits keeping 75 bags.
    r_prod = handle_message(conn, "v2", "DPA bag ka", "hu3", CFG, now=T0)
    assert "dap" in r_prod[0][1].lower() and "rate" in r_prod[0][1].lower()
    r_p1400 = handle_message(conn, "v2", "1400 krdo", "hu4", CFG, now=T0)
    assert "1400" in r_p1400[0][1] and "75" in r_p1400[0][1]
    r_ok = handle_message(conn, "v2", "haan", "hu5", CFG, now=T0)
    assert "1400" in r_ok[0][1] and "75" in r_ok[0][1]
    assert tuple(conn.execute("SELECT price_per_bag, stock_bags FROM listings WHERE listing_id = ?", (surya.listing_id,)).fetchone()) == (1400, 75)

    # 2. Multi-turn cancellation leaves DB untouched.
    handle_message(conn, "v2", "mujhe mere bag ka price change krna hai", "hu6", CFG, now=T0)
    r_cancel = handle_message(conn, "v2", "nahi", "hu7", CFG, now=T0)
    assert "cancel" in r_cancel[0][1].lower()
    assert tuple(conn.execute("SELECT price_per_bag, stock_bags FROM listings WHERE listing_id = ?", (surya.listing_id,)).fetchone()) == (1400, 75)

    # 3. Direct extreme price Rs 3000 via both Hinglish forms triggers >20% median outlier gate & updates cleanly.
    r_3k_direct = handle_message(conn, "v2", "DAP ka price 3000 krdo", "hu8", CFG, now=T0)
    assert "3000" in r_3k_direct[0][1] and ("alag" in r_3k_direct[0][1].lower() or "median" in r_3k_direct[0][1].lower())
    handle_message(conn, "v2", "nahi", "hu9", CFG, now=T0)
    r_fix = handle_message(conn, "v2", "price 1420", "hu10", CFG, now=T0)
    assert "1420" in r_fix[0][1]
    handle_message(conn, "v2", "haan", "hu11", CFG, now=T0)
    assert conn.execute("SELECT price_per_bag FROM listings WHERE listing_id = ?", (surya.listing_id,)).fetchone()[0] == 1420

    r_3k_single = handle_message(conn, "v2", "mujhe mere bag ka price 3000 krna hai", "hu12", CFG, now=T0)
    assert "3000" in r_3k_single[0][1] and "median" in r_3k_single[0][1].lower()
    handle_message(conn, "v2", "haan", "hu13", CFG, now=T0)
    assert tuple(conn.execute("SELECT price_per_bag, stock_bags, flagged FROM listings WHERE listing_id = ?", (surya.listing_id,)).fetchone()) == (3000, 75, 1)

    # 4. Multiple active listings (DAP + Urea): asks which product, then 'DPA bag ka' carries Rs 3000 to outlier gate.
    urea = create_pending_listing(conn, "v2", "urea", 270, 100, "lucknow", CFG, now=T0)
    confirm_listing(conn, urea.listing_id, now=T0)
    r_multi = handle_message(conn, "v2", "mujhe mere bag ka price 3000 krna hai", "hu14", CFG, now=T0)
    assert "dap" in r_multi[0][1].lower() and "urea" in r_multi[0][1].lower()
    r_pick_dpa = handle_message(conn, "v2", "DPA bag ka", "hu15", CFG, now=T0)
    assert "dap" in r_pick_dpa[0][1].lower() and "3000" in r_pick_dpa[0][1]
    handle_message(conn, "v2", "nahi", "hu16", CFG, now=T0)
    handle_message(conn, "v2", "nahi", "hu17", CFG, now=T0)
    conn.close()
