"""Scripted end-to-end chat flow and template line-limit tests (Phase 7)."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from gramik.board import active_listings, confirm_listing, create_pending_listing
from gramik.chat import emit_48h_reminders, get_pending_notices, handle_message
from gramik.config import load_config
from gramik.db import get_connection, init_db, upsert_user
from gramik.suggest import suggest_price_hint
from gramik.templates import render

CFG = load_config()
T0 = datetime(2026, 6, 1, 8, 0, 0, tzinfo=timezone.utc)


def _setup_db() -> sqlite3.Connection:
    """Create an initialized DB with vendors and buyers across clusters."""
    conn = get_connection(":memory:")
    init_db(conn)
    users = [
        ("va", "Vendor A", "vendor", "barabanki", "lucknow", "hinglish"),
        ("vb", "Vendor B", "vendor", "lucknow", "lucknow", "hinglish"),
        ("vc", "Vendor C", "vendor", "sitapur", "lucknow", "hi"),
        ("vd", "Vendor D", "both", "lucknow", "lucknow", "en"),
        ("vk", "Kanpur Vendor", "vendor", "kanpur", "kanpur", "hinglish"),
        ("b1", "Buyer One", "buyer", "lucknow", "lucknow", "hinglish"),
        ("b_agr", "Agra User", "both", "agra", "agra", "en"),
    ]
    for uid, name, role, dist, clus, lang in users:
        upsert_user(conn, uid, name, role, dist, clus, lang, T0.isoformat())
    conn.commit()
    return conn


def _seed_listing(conn: sqlite3.Connection, vid: str, prod: str, price: int, stock: int, dist: str) -> int:
    """Seed an active listing directly for buy/outlier scenarios."""
    res = create_pending_listing(conn, vid, prod, price, stock, dist, CFG, now=T0)
    confirm_listing(conn, res.listing_id, now=T0)
    return res.listing_id


def test_happy_listing_flow() -> None:
    """Listing -> read-back -> haan -> live on board (DAP 1 bag = 50kg)."""
    conn = _setup_db()
    r1 = handle_message(conn, "va", "DAP 1350 me 200 bag hai, Barabanki", "m1", CFG, now=T0)
    assert len(r1) == 1
    assert "1350" in r1[0][1] and "200" in r1[0][1] and "Sahi hai" in r1[0][1]

    r2 = handle_message(conn, "va", "haan", "m2", CFG, now=T0 + timedelta(minutes=1))
    assert "live" in r2[0][1].lower()
    board = active_listings(conn, "lucknow", "dap", now=T0 + timedelta(minutes=2))
    assert len(board) == 1 and board[0]["price_per_bag"] == 1350 and board[0]["stock_bags"] == 200


def test_listing_nahi_correction_flow() -> None:
    """E7.4: Listing -> nahi -> 'price 1340' -> new read-back -> haan -> live at 1340."""
    conn = _setup_db()
    handle_message(conn, "va", "DAP 1350 me 200 bag hai, Barabanki", "m1", CFG, now=T0)
    r_no = handle_message(conn, "va", "nahi", "m2", CFG, now=T0 + timedelta(minutes=1))
    assert "price / qty / product / location" in r_no[0][1]

    r_fix = handle_message(conn, "va", "price 1340", "m3", CFG, now=T0 + timedelta(minutes=2))
    assert "1340" in r_fix[0][1] and "Sahi hai" in r_fix[0][1]

    r_ok = handle_message(conn, "va", "haan", "m4", CFG, now=T0 + timedelta(minutes=3))
    assert "1340" in r_ok[0][1]
    assert active_listings(conn, "lucknow", "dap", now=T0 + timedelta(minutes=4))[0]["price_per_bag"] == 1340


def test_outlier_listing_rejected_then_corrected_and_accepted() -> None:
    """E7.8: Outlier 135 -> pakka? -> nahi -> 1350 -> read-back -> haan; and haan keeps outlier."""
    conn = _setup_db()
    _seed_listing(conn, "va", "dap", 1350, 100, "barabanki")
    _seed_listing(conn, "vb", "dap", 1330, 100, "lucknow")
    _seed_listing(conn, "vc", "dap", 1340, 100, "sitapur")

    r1 = handle_message(conn, "vd", "DAP 135 me 50 bag hai Lucknow", "m1", CFG, now=T0 + timedelta(minutes=1))
    assert "confirm" in r1[0][1].lower() or "pakka" in r1[0][1].lower()

    r2 = handle_message(conn, "vd", "no", "m2", CFG, now=T0 + timedelta(minutes=2))
    assert "price" in r2[0][1].lower()

    r3 = handle_message(conn, "vd", "1350", "m3", CFG, now=T0 + timedelta(minutes=3))
    assert "1350" in r3[0][1]
    r4 = handle_message(conn, "vd", "yes", "m4", CFG, now=T0 + timedelta(minutes=4))
    assert "live" in r4[0][1].lower()


def test_outlier_haan_keeps_flagged_listing() -> None:
    """E7.8: Replying haan to outlier warning activates the flagged listing."""
    conn = _setup_db()
    _seed_listing(conn, "va", "dap", 1350, 100, "barabanki")
    _seed_listing(conn, "vb", "dap", 1330, 100, "lucknow")
    _seed_listing(conn, "vc", "dap", 1340, 100, "sitapur")

    handle_message(conn, "vd", "DAP 1700 me 50 bag hai Lucknow", "m1", CFG, now=T0 + timedelta(minutes=1))
    r2 = handle_message(conn, "vd", "yes", "m2", CFG, now=T0 + timedelta(minutes=2))
    assert "live" in r2[0][1].lower()
    rows = active_listings(conn, "lucknow", "dap", now=T0 + timedelta(minutes=3))
    assert any(r["vendor_id"] == "vd" and r["flagged"] == 1 for r in rows)


def test_missing_price_and_two_missing_fields_asked_one_at_a_time() -> None:
    """E7.5 & E7.6: Missing fields ask one question at a time; non-numeric retries once then cancels."""
    conn = _setup_db()
    r1 = handle_message(conn, "va", "DAP hai, Barabanki", "m1", CFG, now=T0)
    assert "rate" in r1[0][1].lower() and "kitne bag" not in r1[0][1].lower()

    # Non-numeric answer repeats once.
    r_bad1 = handle_message(conn, "va", "kya pata", "m2", CFG, now=T0 + timedelta(minutes=1))
    assert "rate" in r_bad1[0][1].lower()

    # Valid price moves to missing qty next.
    r_p = handle_message(conn, "va", "1350", "m3", CFG, now=T0 + timedelta(minutes=2))
    assert "kitne bag" in r_p[0][1].lower()

    r_q = handle_message(conn, "va", "200", "m4", CFG, now=T0 + timedelta(minutes=3))
    assert "1350" in r_q[0][1] and "200" in r_q[0][1] and "Sahi hai" in r_q[0][1]


def test_missing_field_cancels_after_second_non_numeric() -> None:
    """E7.5: Two consecutive non-numeric answers cancel politely."""
    conn = _setup_db()
    handle_message(conn, "va", "DAP 200 bag hai Barabanki", "m1", CFG, now=T0)
    handle_message(conn, "va", "abc", "m2", CFG, now=T0 + timedelta(minutes=1))
    r3 = handle_message(conn, "va", "xyz", "m3", CFG, now=T0 + timedelta(minutes=2))
    assert "cancel" in r3[0][1].lower()


def test_two_product_listing_combined_readback_and_one_confirm() -> None:
    """Two-product listing confirms both items with a single haan."""
    conn = _setup_db()
    r1 = handle_message(conn, "vb", "DAP 1350 me 200 bag aur urea 265 me 150 bag hai, Lucknow", "m1", CFG, now=T0)
    assert "DAP" in r1[0][1] and "Urea" in r1[0][1]
    r2 = handle_message(conn, "vb", "haan", "m2", CFG, now=T0 + timedelta(minutes=1))
    assert "live" in r2[0][1].lower()
    assert len(active_listings(conn, "lucknow", "dap", now=T0 + timedelta(minutes=2))) == 1
    assert len(active_listings(conn, "lucknow", "urea", now=T0 + timedelta(minutes=2))) == 1


def test_two_product_with_one_unknown_product_proceeds_with_known() -> None:
    """E7.7: Known product proceeds to read-back while noting unsupported product."""
    conn = _setup_db()
    r1 = handle_message(conn, "vb", "DAP 1350 me 200 bag hai aur bhusa 300 me 50 bag, Lucknow", "m1", CFG, now=T0)
    assert "DAP" in r1[0][1]
    assert "supported" in r1[0][1].lower()
    handle_message(conn, "vb", "haan", "m2", CFG, now=T0 + timedelta(minutes=1))
    assert len(active_listings(conn, "lucknow", "dap", now=T0 + timedelta(minutes=2))) == 1


def test_update_price_only_merges_and_preserves_stock() -> None:
    """E7.9: Price-only update merges stock, reads back, and keeps stock unchanged."""
    conn = _setup_db()
    _seed_listing(conn, "va", "dap", 1350, 200, "barabanki")
    r1 = handle_message(conn, "va", "ab 1340 kar do", "m1", CFG, now=T0 + timedelta(minutes=1))
    assert "1340" in r1[0][1] and "200" in r1[0][1] and "Sahi hai" in r1[0][1]
    handle_message(conn, "va", "haan", "m2", CFG, now=T0 + timedelta(minutes=2))
    row = active_listings(conn, "lucknow", "dap", now=T0 + timedelta(minutes=3))[0]
    assert row["price_per_bag"] == 1340 and row["stock_bags"] == 200


def test_remove_with_two_listings_asks_which_and_removes() -> None:
    """Vendor with DAP and Urea -> 'hata do' asks which -> 'DAP' removes only DAP."""
    conn = _setup_db()
    _seed_listing(conn, "va", "dap", 1350, 200, "barabanki")
    _seed_listing(conn, "va", "urea", 270, 100, "barabanki")

    r1 = handle_message(conn, "va", "hata do", "m1", CFG, now=T0 + timedelta(minutes=1))
    assert "DAP" in r1[0][1] and "Urea" in r1[0][1]
    r2 = handle_message(conn, "va", "DAP", "m2", CFG, now=T0 + timedelta(minutes=2))
    assert "hata" in r2[0][1].lower()
    assert active_listings(conn, "lucknow", "dap", now=T0 + timedelta(minutes=3)) == []
    assert len(active_listings(conn, "lucknow", "urea", now=T0 + timedelta(minutes=3))) == 1


def test_remove_with_no_active_listing_friendly() -> None:
    """E7.10: Remove when vendor has no active listing returns friendly reply."""
    conn = _setup_db()
    r = handle_message(conn, "va", "hata do", "m1", CFG, now=T0)
    assert "active listing nahi" in r[0][1].lower()


def test_buy_single_option_pick_confirms_deal_and_notifies_vendor() -> None:
    """Buy 250 urea -> pick '1' -> deal confirmed, vendor notified, stock reduced."""
    conn = _setup_db()
    _seed_listing(conn, "vc", "urea", 270, 500, "sitapur")

    r1 = handle_message(conn, "b1", "urea 250 bag chahiye Lucknow", "m1", CFG, now=T0 + timedelta(minutes=1))
    assert "Vendor C" not in r1[0][1]  # Vendor identity hidden before deal confirmation.
    assert "(1)" in r1[0][1]

    r2 = handle_message(conn, "b1", "1", "m2", CFG, now=T0 + timedelta(minutes=2))
    assert len(r2) == 2
    assert r2[0][0] == "b1" and "Vendor C" in r2[0][1]
    assert r2[1][0] == "vc" and "250" in r2[1][1]
    assert active_listings(conn, "lucknow", "urea", now=T0 + timedelta(minutes=3))[0]["stock_bags"] == 250
    assert len(get_pending_notices(conn, "vc")) == 1


def test_buy_split_plan_pick_notifies_both_vendors() -> None:
    """Brief split: buy 250 DAP -> split plan -> 'split theek hai' -> both vendors notified."""
    conn = _setup_db()
    _seed_listing(conn, "va", "dap", 1350, 200, "barabanki")
    _seed_listing(conn, "vb", "dap", 1330, 80, "lucknow")

    r1 = handle_message(conn, "b1", "DAP 250 bag chahiye Lucknow", "m1", CFG, now=T0 + timedelta(minutes=1))
    assert "335900" in r1[0][1]
    assert "Vendor A" not in r1[0][1] and "Vendor B" not in r1[0][1]

    r2 = handle_message(conn, "b1", "split theek hai", "m2", CFG, now=T0 + timedelta(minutes=2))
    assert len(r2) == 3
    recipients = {uid for uid, _ in r2}
    assert recipients == {"b1", "va", "vb"}
    assert active_listings(conn, "lucknow", "dap", now=T0 + timedelta(minutes=3))[0]["stock_bags"] == 30


def test_buy_in_empty_cluster_names_nearest_cluster() -> None:
    """E7.22: Empty Agra cluster points to nearest cluster, excluding buyer's own listing."""
    conn = _setup_db()
    _seed_listing(conn, "vk", "dap", 1360, 100, "kanpur")
    # Also seed a listing by b_agr in kanpur? Verify buyer's own listing wouldn't appear:
    _seed_listing(conn, "b_agr", "urea", 270, 100, "kanpur")

    r1 = handle_message(conn, "b_agr", "Need 50 bags DAP in Agra", "m1", CFG, now=T0 + timedelta(minutes=1))
    assert "Kanpur cluster" in r1[0][1]

    r_own = handle_message(conn, "b_agr", "Need 50 bags Urea in Agra", "m2", CFG, now=T0 + timedelta(minutes=2))
    assert "Kanpur" not in r_own[0][1]


def test_invalid_pick_repeats_and_stale_pick_rematches() -> None:
    """E7.11 & E7.12: Invalid pick '5' repeats options; pick after 11 min re-runs match."""
    conn = _setup_db()
    _seed_listing(conn, "va", "dap", 1350, 200, "barabanki")

    handle_message(conn, "b1", "DAP 100 bag chahiye Lucknow", "m1", CFG, now=T0 + timedelta(minutes=1))
    r_bad = handle_message(conn, "b1", "5", "m2", CFG, now=T0 + timedelta(minutes=2))
    assert "(1)" in r_bad[0][1]

    # After 11 minutes, pick re-runs the match and shows fresh options instead of booking stale data.
    r_stale = handle_message(conn, "b1", "1", "m3", CFG, now=T0 + timedelta(minutes=12))
    assert "(1)" in r_stale[0][1]
    assert active_listings(conn, "lucknow", "dap", now=T0 + timedelta(minutes=12))[0]["stock_bags"] == 200


def test_pick_after_stock_changed_rematches() -> None:
    """E7.13: If picked vendor sells out first, buyer pick triggers sold_out_rematch."""
    conn = _setup_db()
    _seed_listing(conn, "vb", "dap", 1330, 100, "lucknow")
    _seed_listing(conn, "va", "dap", 1350, 200, "barabanki")

    handle_message(conn, "b1", "DAP 100 bag chahiye Lucknow", "m1", CFG, now=T0 + timedelta(minutes=1))
    # Buyer b_agr buys vb's 100 bags first.
    handle_message(conn, "b_agr", "Need 100 bags DAP in Lucknow", "m2", CFG, now=T0 + timedelta(minutes=2))
    handle_message(conn, "b_agr", "1", "m3", CFG, now=T0 + timedelta(minutes=3))

    r_rematch = handle_message(conn, "b1", "1", "m4", CFG, now=T0 + timedelta(minutes=4))
    assert "Barabanki" in r_rematch[0][1] and "1350" in r_rematch[0][1]


def test_bare_haan_nothing_pending_and_expired_confirm() -> None:
    """E7.1 & E7.2: Bare 'haan' returns nothing_pending; after 11m returns confirm_expired."""
    conn = _setup_db()
    r_idle = handle_message(conn, "va", "haan", "m1", CFG, now=T0)
    assert "pending" in r_idle[0][1].lower()

    handle_message(conn, "va", "DAP 1350 me 200 bag hai, Barabanki", "m2", CFG, now=T0 + timedelta(minutes=1))
    r_exp = handle_message(conn, "va", "haan", "m3", CFG, now=T0 + timedelta(minutes=12))
    assert "khatam" in r_exp[0][1].lower() or "expired" in r_exp[0][1].lower()


def test_ignore_readback_with_new_listing_replaces_draft() -> None:
    """E7.3 & E7.14: Sending a new listing/buy replaces old pending state with a short note."""
    conn = _setup_db()
    handle_message(conn, "va", "DAP 1350 me 200 bag hai, Barabanki", "m1", CFG, now=T0)
    r_new = handle_message(conn, "va", "urea 270 me 100 bag hai, Barabanki", "m2", CFG, now=T0 + timedelta(minutes=1))
    assert "replace" in r_new[0][1].lower() and "Urea" in r_new[0][1]


def test_duplicate_msg_id_ignored_and_no_double_deal() -> None:
    """E7.16: Duplicate msg_id returns empty list and never double-decrements stock."""
    conn = _setup_db()
    _seed_listing(conn, "va", "dap", 1350, 200, "barabanki")
    handle_message(conn, "b1", "DAP 50 bag chahiye Lucknow", "m1", CFG, now=T0 + timedelta(minutes=1))
    first = handle_message(conn, "b1", "1", "m2", CFG, now=T0 + timedelta(minutes=2))
    dup = handle_message(conn, "b1", "1", "m2", CFG, now=T0 + timedelta(minutes=2))
    assert len(first) == 2
    assert dup == []
    assert active_listings(conn, "lucknow", "dap", now=T0 + timedelta(minutes=3))[0]["stock_bags"] == 150


def test_language_switching_unknown_user_and_price_check() -> None:
    """E7.15, E7.17, E7.18, E7.20, E7.21: Language switches mid-chat, unknown user auto-created, price_check works."""
    conn = _setup_db()
    _seed_listing(conn, "va", "dap", 1350, 200, "barabanki")

    r_hi = handle_message(conn, "new_user", "डीऐपी रेट क्या है बाराबंकी", "m1", CFG, now=T0 + timedelta(minutes=1))
    assert "1350" in r_hi[0][1] and "डी" not in r_hi[0][1] or "न्यूनतम" in r_hi[0][1]

    r_en = handle_message(conn, "new_user", "Need 50 bags DAP in Lucknow", "m2", CFG, now=T0 + timedelta(minutes=2))
    assert "Top options" in r_en[0][1]

    # Cancel pending buy pick, then test unrecognized greeting in English.
    handle_message(conn, "new_user", "cancel", "m2b", CFG, now=T0 + timedelta(minutes=2, seconds=30))
    r_unk = handle_message(conn, "new_user", "hello", "m3", CFG, now=T0 + timedelta(minutes=3))
    assert "Try:" in r_unk[0][1]

    r_bad_prod = handle_message(conn, "new_user", "Need 50 bags zinc in Lucknow", "m4", CFG, now=T0 + timedelta(minutes=4))
    assert "Supported products" in r_bad_prod[0][1]


def test_rate_limiting_25_messages_in_one_minute() -> None:
    """E7.19: Sending >20 messages in 1 minute triggers rate_limited."""
    conn = _setup_db()
    last_reply = ""
    for i in range(25):
        res = handle_message(conn, "va", "hello", f"rl_{i}", CFG, now=T0 + timedelta(seconds=i))
        last_reply = res[0][1]
    assert "zyada messages" in last_reply.lower() or "wait a minute" in last_reply.lower()


def test_48h_reminder_queued_for_offline_vendor() -> None:
    """E7.24: 48h reminders queue outbound notices for offline vendors."""
    conn = _setup_db()
    _seed_listing(conn, "va", "dap", 1350, 200, "barabanki")
    reminders = emit_48h_reminders(conn, CFG, now=T0 + timedelta(hours=49))
    assert len(reminders) == 1 and reminders[0][0] == "va"
    assert len(get_pending_notices(conn, "va")) == 1


@pytest.mark.parametrize("tpl_id", list(CFG.templates.keys()))
@pytest.mark.parametrize("lang", ["hi", "hinglish", "en"])
def test_every_template_renders_within_3_lines(tpl_id: str, lang: str) -> None:
    """E7.23: Every template in every language renders cleanly in <= 3 lines."""
    sample = {
        "product": "DAP",
        "pack_kg": 50,
        "price": 1350,
        "qty": 200,
        "location": "Barabanki",
        "products": "DAP, Urea",
        "median": 1340,
        "options": "1) Lucknow ₹1330 (80 bag) | 2) Barabanki ₹1350 (200 bag)",
        "total": 335900,
        "blended": 1343.6,
        "legs": "Lucknow 80 bag @₹1330 + Barabanki 170 bag @₹1350",
        "cluster": "Agra cluster",
        "nearest_cluster": "Kanpur cluster",
        "best_option": "Kanpur ₹1360 (100 bag)",
        "available": 280,
        "shortfall": 20,
        "nearest_hint": "Kanpur ₹1360",
        "vendor_details": "Vendor A (Barabanki, 200b)",
        "buyer_name": "Buyer One",
        "buyer_location": "Lucknow",
        "remaining": 50,
        "min_p": 1330,
        "median_p": 1340,
        "max_p": 1350,
        "count": 3,
        "supported": "DAP, Urea, MOP, SSP, NPK",
    }
    rendered = render(tpl_id, lang, CFG, **sample)  # type: ignore[arg-type]
    assert rendered
    assert len(rendered.splitlines()) <= 3


def test_update_with_two_listings_asks_which_then_updates() -> None:
    """E7.9: Update without product when vendor has 2 listings asks which, then merges."""
    conn = _setup_db()
    _seed_listing(conn, "va", "dap", 1350, 200, "barabanki")
    _seed_listing(conn, "va", "urea", 270, 100, "barabanki")
    r1 = handle_message(conn, "va", "ab 1340 kar do", "m1", CFG, now=T0 + timedelta(minutes=1))
    assert "DAP" in r1[0][1] and "Urea" in r1[0][1]
    r2 = handle_message(conn, "va", "DAP", "m2", CFG, now=T0 + timedelta(minutes=2))
    assert "1340" in r2[0][1] and "200" in r2[0][1]
    handle_message(conn, "va", "haan", "m3", CFG, now=T0 + timedelta(minutes=3))
    assert active_listings(conn, "lucknow", "dap", now=T0 + timedelta(minutes=4))[0]["price_per_bag"] == 1340


def test_buy_missing_qty_then_answered_then_booked() -> None:
    """Buy missing qty asks once, applies answer, shows options, and books on pick."""
    conn = _setup_db()
    _seed_listing(conn, "va", "dap", 1350, 200, "barabanki")
    r1 = handle_message(conn, "b1", "DAP chahiye Lucknow", "m1", CFG, now=T0 + timedelta(minutes=1))
    assert "kitne bag" in r1[0][1].lower()
    r2 = handle_message(conn, "b1", "100", "m2", CFG, now=T0 + timedelta(minutes=2))
    assert "(1)" in r2[0][1]
    r3 = handle_message(conn, "b1", "1", "m3", CFG, now=T0 + timedelta(minutes=3))
    assert "Deal pakki" in r3[0][1]


def test_buy_missing_product_then_answered() -> None:
    """Buy missing product asks which product, then runs match."""
    conn = _setup_db()
    _seed_listing(conn, "va", "dap", 1350, 200, "barabanki")
    r1 = handle_message(conn, "b1", "100 bag chahiye Lucknow", "m1", CFG, now=T0 + timedelta(minutes=1))
    assert "product" in r1[0][1].lower()
    r2 = handle_message(conn, "b1", "DAP", "m2", CFG, now=T0 + timedelta(minutes=2))
    assert "(1)" in r2[0][1]


def test_buy_unknown_user_asks_location_then_matches() -> None:
    """E7.18: Unknown user without district is asked for district, then matched."""
    conn = _setup_db()
    _seed_listing(conn, "va", "dap", 1350, 200, "barabanki")
    r1 = handle_message(conn, "fresh_buyer", "DAP 100 bag chahiye", "m1", CFG, now=T0 + timedelta(minutes=1))
    assert "district" in r1[0][1].lower() or "location" in r1[0][1].lower()
    r2 = handle_message(conn, "fresh_buyer", "Lucknow", "m2", CFG, now=T0 + timedelta(minutes=2))
    assert "(1)" in r2[0][1]


def test_buy_partial_cover_and_confirm() -> None:
    """Partial cover shows available + shortfall and books available legs on confirm."""
    conn = _setup_db()
    _seed_listing(conn, "va", "dap", 1350, 200, "barabanki")
    _seed_listing(conn, "vb", "dap", 1330, 80, "lucknow")
    r1 = handle_message(conn, "b1", "DAP 300 bag chahiye Lucknow", "m1", CFG, now=T0 + timedelta(minutes=1))
    assert "280" in r1[0][1] and "20" in r1[0][1]
    r2 = handle_message(conn, "b1", "haan", "m2", CFG, now=T0 + timedelta(minutes=2))
    assert "280" in r2[0][1]


def test_buy_no_stock_anywhere() -> None:
    """Buy when all clusters are empty returns friendly no-stock reply."""
    conn = _setup_db()
    r = handle_message(conn, "b1", "NPK 50 bag chahiye Lucknow", "m1", CFG, now=T0)
    assert "available nahi" in r[0][1].lower()


def test_buy_replaced_mid_pick_by_new_buy_request() -> None:
    """E7.14: New buy request while old pick is pending replaces the pending options."""
    conn = _setup_db()
    _seed_listing(conn, "va", "dap", 1350, 200, "barabanki")
    _seed_listing(conn, "vb", "urea", 265, 200, "lucknow")
    handle_message(conn, "b1", "DAP 100 bag chahiye Lucknow", "m1", CFG, now=T0 + timedelta(minutes=1))
    r2 = handle_message(conn, "b1", "urea 50 bag chahiye Lucknow", "m2", CFG, now=T0 + timedelta(minutes=2))
    assert "Urea" in r2[0][1]
    r3 = handle_message(conn, "b1", "1", "m3", CFG, now=T0 + timedelta(minutes=3))
    assert "Urea" in r3[0][1]


def test_buy_cancelled_mid_pick() -> None:
    """Replying 'nahi' during awaiting_buy_pick cancels cleanly."""
    conn = _setup_db()
    _seed_listing(conn, "va", "dap", 1350, 200, "barabanki")
    handle_message(conn, "b1", "DAP 100 bag chahiye Lucknow", "m1", CFG, now=T0 + timedelta(minutes=1))
    r2 = handle_message(conn, "b1", "nahi", "m2", CFG, now=T0 + timedelta(minutes=2))
    assert "cancel" in r2[0][1].lower()


def test_remove_all_flow() -> None:
    """'sab hata do' removes every active listing for the vendor."""
    conn = _setup_db()
    _seed_listing(conn, "va", "dap", 1350, 200, "barabanki")
    _seed_listing(conn, "va", "urea", 270, 100, "barabanki")
    r = handle_message(conn, "va", "sab hata do", "m1", CFG, now=T0 + timedelta(minutes=1))
    assert "hata" in r[0][1].lower()
    assert active_listings(conn, "lucknow", "dap", now=T0 + timedelta(minutes=2)) == []
    assert active_listings(conn, "lucknow", "urea", now=T0 + timedelta(minutes=2)) == []


def test_listing_with_per_kg_price_readback() -> None:
    """Per-kg listing converts to 50kg DAP bag price in read-back and saves per-bag price."""
    conn = _setup_db()
    r1 = handle_message(conn, "va", "DAP 27/kg 200 bag hai Barabanki", "m1", CFG, now=T0)
    assert "1350" in r1[0][1]
    handle_message(conn, "va", "haan", "m2", CFG, now=T0 + timedelta(minutes=1))
    assert active_listings(conn, "lucknow", "dap", now=T0 + timedelta(minutes=2))[0]["price_per_bag"] == 1350


def test_price_suggestion_rules_and_privacy() -> None:
    """E9.1-E9.4: <3 peers -> None; own listing excluded; within 5% -> None; >5% leaks no vendor names; >20% outlier preserved."""
    conn = _setup_db()
    _seed_listing(conn, "va", "dap", 1350, 100, "barabanki")
    _seed_listing(conn, "vb", "dap", 1330, 100, "lucknow")

    # E9.1: Only 2 peers -> no suggestion.
    assert suggest_price_hint(conn, "dap", 1500, "lucknow", "vd", "hinglish", CFG, now=T0) is None

    # Add 3rd peer (vc @ 1340 -> median 1340).
    _seed_listing(conn, "vc", "dap", 1340, 100, "sitapur")

    # E9.2: va updating their own listing only sees vb & vc (2 peers) -> None.
    assert suggest_price_hint(conn, "dap", 1500, "lucknow", "va", "hinglish", CFG, now=T0) is None

    # Within 5% of 1340 (e.g. 1360 is 1.5% away) -> None.
    assert suggest_price_hint(conn, "dap", 1360, "lucknow", "vd", "hinglish", CFG, now=T0) is None

    # >5% and <=20% (1450 is +8.2%) -> suggests ~1340 without vendor names or exact peer prices.
    hint = suggest_price_hint(conn, "dap", 1450, "lucknow", "vd", "hinglish", CFG, now=T0)
    assert hint is not None
    assert "1340" in hint
    for forbidden in ("Vendor A", "Vendor B", "Vendor C", "1350", "1330"):
        assert forbidden not in hint

    # E9.4: >20% outlier (1700) does not produce a suggestion nor override outlier warning in chat.
    assert suggest_price_hint(conn, "dap", 1700, "lucknow", "vd", "hinglish", CFG, now=T0) is None
    r_out = handle_message(conn, "vd", "DAP 1700 me 50 bag hai Lucknow", "m_out", CFG, now=T0 + timedelta(minutes=1))
    assert "confirm" in r_out[0][1].lower() or "pakka" in r_out[0][1].lower()

    # Non-outlier >5% (1450) adds hint to read-back without altering the vendor's posted price.
    handle_message(conn, "vd", "no", "m_cancel", CFG, now=T0 + timedelta(minutes=2))
    handle_message(conn, "vd", "1450", "m_fix", CFG, now=T0 + timedelta(minutes=3))
    r_rb = handle_message(conn, "vd", "yes", "m_ok", CFG, now=T0 + timedelta(minutes=4))
    assert "1450" in r_rb[0][1]
    assert active_listings(conn, "lucknow", "dap", now=T0 + timedelta(minutes=5))[-1]["price_per_bag"] == 1450


def test_price_check_missing_product_followup_and_hinglish_variants() -> None:
    """Price checks, unit breakdowns, kg conversions (400kg DAP=8b, 450kg Urea=10b), and fractional clarification."""
    conn = _setup_db()
    _seed_listing(conn, "va", "dap", 1350, 200, "barabanki")
    _seed_listing(conn, "vc", "urea", 270, 500, "sitapur")

    r1 = handle_message(conn, "b1", "1 bag kitne ka hai", "pc1", CFG, now=T0)
    assert "Kaun sa product" in r1[0][1]
    r2 = handle_message(conn, "b1", "DAP ka", "pc2", CFG, now=T0 + timedelta(minutes=1))
    assert "1350" in r2[0][1]

    r3 = handle_message(conn, "b1", "mujhe 1 bag of DAP ka price batao", "pc3", CFG, now=T0 + timedelta(minutes=2))
    assert "1350" in r3[0][1]

    r4 = handle_message(conn, "b1", "50bag hi chiye", "hb1", CFG, now=T0 + timedelta(minutes=3))
    assert "Kaun sa product" in r4[0][1]
    r5 = handle_message(conn, "b1", "DAP", "hb2", CFG, now=T0 + timedelta(minutes=4))
    assert "ke best options" in r5[0][1]

    # Unit price breakdowns: kg, quintal, ton, and kg-based buying (400kg DAP=8 bags, 450kg Urea=10 bags).
    r_kg = handle_message(conn, "b1", "1 kg DAP kitne ka hai", "ukg", CFG, now=T0 + timedelta(minutes=5))
    assert "₹27.0/kg" in r_kg[0][1]
    r_qtl = handle_message(conn, "b1", "1 quintal DAP kitne ka hai", "uqtl", CFG, now=T0 + timedelta(minutes=6))
    assert "2700" in r_qtl[0][1]
    r_ton = handle_message(conn, "b1", "1 ton DAP kitne ka hai", "uton", CFG, now=T0 + timedelta(minutes=7))
    assert "27000" in r_ton[0][1]

    r_400 = handle_message(conn, "b1", "400 kg DAP chahiye Lucknow", "k400", CFG, now=T0 + timedelta(minutes=8))
    assert "8 bag (400kg)" in r_400[0][1]
    handle_message(conn, "b1", "1", "k400_pick", CFG, now=T0 + timedelta(minutes=9))
    assert active_listings(conn, "lucknow", "dap", now=T0 + timedelta(minutes=9))[0]["stock_bags"] == 192

    r_urea = handle_message(conn, "b1", "450 kg urea chahiye Lucknow", "u450", CFG, now=T0 + timedelta(minutes=10))
    assert "10 bag (450kg)" in r_urea[0][1]
    handle_message(conn, "b1", "nahi", "u450_cancel", CFG, now=T0 + timedelta(minutes=11))

    # Fractional kg request (420 kg DAP = 8.4 bags) asks explicitly for whole bags instead of silent rounding.
    r_frac = handle_message(conn, "b1", "420 kg DAP chahiye Lucknow", "k420", CFG, now=T0 + timedelta(minutes=12))
    assert "8 (400kg)" in r_frac[0][1] and "9 (450kg)" in r_frac[0][1]
    r_frac_ans = handle_message(conn, "b1", "9", "k420_pick_qty", CFG, now=T0 + timedelta(minutes=13))
    assert "9 bag (450kg)" in r_frac_ans[0][1]


def test_buyer_cannot_post_update_or_remove_listing() -> None:
    """Phase 4: Buyer-role account is blocked from vendor-only listing, update, and remove commands."""
    conn = _setup_db()
    r_list = handle_message(conn, "b1", "DAP 1350 me 50 bag hai Lucknow", "bv1", CFG, now=T0)
    r_upd = handle_message(conn, "b1", "DAP ab 1340 kar do", "bv2", CFG, now=T0 + timedelta(minutes=1))
    r_rem = handle_message(conn, "b1", "DAP hata do", "bv3", CFG, now=T0 + timedelta(minutes=2))
    assert "buyer" in r_list[0][1].lower()
    assert "buyer" in r_upd[0][1].lower()
    assert "buyer" in r_rem[0][1].lower()
    assert active_listings(conn, "lucknow", "dap", now=T0 + timedelta(minutes=3)) == []



