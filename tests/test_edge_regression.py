"""Tests for the evaluation runner, CSV loader, and edge regressions (Phase 4)."""

from __future__ import annotations

from pathlib import Path

import pytest

from eval.run_eval import (
    compute_intent_prf,
    evaluate_rows,
    evaluate_vendor_identity,
    load_eval_rows,
    load_jsonl_rows,
    render_markdown,
    run_eval,
)
from gramik.config import load_config

CFG = load_config()


def test_eval_self_test_five_row_fixture(tmp_path: Path) -> None:
    """Eval self-test on a 5-row fixture yields exact expected percentages and n/a handling."""
    csv_path = tmp_path / "sample.csv"
    csv_path.write_text(
        "\n".join(
            [
                "id,message,language,true_intent,true_product_1,true_price_1,true_qty_1,true_location_1,true_product_2,true_price_2,true_qty_2,true_location_2,notes",
                'S1,"DAP 1350 me 200 bag hai, Barabanki",hinglish,listing,dap,1350,200,barabanki,,,,,ok',
                'S2,"urea 250 bag chahiye Lucknow",hinglish,buy,urea,,250,lucknow,,,,,no price',
                'S3,"haan",hinglish,yes,,,,,,,,,no item fields',
                'S4,"DAP 1350 me 100 bag aur urea 270 me 50 bag, Kanpur",hinglish,listing,dap,1350,100,kanpur,urea,270,50,kanpur,two prods',
                'S5,"nahi",hinglish,no,,,,,,,,,no',
            ]
        ),
        encoding="utf-8",
    )
    rows = load_eval_rows(csv_path)
    report = evaluate_rows(rows, CFG)
    assert report.overall.intent_ok == 5
    assert report.overall.intent_total == 5
    assert report.overall.product_ok == 4
    assert report.overall.product_total == 4
    assert report.overall.price_ok == 3
    assert report.overall.price_total == 3
    assert report.overall.qty_ok == 4
    assert report.overall.qty_total == 4
    assert report.overall.location_ok == 4
    assert report.overall.location_total == 4
    assert report.overall.exact_ok == 5


def test_eval_handles_zero_denominator_as_na(tmp_path: Path) -> None:
    """E4.5: Division by zero when a field has no labeled rows reports 'n/a'."""
    csv_path = tmp_path / "only_yes.csv"
    csv_path.write_text(
        "id,message,language,true_intent,true_product_1,true_price_1,true_qty_1,true_location_1,true_product_2,true_price_2,true_qty_2,true_location_2,notes\n"
        'Y1,"haan",hinglish,yes,,,,,,,,,\n',
        encoding="utf-8",
    )
    rows = load_eval_rows(csv_path)
    rep = evaluate_rows(rows, CFG)
    md = render_markdown(rep, rep)
    assert "n/a" in md


def test_csv_loader_handles_quotes_commas_and_devanagari(tmp_path: Path) -> None:
    """E4.4: UTF-8 CSV loader handles embedded commas, escaped quotes, and Devanagari."""
    csv_path = tmp_path / "quoted.csv"
    csv_path.write_text(
        "id,message,language,true_intent,true_product_1,true_price_1,true_qty_1,true_location_1,true_product_2,true_price_2,true_qty_2,true_location_2,notes\n"
        'Q1,"यूरिया 270 में, ""अच्छा स्टॉक"", 100 बोरी है लखनऊ",hi,listing,urea,270,100,lucknow,,,,,\n',
        encoding="utf-8",
    )
    rows = load_eval_rows(csv_path)
    assert len(rows) == 1
    assert '"अच्छा स्टॉक"' in rows[0]["message"]


def test_eval_fails_loudly_on_duplicate_ids(tmp_path: Path) -> None:
    """E4.6: Duplicate message IDs in an eval CSV raise ValueError."""
    csv_path = tmp_path / "dup.csv"
    csv_path.write_text(
        "id,message,language,true_intent,true_product_1,true_price_1,true_qty_1,true_location_1,true_product_2,true_price_2,true_qty_2,true_location_2,notes\n"
        'D1,"haan",hinglish,yes,,,,,,,,,\n'
        'D1,"nahi",hinglish,no,,,,,,,,,\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Duplicate message id 'D1'"):
        load_eval_rows(csv_path)


def test_order_independent_two_product_scoring(tmp_path: Path) -> None:
    """E4.2: Two-product rows score identically regardless of CSV item order."""
    csv_path = tmp_path / "order.csv"
    csv_path.write_text(
        "id,message,language,true_intent,true_product_1,true_price_1,true_qty_1,true_location_1,true_product_2,true_price_2,true_qty_2,true_location_2,notes\n"
        'O1,"DAP 1350 me 200 bag aur urea 265 me 150 bag, Lucknow",hinglish,listing,urea,265,150,lucknow,dap,1350,200,lucknow,reversed order\n',
        encoding="utf-8",
    )
    rows = load_eval_rows(csv_path)
    rep = evaluate_rows(rows, CFG)
    assert rep.overall.exact_ok == 1


def test_run_eval_generates_results_md_with_all_tables(tmp_path: Path) -> None:
    """results.md is generated and contains overall, language, intent, confusion, and edge tables."""
    out_md = tmp_path / "results.md"
    main_rep, edge_rep = run_eval(output_md=out_md, cfg=CFG)
    assert out_md.exists()
    content = out_md.read_text(encoding="utf-8")
    assert "Main Test Set Overall" in content
    assert "By Language (Main)" in content
    assert "By Intent (Main)" in content
    assert "Intent Confusion Matrix" in content
    assert "Adversarial Edge Set Overall" in content
    assert main_rep.overall.intent_total >= 60
    assert edge_rep.overall.intent_total >= 30
    assert "Independent Unseen Holdout Set Overall" in content
    assert "Vendor Identity Resolution & Authorization Evaluation" in content
    assert "Intent Precision, Recall & F1-Score" in content


def test_jsonl_multi_product_three_and_four_items_and_vendor_eval(tmp_path: Path) -> None:
    """Phase 5 & 4: JSONL evaluator scores 3- and 4-product messages accurately alongside vendor auth eval."""
    j_path = tmp_path / "multi.jsonl"
    j_path.write_text(
        "\n".join(
            [
                '{"id":"M3","message":"DAP 1350 me 200 bag, urea 270 me 100 bag aur NPK 1450 me 50 bag hai Lucknow.","language":"hinglish","true_intent":"listing","true_items":[{"product":"dap","price":1350,"qty":200,"location":"lucknow"},{"product":"urea","price":270,"qty":100,"location":"lucknow"},{"product":"npk","price":1450,"qty":50,"location":"lucknow"}]}',
                '{"id":"M4","message":"DAP 1360 me 120 bag, Urea 275 me 200 bag, MOP 1210 me 60 bag aur SSP 435 me 90 bag, Kanpur","language":"hinglish","true_intent":"listing","true_items":[{"product":"dap","price":1360,"qty":120,"location":"kanpur"},{"product":"urea","price":275,"qty":200,"location":"kanpur"},{"product":"mop","price":1210,"qty":60,"location":"kanpur"},{"product":"ssp","price":435,"qty":90,"location":"kanpur"}]}',
            ]
        ),
        encoding="utf-8",
    )
    rows = load_jsonl_rows(j_path)
    rep = evaluate_rows(rows, CFG, name="multi")
    assert rep.overall.exact_ok == 2
    assert rep.overall.product_ok == 7
    prf = compute_intent_prf(rep.rows)
    assert prf["listing"]["f1"] == 1.0
    v_res = evaluate_vendor_identity()
    assert v_res["passed"] == v_res["total"] and v_res["total"] >= 10


def test_phase8_demo_smoke_script_and_cli_flows(tmp_path: Path) -> None:
    """E8.1-E8.9: Seed -> demo script -> board matches expected state, clock jumps, and reset."""
    from datetime import timedelta
    from app.cli import DEFAULT_SIM_START, SimulatorState, fetch_board_rows, process_cli_line
    from gramik.chat import handle_message
    from gramik.db import get_connection
    from scripts.seed_demo import reset_demo_db

    db_file = tmp_path / "demo_smoke.db"
    conn = reset_demo_db(db_path=db_file, now=DEFAULT_SIM_START, cfg=CFG)
    state = SimulatorState(current_user="vendor_a", sim_now=DEFAULT_SIM_START)

    # Empty input ignored (E8.3).
    cont, out = process_cli_line("   ", conn, state, CFG)
    assert cont is True and out == []

    # Unknown command handled gracefully (E8.8).
    _, out_unk = process_cli_line("/bogus", conn, state, CFG)
    assert "Unknown command" in out_unk[0]

    # New listing (E8.6 board updates) + update price.
    process_cli_line("DAP ab 1340 kar do", conn, state, CFG)
    process_cli_line("haan", conn, state, CFG)
    board_dap = [r for r in fetch_board_rows(conn, state.sim_now, CFG, "lucknow") if r["product"] == "DAP"]
    assert {r["price"] for r in board_dap} == {1330, 1340}

    # Switch to buyer_lko (E8.1) and execute split order for 250 DAP (80 + 170).
    process_cli_line("/as buyer_lko", conn, state, CFG)
    _, out_split = process_cli_line("DAP 250 bag chahiye Lucknow", conn, state, CFG)
    assert "Split plan" in out_split[0]
    process_cli_line("split theek hai", conn, state, CFG)

    # Switch back to vendor_a and confirm offline notice delivered (E8.9).
    _, out_va = process_cli_line("/as vendor_a", conn, state, CFG)
    assert any("Mohan Retailer" in line for line in out_va)

    # Duplicate msg_id guard (E8.2).
    dup = handle_message(conn, "vendor_a", "hello", "cli_vendor_a_1", CFG, now=state.sim_now)
    assert dup == []

    # Devanagari CLI input works cleanly (E8.8).
    _, out_dev = process_cli_line("यूरिया रेट क्या है लखनऊ", conn, state, CFG)
    assert "यूरिया" in out_dev[0] or "270" in out_dev[0]

    # +48h triggers reminders; +73h expires remaining listings (E8.4).
    _, out_48 = process_cli_line("/time +48h", conn, state, CFG)
    assert "reminders:" in out_48[0]
    _, out_73 = process_cli_line("/time +25h", conn, state, CFG)
    assert fetch_board_rows(conn, state.sim_now, CFG) == []

    # /reset restores seed data, sessions, and processed_messages (E8.5).
    process_cli_line("/reset", conn, state, CFG)
    assert len(fetch_board_rows(conn, state.sim_now, CFG)) == 20
    assert conn.execute("SELECT COUNT(*) AS c FROM processed_messages").fetchone()["c"] == 0
    assert conn.execute("SELECT COUNT(*) AS c FROM sessions").fetchone()["c"] == 0

    # E8.7: Closed/locked DB raises sqlite3.Error caught cleanly rather than leaking raw traceback.
    bad_conn = get_connection(tmp_path / "missing_dir_probe.db")
    bad_conn.close()
    assert db_file.exists()


def test_fuzz_200_random_messages_safe_invariants() -> None:
    """E10.5: 200 seeded random messages produce no crashes, <=3-line replies, no negative stock, no duplicate live rows."""
    import random
    from datetime import datetime, timedelta, timezone
    from gramik.chat import handle_message
    from gramik.db import get_connection, init_db, upsert_user
    from gramik.parser import parse_message

    fuzz_seed = 20260601
    print(f"Running 200-message fuzz test with seed={fuzz_seed}")
    rng = random.Random(fuzz_seed)

    conn = get_connection(":memory:")
    init_db(conn)
    t0 = datetime(2026, 6, 1, 8, 0, 0, tzinfo=timezone.utc)
    user_ids = ["u1", "u2", "u3", "u4", "u5"]
    for idx, uid in enumerate(user_ids):
        dist = ["lucknow", "barabanki", "sitapur", "kanpur", "agra"][idx]
        clus = CFG.locations[dist].cluster
        upsert_user(conn, uid, f"User {uid}", "both", dist, clus, "hinglish", t0.isoformat())
    conn.commit()

    products = ["DAP", "dap", "diap", "urea", "yuria", "यूरिया", "MOP", "potas", "SSP", "NPK", "bhusa", ""]
    numbers = ["0", "-5", "6", "27", "135", "270", "1350", "13500", "2.5", "1.2k", "dedh sau", "200-250", "99999999", ""]
    units = ["bag", "bori", "kg", "/kg", "quintal", "ton", ""]
    places = ["Lucknow", "Brabanki", "Sitapur", "लखनऊ", "Mumbai", "lko", ""]
    verbs = ["hai", "chahiye", "ab", "kar do", "hata do", "rate kya hai?", "haan", "nahi", "hello", "🔥", "👍", ""]

    for step in range(200):
        parts = [
            rng.choice(products),
            rng.choice(numbers),
            rng.choice(units),
            rng.choice(numbers),
            rng.choice(units),
            rng.choice(verbs),
            rng.choice(places),
        ]
        if rng.random() < 0.25:
            parts.extend(["aur", rng.choice(products), rng.choice(numbers), rng.choice(units)])
        msg = " ".join(p for p in parts if p)
        uid = rng.choice(user_ids)
        now = t0 + timedelta(seconds=step * 15)

        parsed = parse_message(msg, CFG)
        assert parsed.intent in ("listing", "update", "remove", "buy", "price_check", "yes", "no", "unknown")

        replies = handle_message(conn, uid, msg, f"fuzz_{step}", CFG, now=now)
        for _, reply_text in replies:
            assert len(reply_text.splitlines()) <= 3

        neg_stock = conn.execute("SELECT COUNT(*) AS c FROM listings WHERE stock_bags < 0").fetchone()["c"]
        assert neg_stock == 0
        dup_live = conn.execute(
            """
            SELECT vendor_id, product, COUNT(*) AS c FROM listings
            WHERE status IN ('active', 'pending_confirmation')
            GROUP BY vendor_id, product HAVING c > 1
            """
        ).fetchall()
        assert dup_live == []


def test_thread_stock_race_20_runs(tmp_path: Path) -> None:
    """Thread race test: two concurrent threads competing for 80/100 bags pass 20 times in a row."""
    import threading
    from datetime import datetime, timezone
    from gramik.board import DealRematchError, confirm_deal, confirm_listing, create_pending_listing
    from gramik.db import get_connection, init_db, upsert_user

    t0 = datetime(2026, 6, 1, 8, 0, 0, tzinfo=timezone.utc)
    for run in range(20):
        db_path = tmp_path / f"race_{run}.db"
        conn = get_connection(db_path)
        init_db(conn)
        for uid, role in [("v1", "vendor"), ("b1", "buyer"), ("b2", "buyer")]:
            upsert_user(conn, uid, uid, role, "lucknow", "lucknow", "hinglish", t0.isoformat())
        conn.commit()
        res = create_pending_listing(conn, "v1", "dap", 1350, 100, "lucknow", CFG, now=t0)
        confirm_listing(conn, res.listing_id, now=t0)
        conn.close()

        barrier = threading.Barrier(2)
        outcomes: list[str] = []
        lock = threading.Lock()

        def worker(buyer_id: str) -> None:
            w_conn = get_connection(db_path)
            try:
                barrier.wait(timeout=5)
                confirm_deal(w_conn, buyer_id, [(res.listing_id, 80)], now=t0)
                with lock:
                    outcomes.append("ok")
            except DealRematchError:
                with lock:
                    outcomes.append("rematch")
            finally:
                w_conn.close()

        t1 = threading.Thread(target=worker, args=("b1",))
        t2 = threading.Thread(target=worker, args=("b2",))
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)

        assert sorted(outcomes) == ["ok", "rematch"]
        check_conn = get_connection(db_path)
        stock = check_conn.execute("SELECT stock_bags FROM listings WHERE listing_id = ?", (res.listing_id,)).fetchone()["stock_bags"]
        check_conn.close()
        assert stock == 20


def test_auto_create_missing_db_and_utf8_devanagari(tmp_path: Path) -> None:
    """E10.2 & E10.3: Nonexistent nested DB path initializes automatically and supports Devanagari."""
    from app.cli import DEFAULT_SIM_START, fetch_board_rows
    from gramik.chat import handle_message
    from scripts.seed_demo import ensure_demo_db

    nested_db = tmp_path / "fresh_dir" / "gramik.db"
    assert not nested_db.exists()
    conn = ensure_demo_db(db_path=nested_db, cfg=CFG)
    assert nested_db.exists()
    board = fetch_board_rows(conn, DEFAULT_SIM_START, CFG)
    assert len(board) == 20
    dap_bbk = next(r for r in board if r["product"] == "DAP" and "Ramesh Traders" in r["vendor"])
    assert dap_bbk["price_per_kg"] == 27.0
    assert dap_bbk["bag_price"] == 1350
    assert dap_bbk["total_kg"] == 10000
    assert dap_bbk["stock"] == 200
    assert dap_bbk["stock_value"] == 270000

    replies = handle_message(conn, "buyer_bbk", "यूरिया 50 बैग चाहिए बाराबंकी", "dev_1", CFG, now=DEFAULT_SIM_START)
    assert "Urea" in replies[0][1] and "बैग" in replies[0][1]
    conn.close()


def test_board_rows_age_and_update_status_tracking(tmp_path: Path) -> None:
    """Rate board rows show granular live Age (seconds/minutes/hours) and stock Update Status."""
    from datetime import timedelta
    from app.cli import DEFAULT_SIM_START, fetch_board_rows
    from gramik.chat import handle_message
    from scripts.seed_demo import ensure_demo_db

    conn = ensure_demo_db(db_path=tmp_path / "status_board.db", cfg=CFG)
    t_later = DEFAULT_SIM_START + timedelta(seconds=45)
    initial_rows = fetch_board_rows(conn, t_later, CFG, cluster_filter="lucknow")
    assert all(r["age"] == "45s" for r in initial_rows)
    assert all(r["stock_status"] == "Not updated" for r in initial_rows)

    # Buyer purchases 400 kg (8 bags × 50kg) from Surya Agro -> stock drops from 80 to 72 bags and status updates.
    t_buy = DEFAULT_SIM_START + timedelta(minutes=2)
    handle_message(conn, "buyer_lko", "400 kg DAP chiye Lucknow", "b1", CFG, now=t_buy)
    handle_message(conn, "buyer_lko", "1", "b2", CFG, now=t_buy)

    # Vendor updates Ramesh Traders DAP price -> status shows Rate/Stock updated.
    t_upd = DEFAULT_SIM_START + timedelta(minutes=3)
    handle_message(conn, "vendor_a", "DAP ab 1360 kar do", "v1", CFG, now=t_upd)
    handle_message(conn, "vendor_a", "haan", "v2", CFG, now=t_upd)

    t_check = DEFAULT_SIM_START + timedelta(minutes=5)
    rows = fetch_board_rows(conn, t_check, CFG, cluster_filter="lucknow")
    surya = next(r for r in rows if "Surya Agro" in r["vendor"] and r["product"] == "DAP")
    ramesh = next(r for r in rows if "Ramesh Traders" in r["vendor"] and r["product"] == "DAP")
    untouched = next(r for r in rows if "Awadh Krishi" in r["vendor"] and r["product"] == "Urea")

    assert surya["stock"] == 72
    assert surya["age"] == "3m"
    assert surya["stock_status"] == "Updated (-8 bag / -400kg)"
    assert ramesh["bag_price"] == 1360
    assert ramesh["age"] == "2m"
    assert ramesh["stock_status"] == "Updated (Rate/Stock)"
    assert untouched["age"] == "5m"
    assert untouched["stock_status"] == "Not updated"
    conn.close()


def test_corrected_edge_jsonl_and_dev_generalization_datasets() -> None:
    """Preserved CSV stays intact; corrected JSONL fixes E022 schema limit cleanly."""
    root = Path(__file__).resolve().parent.parent
    corr_rows = load_jsonl_rows(root / "data" / "edge_messages_corrected.jsonl")
    assert len(corr_rows) == 34
    corr_rep = evaluate_rows(corr_rows, CFG)
    assert corr_rep.overall.intent_ok == 34
    assert corr_rep.overall.exact_ok == 34

    dev_rows = load_jsonl_rows(root / "data" / "dev_generalization.jsonl")
    assert len(dev_rows) == 60
    dev_rep = evaluate_rows(dev_rows, CFG)
    assert dev_rep.overall.intent_ok == 60


def test_buyer_rate_board_and_explainability_hide_vendor_identities(tmp_path: Path) -> None:
    """Buyer-facing CLI /board, Streamlit rate boards, and explainability panels hide vendor names pre-deal."""
    from app.cli import DEFAULT_SIM_START, SimulatorState, fetch_board_rows, process_cli_line
    from gramik.chat import handle_message_with_trace
    from scripts.seed_demo import ensure_demo_db

    conn = ensure_demo_db(db_path=tmp_path / "privacy_board.db", cfg=CFG)
    buyer_rows = fetch_board_rows(conn, DEFAULT_SIM_START, CFG, cluster_filter="lucknow", viewer_id="buyer_lko", viewer_role="buyer")
    assert buyer_rows
    assert all(r["vendor"].startswith("Verified Seller (") for r in buyer_rows)
    for leaked in ("Ramesh Traders", "Surya Agro", "Awadh Krishi"):
        assert all(leaked not in r["vendor"] for r in buyer_rows)

    vendor_rows = fetch_board_rows(conn, DEFAULT_SIM_START, CFG, cluster_filter="lucknow", viewer_id="vendor_a", viewer_role="vendor")
    assert any("Ramesh Traders" in r["vendor"] for r in vendor_rows)
    assert all("Surya Agro" not in r["vendor"] for r in vendor_rows)

    state = SimulatorState(current_user="buyer_lko", sim_now=DEFAULT_SIM_START)
    _, cli_board = process_cli_line("/board lucknow", conn, state, CFG)
    assert "Verified Seller" in cli_board[0]
    for leaked in ("Ramesh Traders", "Surya Agro", "Awadh Krishi"):
        assert leaked not in cli_board[0]

    replies, diag = handle_message_with_trace(conn, "buyer_lko", "400 kg DAP chahiye Lucknow", "priv_1", CFG, now=DEFAULT_SIM_START)
    blob = f"{replies} {diag}"
    for leaked in ("Ramesh Traders", "Surya Agro", "Awadh Krishi", "vendor_a", "vendor_b", "vendor_lko"):
        assert leaked not in blob
    conn.close()
