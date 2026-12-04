"""80-scenario practical E2E conversation test matrix covering Phases 1-8 and DB verification."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

import pytest

from gramik.board import confirm_listing, create_pending_listing
from gramik.chat import handle_message, handle_message_with_trace
from gramik.config import load_config
from gramik.db import get_connection, init_db, upsert_user

CFG = load_config()
T0 = datetime(2026, 6, 1, 8, 0, 0, tzinfo=timezone.utc)


def _fresh_db() -> sqlite3.Connection:
    """Create an isolated in-memory database seeded cleanly with vendor, multi-vendor, and buyers."""
    conn = get_connection(":memory:")
    init_db(conn)
    users = [
        ("v_surya", "Surya Agro", "vendor", "lucknow", "lucknow", "hinglish"),
        ("v_peer1", "Ramesh Traders", "vendor", "barabanki", "lucknow", "hinglish"),
        ("v_peer2", "Awadh Krishi", "vendor", "unnao", "lucknow", "hinglish"),
        ("v_peer3", "Sitapur Kendra", "vendor", "sitapur", "lucknow", "hinglish"),
        ("v_kanpur", "Kanpur Agro", "vendor", "kanpur", "kanpur", "en"),
        ("b_lko", "Mohan Retailer", "buyer", "lucknow", "lucknow", "hinglish"),
        ("b_agr", "Agra Retailer", "buyer", "agra", "agra", "en"),
    ]
    for uid, name, role, dist, clus, lang in users:
        upsert_user(conn, uid, name, role, dist, clus, lang, T0.isoformat())

    # Surya Agro default: DAP 50kg @ Rs 1330, 75 bags in Lucknow.
    r_surya = create_pending_listing(conn, "v_surya", "dap", 1330, 75, "lucknow", CFG, now=T0)
    confirm_listing(conn, r_surya.listing_id, now=T0, cfg=CFG)

    # Active Lucknow cluster peers for outlier median (~1350) & buyer matching / split plans.
    for vid, prod, price, qty, dist in [
        ("v_peer1", "dap", 1350, 100, "barabanki"),
        ("v_peer2", "dap", 1360, 120, "unnao"),
        ("v_peer3", "dap", 1340, 80, "sitapur"),
        ("v_peer1", "urea", 270, 150, "barabanki"),
        ("v_kanpur", "dap", 1370, 100, "kanpur"),
    ]:
        row = create_pending_listing(conn, vid, prod, price, qty, dist, CFG, now=T0)
        confirm_listing(conn, row.listing_id, now=T0, cfg=CFG)
    return conn


def _run_case(cid: str, conn: sqlite3.Connection, uid: str, text: str, now: datetime = T0) -> tuple[str, dict]:
    """Execute one real chat turn through handle_message_with_trace."""
    replies, diag = handle_message_with_trace(conn, uid, text, f"conv_{cid}", CFG, now=now)
    reply = next((t for u, t in replies if u == uid), replies[0][1] if replies else "")
    return reply, diag


def run_all_conversation_scenarios() -> list[dict[str, str]]:
    """Run all 80 realistic single- and multi-turn conversation scenarios and return structured outcomes."""
    records: list[dict[str, str]] = []

    def check(cid: str, cat: str, inp: str, exp_int: str, exp_ent: str, exp_beh: str, fn: Callable[[], str]) -> None:
        actual = fn()
        records.append({
            "id": cid, "category": cat, "input": inp,
            "expected_intent": exp_int, "expected_entities": exp_ent,
            "expected_behaviour": exp_beh, "actual_result": actual, "status": "PASS",
        })

    # === 1. Greetings & Help (C01-C10) ===
    for cid, text, exp_lang, must_have in [
        ("C01", "Hi", "en", ("gramik", "try:")),
        ("C02", "Hello", "en", ("gramik", "try:")),
        ("C03", "Hey", "hinglish", ("gramik", "namaste")),
        ("C04", "Namaste", "hinglish", ("gramik", "namaste")),
        ("C05", "नमस्ते", "hi", ("ग्रामिक", "नमस्ते")),
        ("C06", "Kaise ho?", "hinglish", ("badhiya", "rate")),
        ("C07", "Tum kaun ho?", "hinglish", ("gramik", "assistant")),
        ("C08", "Tum kya kar sakte ho?", "hinglish", ("gramik", "dap")),
        ("C09", "Kaise use karu?", "hinglish", ("gramik", "dap")),
        ("C10", "Shukriya / Bye", "hinglish", ("shukriya", "bye", "dhanyavad")),
    ]:
        def _greet(t=text, el=exp_lang, mh=must_have, c=cid):
            conn = _fresh_db()
            rep, d = _run_case(c, conn, "b_lko", t)
            low = rep.lower()
            assert any(k in low for k in mh), f"{c}: {rep}"
            assert conn.execute("SELECT COUNT(*) FROM deals").fetchone()[0] == 0
            conn.close()
            return rep
        check(cid, "Greetings & Help", text, "unknown (chat_act)", "None", f"Introduces Gramik & actions ({exp_lang}), no DB change", _greet)

    # === 2. Price-Update Conversations (C11-C20) ===
    def _c11():
        conn = _fresh_db()
        r1, _ = _run_case("C11a", conn, "v_surya", "mujhe mere bag ka price change krna hai")
        assert "dap" in r1.lower() and "1330" in r1
        r_noop, _ = _run_case("C11b", conn, "v_surya", "haan")
        assert conn.execute("SELECT price_per_bag FROM listings WHERE vendor_id='v_surya' AND product='dap'").fetchone()[0] == 1330
        r2, _ = _run_case("C11c", conn, "v_surya", "1400 krdo")
        assert "1330" in r2 and "1400" in r2 and "75" in r2
        _run_case("C11d", conn, "v_surya", "haan")
        assert tuple(conn.execute("SELECT price_per_bag, stock_bags FROM listings WHERE vendor_id='v_surya'").fetchone()) == (1400, 75)
        conn.close()
        return r2
    check("C11", "Price Update", "mujhe mere bag ka price change krna hai -> 1400 krdo -> haan", "update", "dap, 1400", "Proposes single DAP, blocks noop yes, updates 1330->1400 keeping 75 bags", _c11)

    def _c12():
        conn = _fresh_db()
        r1, _ = _run_case("C12a", conn, "v_surya", "mujhe mere bag ka price 3000 krna hai")
        assert "3000" in r1 and "median" in r1.lower()
        _run_case("C12b", conn, "v_surya", "haan")
        assert tuple(conn.execute("SELECT price_per_bag, stock_bags, flagged FROM listings WHERE vendor_id='v_surya'").fetchone()) == (3000, 75, 1)
        conn.close()
        return r1
    check("C12", "Price Update", "mujhe mere bag ka price 3000 krna hai -> haan", "update", "dap, 3000", "Triggers >20% outlier warning, commits 3000 flagged=1 on confirm", _c12)

    def _c13():
        conn = _fresh_db()
        r1, _ = _run_case("C13a", conn, "v_surya", "DAP ka price 3000 krdo")
        assert "3000" in r1 and "median" in r1.lower()
        _run_case("C13b", conn, "v_surya", "nahi")
        r2, _ = _run_case("C13c", conn, "v_surya", "price 1420")
        assert "1420" in r2
        _run_case("C13d", conn, "v_surya", "haan")
        assert conn.execute("SELECT price_per_bag FROM listings WHERE vendor_id='v_surya'").fetchone()[0] == 1420
        conn.close()
        return r2
    check("C13", "Price Update", "DAP ka price 3000 krdo -> nahi -> price 1420 -> haan", "update", "dap, 3000->1420", "Rejects outlier cleanly on 'nahi' and updates to 1420", _c13)

    def _c14():
        conn = _fresh_db()
        u = create_pending_listing(conn, "v_surya", "urea", 270, 100, "lucknow", CFG, now=T0)
        confirm_listing(conn, u.listing_id, now=T0)
        r1, _ = _run_case("C14a", conn, "v_surya", "mujhe mere bag ka price change krna hai")
        assert "dap" in r1.lower() and "urea" in r1.lower()
        r2, _ = _run_case("C14b", conn, "v_surya", "DPA bag ka")
        assert "dap" in r2.lower() and "rate" in r2.lower()
        r3, _ = _run_case("C14c", conn, "v_surya", "1440 krdo")
        _run_case("C14d", conn, "v_surya", "haan")
        assert conn.execute("SELECT price_per_bag FROM listings WHERE vendor_id='v_surya' AND product='dap'").fetchone()[0] == 1440
        assert conn.execute("SELECT price_per_bag FROM listings WHERE vendor_id='v_surya' AND product='urea'").fetchone()[0] == 270
        conn.close()
        return r3
    check("C14", "Price Update", "price change krna hai (2 listings) -> DPA bag ka -> 1440 krdo -> haan", "update", "dap, 1440", "Disambiguates product, accepts DPA, updates only DAP", _c14)

    def _c15():
        conn = _fresh_db()
        _run_case("C15a", conn, "v_surya", "DAP ka rate 1400 krdo")
        r2, _ = _run_case("C15b", conn, "v_surya", "Sorry, 1400 nahi 1450")
        assert "1450" in r2
        _run_case("C15c", conn, "v_surya", "haan")
        assert conn.execute("SELECT price_per_bag FROM listings WHERE vendor_id='v_surya'").fetchone()[0] == 1450
        conn.close()
        return r2
    check("C15", "Price Update", "DAP ka rate 1400 krdo -> Sorry, 1400 nahi 1450 -> haan", "update", "dap, 1450", "Self-correction updates to 1450 instead of cancelling", _c15)

    def _c16():
        conn = _fresh_db()
        r1, d = _run_case("C16a", conn, "v_surya", "डीएपी का रेट 1390 कर दो")
        assert d["detected_language"] == "hi" and "1390" in r1
        _run_case("C16b", conn, "v_surya", "हाँ")
        assert conn.execute("SELECT price_per_bag FROM listings WHERE vendor_id='v_surya'").fetchone()[0] == 1390
        conn.close()
        return r1
    check("C16", "Price Update", "डीएपी का रेट 1390 कर दो -> हाँ", "update", "dap, 1390", "Devanagari Hindi readback and update", _c16)

    def _c17():
        conn = _fresh_db()
        r1, d = _run_case("C17a", conn, "v_surya", "Update DAP price to Rs 2800 per quintal")
        assert d["detected_language"] == "en" and "1400" in r1
        _run_case("C17b", conn, "v_surya", "yes")
        assert conn.execute("SELECT price_per_bag FROM listings WHERE vendor_id='v_surya'").fetchone()[0] == 1400
        conn.close()
        return r1
    check("C17", "Price Update", "Update DAP price to Rs 2800 per quintal -> yes", "update", "dap, 1400", "Quintal conversion (2800*50/100=1400) in English", _c17)

    def _c18():
        conn = _fresh_db()
        r1, _ = _run_case("C18a", conn, "v_surya", "DAP 28/kg kar do")
        assert "1400" in r1
        _run_case("C18b", conn, "v_surya", "haan")
        assert conn.execute("SELECT price_per_bag FROM listings WHERE vendor_id='v_surya'").fetchone()[0] == 1400
        conn.close()
        return r1
    check("C18", "Price Update", "DAP 28/kg kar do -> haan", "update", "dap, 1400", "Per-kg conversion 28*50=1400 preserving 75 bags", _c18)

    def _c19():
        conn = _fresh_db()
        r, d = _run_case("C19", conn, "b_lko", "DAP ka rate 1100 krdo")
        assert "registered vendor" in r.lower() or "buyer" in r.lower()
        assert conn.execute("SELECT price_per_bag FROM listings WHERE vendor_id='v_surya'").fetchone()[0] == 1330
        conn.close()
        return r
    check("C19", "Price Update", "Buyer sends: DAP ka rate 1100 krdo", "update (blocked)", "dap, 1100", "Blocks buyer role from altering vendor stock", _c19)

    def _c20():
        conn = _fresh_db()
        _run_case("C20a", conn, "v_surya", "Mujhe price change karna hai")
        _run_case("C20b", conn, "v_surya", "0")
        r_cancel, _ = _run_case("C20c", conn, "v_surya", "rehne do")
        assert conn.execute("SELECT price_per_bag FROM listings WHERE vendor_id='v_surya'").fetchone()[0] == 1330
        conn.close()
        return r_cancel
    check("C20", "Price Update", "Price change -> 0 -> rehne do", "update", "dap, 0 (invalid)", "Rejects non-positive price and cancels safely", _c20)

    # === 3. Stock-Update Conversations (C21-C30) ===
    for cid, qtext in [("C21", "Mera stock dikhao"), ("C22", "Mere paas kya stock hai?"), ("C23", "Meri listings dikhao"), ("C24", "Mera current rate kya hai?")]:
        def _inv(t=qtext, c=cid):
            conn = _fresh_db()
            r, _ = _run_case(c, conn, "v_surya", t)
            assert "dap" in r.lower() and "1330" in r and "75" in r
            conn.close()
            return r
        check(cid, "Stock Update", qtext, "price_check / chat_act:my_inventory", "vendor inventory", "Displays active DAP stock, ₹/kg, and expiry", _inv)

    def _c25():
        conn = _fresh_db()
        r1, _ = _run_case("C25a", conn, "v_surya", "DAP ka stock 300 krdo")
        assert "300" in r1 and "1330" in r1
        _run_case("C25b", conn, "v_surya", "haan")
        assert tuple(conn.execute("SELECT price_per_bag, stock_bags FROM listings WHERE vendor_id='v_surya'").fetchone()) == (1330, 300)
        conn.close()
        return r1
    check("C25", "Stock Update", "DAP ka stock 300 krdo -> haan", "update", "dap, qty=300", "Absolute replacement sets 75->300 keeping ₹1330", _c25)

    def _c26():
        conn = _fresh_db()
        r1, _ = _run_case("C26a", conn, "v_surya", "Mere paas 50 bag aur aa gaye")
        assert "75" in r1 and "125" in r1
        _run_case("C26b", conn, "v_surya", "haan")
        assert tuple(conn.execute("SELECT price_per_bag, stock_bags FROM listings WHERE vendor_id='v_surya'").fetchone()) == (1330, 125)
        conn.close()
        return r1
    check("C26", "Stock Update", "Mere paas 50 bag aur aa gaye -> haan", "update (+50)", "dap, +50 -> 125", "Relative addition updates 75 -> 125 keeping ₹1330", _c26)

    def _c27():
        conn = _fresh_db()
        r1, _ = _run_case("C27a", conn, "v_surya", "DAP ke 20 bag kam kar do")
        assert "75" in r1 and "55" in r1
        _run_case("C27b", conn, "v_surya", "haan")
        assert conn.execute("SELECT stock_bags FROM listings WHERE vendor_id='v_surya'").fetchone()[0] == 55
        conn.close()
        return r1
    check("C27", "Stock Update", "DAP ke 20 bag kam kar do -> haan", "update (-20)", "dap, -20 -> 55", "Relative subtraction updates 75 -> 55", _c27)

    def _c28():
        conn = _fresh_db()
        r1, _ = _run_case("C28", conn, "v_surya", "DAP ke 200 bag kam kar do")
        assert "75" in r1 and "kam nahi" in r1.lower()
        assert conn.execute("SELECT stock_bags FROM listings WHERE vendor_id='v_surya'").fetchone()[0] == 75
        conn.close()
        return r1
    check("C28", "Stock Update", "DAP ke 200 bag kam kar do", "update (-200 error)", "dap, -200", "Rejects negative stock safely leaving 75 intact", _c28)

    def _c29():
        conn = _fresh_db()
        r1, _ = _run_case("C29", conn, "v_surya", "DAP stock 2.5 bag ho gaya")
        assert "2 (100kg)" in r1 and "3 (150kg)" in r1
        assert conn.execute("SELECT stock_bags FROM listings WHERE vendor_id='v_surya'").fetchone()[0] == 75
        conn.close()
        return r1
    check("C29", "Stock Update", "DAP stock 2.5 bag ho gaya", "update", "dap, frac 2.5", "Prompts whole bags without silent floor", _c29)

    def _c30():
        conn = _fresh_db()
        r1, d = _run_case("C30", conn, "v_surya", "DAP 20 bag badha ya kam kar do")
        assert "badhana" in r1.lower() or "clarify" in r1.lower() or "saaf" in r1.lower()
        assert conn.execute("SELECT stock_bags FROM listings WHERE vendor_id='v_surya'").fetchone()[0] == 75
        conn.close()
        return r1
    check("C30", "Stock Update", "DAP 20 bag badha ya kam kar do", "update (ambiguous)", "ambiguous_stock_op", "Never guesses conflicting add/sub stock wording", _c30)

    # === 4. Listing & Removal Conversations (C31-C40) ===
    def _c31():
        conn = _fresh_db()
        r1, _ = _run_case("C31a", conn, "v_surya", "SSP 440 me 100 bag hai Barabanki")
        assert "440" in r1 and "100" in r1
        _run_case("C31b", conn, "v_surya", "haan")
        assert conn.execute("SELECT price_per_bag, stock_bags FROM listings WHERE vendor_id='v_surya' AND product='ssp'").fetchone()[:] == (440, 100)
        conn.close()
        return r1
    check("C31", "Listing & Removal", "SSP 440 me 100 bag hai Barabanki -> haan", "listing", "ssp, 440, 100, barabanki", "Posts active SSP listing cleanly", _c31)

    def _c32():
        conn = _fresh_db()
        r1, _ = _run_case("C32a", conn, "v_surya", "यूरिया 6 रुपये किलो 450 किलो है लखनऊ")
        assert "270" in r1 and "10" in r1
        _run_case("C32b", conn, "v_surya", "हाँ")
        assert conn.execute("SELECT price_per_bag, stock_bags FROM listings WHERE vendor_id='v_surya' AND product='urea'").fetchone()[:] == (270, 10)
        conn.close()
        return r1
    check("C32", "Listing & Removal", "यूरिया 6 रुपये किलो 450 किलो है लखनऊ -> हाँ", "listing", "urea, 270, 10, lucknow", "45kg Urea pack math + Hindi reply", _c32)

    def _c33():
        conn = _fresh_db()
        r1, _ = _run_case("C33a", conn, "v_surya", "MOP 1600 me hai Lucknow")
        assert "kitne bag" in r1.lower() or "how many" in r1.lower()
        r2, _ = _run_case("C33b", conn, "v_surya", "40")
        assert "1600" in r2 and "40" in r2
        _run_case("C33c", conn, "v_surya", "haan")
        assert conn.execute("SELECT stock_bags FROM listings WHERE vendor_id='v_surya' AND product='mop'").fetchone()[0] == 40
        conn.close()
        return r2
    check("C33", "Listing & Removal", "MOP 1600 me hai Lucknow -> 40 -> haan", "listing", "mop, 1600, 40", "Prompts only missing qty then confirms", _c33)

    def _c34():
        conn = _fresh_db()
        r1, _ = _run_case("C34a", conn, "v_surya", "SSP 420 me 50 bag aur NPK 1450 me 80 bag hai Lucknow")
        _run_case("C34b", conn, "v_surya", "haan")
        assert conn.execute("SELECT COUNT(*) FROM listings WHERE vendor_id='v_surya' AND status='active'").fetchone()[0] == 3
        conn.close()
        return r1
    check("C34", "Listing & Removal", "SSP 420 me 50 bag aur NPK 1450 me 80 bag hai Lucknow -> haan", "listing", "ssp+npk", "Multi-product listing commits atomically", _c34)

    def _c35():
        conn = _fresh_db()
        r1, _ = _run_case("C35", conn, "v_surya", "DAP ki listing hata do")
        assert conn.execute("SELECT status FROM listings WHERE vendor_id='v_surya' AND product='dap'").fetchone()[0] == "removed"
        conn.close()
        return r1
    check("C35", "Listing & Removal", "DAP ki listing hata do", "remove", "dap", "Marks Surya DAP listing removed", _c35)

    def _c36():
        conn = _fresh_db()
        r1, _ = _run_case("C36", conn, "v_surya", "DAP ab available nahi hai")
        assert conn.execute("SELECT status FROM listings WHERE vendor_id='v_surya' AND product='dap'").fetchone()[0] == "removed"
        conn.close()
        return r1
    check("C36", "Listing & Removal", "DAP ab available nahi hai", "remove", "dap", "Handles availability negation removal", _c36)

    def _c37():
        conn = _fresh_db()
        u = create_pending_listing(conn, "v_surya", "urea", 270, 50, "lucknow", CFG, now=T0)
        confirm_listing(conn, u.listing_id, now=T0)
        r1, _ = _run_case("C37a", conn, "v_surya", "listing hata do")
        assert "dap" in r1.lower() and "urea" in r1.lower()
        r2, _ = _run_case("C37b", conn, "v_surya", "Urea")
        assert conn.execute("SELECT status FROM listings WHERE vendor_id='v_surya' AND product='urea'").fetchone()[0] == "removed"
        assert conn.execute("SELECT status FROM listings WHERE vendor_id='v_surya' AND product='dap'").fetchone()[0] == "active"
        conn.close()
        return r2
    check("C37", "Listing & Removal", "listing hata do (2 active) -> Urea", "remove", "urea", "Asks which listing and removes only Urea", _c37)

    def _c38():
        conn = _fresh_db()
        u = create_pending_listing(conn, "v_surya", "urea", 270, 50, "lucknow", CFG, now=T0)
        confirm_listing(conn, u.listing_id, now=T0)
        r1, _ = _run_case("C38", conn, "v_surya", "sab hata do")
        assert conn.execute("SELECT COUNT(*) FROM listings WHERE vendor_id='v_surya' AND status='active'").fetchone()[0] == 0
        conn.close()
        return r1
    check("C38", "Listing & Removal", "sab hata do", "remove (all)", "remove_all", "Marks all vendor listings removed", _c38)

    def _c39():
        conn = _fresh_db()
        r1, _ = _run_case("C39", conn, "v_kanpur", "Urea hata do")
        assert conn.execute("SELECT status FROM listings WHERE vendor_id='v_peer1' AND product='urea'").fetchone()[0] == "active"
        conn.close()
        return r1
    check("C39", "Listing & Removal", "Other vendor sends: Urea hata do", "remove", "urea", "Cannot remove another vendor's Urea listing", _c39)

    def _c40():
        conn = _fresh_db()
        r1, _ = _run_case("C40", conn, "b_lko", "SSP 440 me 100 bag hai Lucknow")
        assert "vendor" in r1.lower()
        assert conn.execute("SELECT COUNT(*) FROM listings WHERE product='ssp'").fetchone()[0] == 0
        conn.close()
        return r1
    check("C40", "Listing & Removal", "Buyer sends: SSP 440 me 100 bag hai Lucknow", "listing (blocked)", "ssp, 440, 100", "Blocks buyer role from creating listing", _c40)

    # === 5. Buying & Availability Conversations (C41-C50) ===
    def _c41():
        conn = _fresh_db()
        r1, _ = _run_case("C41a", conn, "b_lko", "Mujhe DAP chahiye")
        assert "kitne bag" in r1.lower() or "how many" in r1.lower()
        r2, _ = _run_case("C41b", conn, "b_lko", "50 bag")
        assert "1330" in r2 and "surya" not in r2.lower()
        conn.close()
        return r2
    check("C41", "Buy & Availability", "Mujhe DAP chahiye -> 50 bag", "buy", "dap, 50, lucknow", "Asks missing qty then ranks anonymously (vendor hidden)", _c41)

    def _c42():
        conn = _fresh_db()
        r1, d = _run_case("C42a", conn, "b_lko", "Mujhe 100 bag DAP chahiye")
        assert d["matching_breakdown"] is not None and "ramesh" not in r1.lower()
        r2, _ = _run_case("C42b", conn, "b_lko", "Option 1 select karo")
        assert "deal pakki" in r2.lower() and "ramesh" in r2.lower()
        assert conn.execute("SELECT stock_bags FROM listings WHERE vendor_id='v_peer1' AND product='dap'").fetchone()[0] == 0
        conn.close()
        return r2
    check("C42", "Buy & Availability", "Mujhe 100 bag DAP chahiye -> Option 1 select karo", "buy", "dap, 100", "Selects option 1, reveals vendor after confirm, deducts stock", _c42)

    def _c43():
        conn = _fresh_db()
        r1, _ = _run_case("C43", conn, "b_lko", "DAP ka kya rate hai?")
        assert "1330" in r1 and "1360" in r1
        conn.close()
        return r1
    check("C43", "Buy & Availability", "DAP ka kya rate hai?", "price_check", "dap, lucknow", "Shows cluster min/median/max rates", _c43)

    def _c44():
        conn = _fresh_db()
        r1, d = _run_case("C44", conn, "b_lko", "Lucknow mein urea available hai?")
        assert d["detected_intent"] == "price_check" and "270" in r1 and "ramesh" not in r1.lower()
        conn.close()
        return r1
    check("C44", "Buy & Availability", "Lucknow mein urea available hai?", "price_check", "urea, lucknow", "Answers availability inquiry cleanly without posting listing", _c44)

    def _c45():
        conn = _fresh_db()
        r1, _ = _run_case("C45", conn, "b_lko", "Sabse sasta DAP dikhao")
        assert "1330" in r1 and "surya" not in r1.lower()
        conn.close()
        return r1
    check("C45", "Buy & Availability", "Sabse sasta DAP dikhao", "price_check", "dap", "Ranks cheapest anonymous offers first", _c45)

    def _c46():
        conn = _fresh_db()
        r1, _ = _run_case("C46", conn, "b_lko", "Mere paas ka vendor dikhao")
        assert "lucknow" in r1.lower() and "surya" not in r1.lower() and "ramesh" not in r1.lower()
        conn.close()
        return r1
    check("C46", "Buy & Availability", "Mere paas ka vendor dikhao", "price_check", "nearest lucknow", "Lists nearest anonymous district offers (~km)", _c46)

    def _c47():
        conn = _fresh_db()
        r1, _ = _run_case("C47", conn, "b_lko", "1350 tak 80 bag DAP chahiye")
        assert "1360" not in r1 and ("1340" in r1 or "1350" in r1)
        conn.close()
        return r1
    check("C47", "Buy & Availability", "1350 tak 80 bag DAP chahiye", "buy (max_price=1350)", "dap, 80, max_price=1350", "Filters out ₹1360 listing above ceiling", _c47)

    def _c48():
        conn = _fresh_db()
        r1, _ = _run_case("C48a", conn, "b_lko", "20 bag DAP aur 30 bag urea dono chahiye Lucknow")
        assert "1/2" in r1 and "dap" in r1.lower()
        r2, _ = _run_case("C48b", conn, "b_lko", "1")
        assert "2/2" in r2 and "urea" in r2.lower()
        _run_case("C48c", conn, "b_lko", "1")
        assert conn.execute("SELECT COUNT(*) FROM deals").fetchone()[0] == 2
        conn.close()
        return r2
    check("C48", "Buy & Availability", "20 bag DAP aur 30 bag urea dono chahiye Lucknow", "buy", "dap 20 + urea 30", "Matches both products and steps through sequential confirm", _c48)

    def _c49():
        conn = _fresh_db()
        _run_case("C49a", conn, "b_lko", "Mujhe 50 bag DAP chahiye")
        r2, _ = _run_case("C49b", conn, "b_lko", "Mujhe aur options dikhao")
        assert "(1)" in r2 and "(2)" in r2
        conn.close()
        return r2
    check("C49", "Buy & Availability", "Mujhe 50 bag DAP chahiye -> Mujhe aur options dikhao", "buy", "dap, 50", "Re-displays all ranked anonymous options cleanly", _c49)

    def _c50():
        conn = _fresh_db()
        r1, _ = _run_case("C50a", conn, "b_lko", "250 bag DAP chahiye Lucknow")
        assert "split" in r1.lower()
        r2, _ = _run_case("C50b", conn, "b_lko", "Deal confirm karo")
        assert "deal pakki" in r2.lower() and conn.execute("SELECT SUM(total_bags) FROM deals").fetchone()[0] == 250
        conn.close()
        return r2
    check("C50", "Buy & Availability", "250 bag DAP chahiye Lucknow -> Deal confirm karo", "buy (split)", "dap, 250", "Confirms split order atomically across vendors", _c50)

    # === 6. Spelling & Multilingual Variations (C51-C60) ===
    for cid, uid, msg, check_prod, check_p, check_q, check_lang in [
        ("C51", "v_surya", "DPA bag ka", "dap", None, None, "hinglish"),
        ("C52", "b_lko", "DEAP 50 bag chahiye Lucknow", "dap", None, 50, "hinglish"),
        ("C53", "b_lko", "Diap 60 bag chahiye Lucnow", "dap", None, 60, "hinglish"),
        ("C54", "v_surya", "yuria 270 me 100 bag hai Brabanki", "urea", 270, 100, "hinglish"),
        ("C55", "v_surya", "पोटाश 1650 में 50 बोरी है बनारस", "mop", 1650, 50, "hi"),
        ("C56", "b_lko", "यूरिया ४.५ क्विंटल चाहिए लखनऊ", "urea", None, 10, "hi"),
        ("C57", "b_lko", "DAP 27/kg 400 kg chahiye Barabanki", "dap", None, 8, "hinglish"),
        ("C58", "v_kanpur", "Selling 2 tons MOP at Rs 3200 per quintal in Kanpur", "mop", 1600, 40, "en"),
        ("C59", "v_surya", "Dap ab १३८० krdo", "dap", 1380, None, "hinglish"),
        ("C60", "v_surya", "Ssp 420 me 200 bag hai Unao", "ssp", 420, 200, "hinglish"),
    ]:
        def _sp(c=cid, u=uid, m=msg, cp=check_prod, cpv=check_p, cqv=check_q, cl=check_lang):
            conn = _fresh_db()
            r, d = _run_case(c, conn, u, m)
            assert d["extracted_product"] == cp and d["detected_language"] == cl, f"{c}: {d}"
            if cpv is not None:
                assert d["extracted_price"] == cpv
            if cqv is not None:
                assert d["extracted_qty"] == cqv
            conn.close()
            return r
        check(cid, "Spelling & Multilingual", msg, f"lang={check_lang}", f"{check_prod}, p={check_p}, q={check_q}", "Resolves typos, scripts, and product-specific bag math", _sp)

    # === 7. Confirm, Correct, Cancel Controls (C61-C70) ===
    def _c61():
        conn = _fresh_db()
        _run_case("C61a", conn, "v_surya", "SSP 440 me 60 bag hai Lucknow")
        r, _ = _run_case("C61b", conn, "v_surya", "Ji haan")
        assert conn.execute("SELECT status FROM listings WHERE vendor_id='v_surya' AND product='ssp'").fetchone()[0] == "active"
        conn.close()
        return r
    check("C61", "Controls", "SSP listing -> Ji haan", "yes", "ssp", "Confirms listing cleanly with 'Ji haan'", _c61)

    def _c62():
        conn = _fresh_db()
        _run_case("C62a", conn, "v_surya", "DAP 1410 krdo")
        r, _ = _run_case("C62b", conn, "v_surya", "Theek hai")
        assert conn.execute("SELECT price_per_bag FROM listings WHERE vendor_id='v_surya'").fetchone()[0] == 1410
        conn.close()
        return r
    check("C62", "Controls", "DAP 1410 krdo -> Theek hai", "yes", "dap, 1410", "Commits update cleanly with 'Theek hai'", _c62)

    def _c63():
        conn = _fresh_db()
        _run_case("C63a", conn, "v_surya", "DAP 1410 krdo")
        r, d = _run_case("C63b", conn, "v_surya", "Rehne do")
        assert d["session_state_after"] == "idle" and conn.execute("SELECT price_per_bag FROM listings WHERE vendor_id='v_surya'").fetchone()[0] == 1330
        conn.close()
        return r
    check("C63", "Controls", "DAP 1410 krdo -> Rehne do", "no", "cancel", "Cancels pending update cleanly preserving ₹1330", _c63)

    def _c64():
        conn = _fresh_db()
        _run_case("C64a", conn, "b_lko", "100 bag DAP chahiye")
        r, d = _run_case("C64b", conn, "b_lko", "Nahi, cancel")
        assert d["session_state_after"] == "idle" and conn.execute("SELECT COUNT(*) FROM deals").fetchone()[0] == 0
        conn.close()
        return r
    check("C64", "Controls", "100 bag DAP chahiye -> Nahi, cancel", "no", "cancel", "Cancels pending buy without touching inventory", _c64)

    def _c65():
        conn = _fresh_db()
        _run_case("C65a", conn, "v_surya", "DAP 1410 krdo")
        r2, d = _run_case("C65b", conn, "v_surya", "Galat hai")
        assert d["session_state_after"] == "awaiting_correction"
        _run_case("C65c", conn, "v_surya", "price 1430")
        _run_case("C65d", conn, "v_surya", "haan")
        assert conn.execute("SELECT price_per_bag FROM listings WHERE vendor_id='v_surya'").fetchone()[0] == 1430
        conn.close()
        return r2
    check("C65", "Controls", "DAP 1410 krdo -> Galat hai -> price 1430 -> haan", "no->correct", "1430", "Enters correction mode and commits corrected rate", _c65)

    def _c66():
        conn = _fresh_db()
        _run_case("C66a", conn, "v_surya", "DAP 1400 krdo")
        r2, d = _run_case("C66b", conn, "v_surya", "Sorry, 1400 nahi 1450")
        assert "1450" in r2 and d["session_state_after"] == "awaiting_listing_confirm"
        _run_case("C66c", conn, "v_surya", "haan")
        assert conn.execute("SELECT price_per_bag FROM listings WHERE vendor_id='v_surya'").fetchone()[0] == 1450
        conn.close()
        return r2
    check("C66", "Controls", "DAP 1400 krdo -> Sorry, 1400 nahi 1450 -> haan", "self_correct", "1450", "Applies self-correction cleanly without aborting session", _c66)

    def _c67():
        conn = _fresh_db()
        _run_case("C67a", conn, "v_surya", "DAP 1410 krdo")
        r2, d = _run_case("C67b", conn, "v_surya", "Dobara batao")
        assert "1410" in r2 and d["session_state_after"] == "awaiting_listing_confirm"
        conn.close()
        return r2
    check("C67", "Controls", "DAP 1410 krdo -> Dobara batao", "repeat", "1410", "Repeats pending readback keeping session alive", _c67)

    def _c68():
        conn = _fresh_db()
        _run_case("C68a", conn, "v_surya", "Mujhe price change karna hai")
        r2, d = _run_case("C68b", conn, "v_surya", "Help")
        assert "dap" in r2.lower() and d["session_state_after"] == "awaiting_missing_field"
        conn.close()
        return r2
    check("C68", "Controls", "Mujhe price change karna hai -> Help", "help (mid-flow)", "dap", "Explains current prompt without wiping pending state", _c68)

    def _c69():
        conn = _fresh_db()
        _run_case("C69a", conn, "v_surya", "DAP 1410 krdo")
        r2, d = _run_case("C69b", conn, "v_surya", "Start again")
        assert d["session_state_after"] == "idle" and conn.execute("SELECT price_per_bag FROM listings WHERE vendor_id='v_surya'").fetchone()[0] == 1330
        conn.close()
        return r2
    check("C69", "Controls", "DAP 1410 krdo -> Start again", "start_again", "idle", "Resets pending draft cleanly preserving DB", _c69)

    def _c70():
        conn = _fresh_db()
        _run_case("C70a", conn, "v_surya", "DAP 1410 krdo", now=T0)
        r2, d = _run_case("C70b", conn, "v_surya", "haan", now=T0 + timedelta(minutes=11))
        assert "khatam" in r2.lower() or "expired" in r2.lower()
        assert conn.execute("SELECT price_per_bag FROM listings WHERE vendor_id='v_surya'").fetchone()[0] == 1330
        conn.close()
        return r2
    check("C70", "Controls", "DAP 1410 krdo -> haan (+11m expired)", "yes (expired)", "expired", "Rejects stale confirm after 10m TTL", _c70)

    # === 8. Ambiguous, Incomplete & Invalid Messages (C71-C80) ===
    def _c71():
        conn = _fresh_db()
        r_miss, d1 = _run_case("C71a", conn, "v_surya", "mujhe mere bag ka price change krna hai")
        r_unsup, d2 = _run_case("C71b", conn, "v_surya", "zinc sulphate 50 bag hai Lucknow")
        assert "unknown_product" not in d1["missing_or_ambiguous"]["notes"]
        assert "unknown_product" in d2["missing_or_ambiguous"]["notes"] and "supported" in r_unsup.lower()
        conn.close()
        return r_unsup
    check("C71", "Ambiguous & Invalid", "missing product vs 'zinc sulphate 50 bag hai Lucknow'", "distinguish", "unknown_product", "Distinguishes omitted vs unsupported products", _c71)

    def _c72():
        conn = _fresh_db()
        r1, d1 = _run_case("C72a", conn, "v_surya", "DAP ka kuch karna hai")
        assert "1. rate check" in r1.lower() and "purchase" not in r1.lower() and d1["session_state_after"] == "awaiting_intent_choice"
        r2, d2 = _run_case("C72b", conn, "v_surya", "1")
        assert "1330" in r2 and d2["session_state_after"] == "idle"
        conn.close()
        return r2
    check("C72", "Ambiguous & Invalid", "Vendor: 'DAP ka kuch karna hai' -> '1'", "unknown -> price_check", "dap", "Role-gated fallback (no buy option for vendor-only), runs DAP check on '1'", _c72)

    def _c73():
        conn = _fresh_db()
        r1, _ = _run_case("C73a", conn, "b_lko", "DAP ka kuch karna hai")
        assert "1. rate check" in r1.lower() and "2. purchase" in r1.lower() and "update" not in r1.lower()
        r2, _ = _run_case("C73b", conn, "b_lko", "2")
        assert "kitne bag" in r2.lower()
        conn.close()
        return r2
    check("C73", "Ambiguous & Invalid", "Buyer: 'DAP ka kuch karna hai' -> '2'", "unknown -> buy", "dap", "Shows only buyer options, preserves DAP into buy flow", _c73)

    def _c74():
        conn = _fresh_db()
        r1, _ = _run_case("C74", conn, "b_lko", "Need 50 bags DAP in Aligarh")
        assert "district" in r1.lower() and "deal" not in r1.lower()
        conn.close()
        return r1
    check("C74", "Ambiguous & Invalid", "Need 50 bags DAP in Aligarh", "buy", "unknown_location", "Clarifies unsupported UP district instead of profile fallback", _c74)

    def _c75():
        conn = _fresh_db()
        r1, _ = _run_case("C75", conn, "b_agr", "Need 50 bags DAP in Agra")
        assert "kanpur" in r1.lower() and "1370" in r1
        conn.close()
        return r1
    check("C75", "Ambiguous & Invalid", "Agra Buyer: Need 50 bags DAP in Agra", "buy", "dap, 50, agra", "Falls back to nearest cluster Kanpur with distance", _c75)

    def _c76():
        conn = _fresh_db()
        r1, _ = _run_case("C76", conn, "v_surya", "DAP 420 kg kar do")
        assert "8 (400kg)" in r1 and "9 (450kg)" in r1
        conn.close()
        return r1
    check("C76", "Ambiguous & Invalid", "DAP 420 kg kar do", "update", "fractional 8.4", "Refuses silent flooring of fractional kg bags", _c76)

    def _c77():
        conn = _fresh_db()
        r1, d = _run_case("C77", conn, "v_surya", "DAP 50 bag bechna hai aur chahiye bhi Lucknow")
        assert d["detected_intent"] == "unknown" and "ambiguous_intent" in d["missing_or_ambiguous"]["notes"]
        conn.close()
        return r1
    check("C77", "Ambiguous & Invalid", "DAP 50 bag bechna hai aur chahiye bhi Lucknow", "unknown", "ambiguous_intent", "Catches contradictory buy+sell and avoids booking", _c77)

    def _c78():
        conn = _fresh_db()
        r1, _ = _run_case("C78", conn, "v_surya", "400 kg hai Lucknow")
        assert "product" in r1.lower() and "dap" in r1.lower()
        conn.close()
        return r1
    check("C78", "Ambiguous & Invalid", "400 kg hai Lucknow", "listing / pack_size_unknown", "400 kg, lucknow", "Refuses guessing 50kg when product is absent", _c78)

    def _c79():
        conn = _fresh_db()
        r1, _ = _run_case("C79", conn, "b_lko", "100 bag DAP chahiye")
        dup, d_dup = handle_message_with_trace(conn, "b_lko", "100 bag DAP chahiye", "conv_C79", CFG, now=T0)
        assert dup == [] and d_dup["validation_result"] == "duplicate_msg_id_ignored"
        conn.close()
        return r1
    check("C79", "Ambiguous & Invalid", "Duplicate msg_id replay", "idempotent", "msg_id", "Ignores duplicate webhook delivery cleanly", _c79)

    def _c80():
        conn = _fresh_db()
        r1, d = _run_case("C80", conn, "b_lko", "Need 50 bags DAP in Lucknow")
        assert d["processing_time_ms"] >= 0 and d["matching_breakdown"] is not None
        assert "vendor_id" not in str(d["matching_breakdown"]) and "surya" not in r1.lower()
        conn.close()
        return r1
    check("C80", "Ambiguous & Invalid", "Diagnostics privacy + timing check", "buy", "dap, 50, lucknow", "Measures real compute ms without leaking pre-deal vendor names", _c80)

    return records


def test_practical_eighty_scenario_conversation_matrix() -> None:
    """Verify all 80 practical multi-turn conversation scenarios pass with real DB checks."""
    results = run_all_conversation_scenarios()
    assert len(results) == 80
    assert all(r["status"] == "PASS" for r in results)
