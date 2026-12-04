"""Streamlit WhatsApp-style trading simulator with Gramik theme, quick actions, and explainability."""

from __future__ import annotations

import importlib
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import streamlit as st

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import app.cli as _cli_mod
import gramik.board as _board_mod
import gramik.chat as _chat_mod
import gramik.db as _db_mod
import gramik.lang as _lang_mod
import gramik.parser as _parser_mod
import gramik.templates as _tpl_mod
import scripts.seed_demo as _seed_mod

# Reload local modules on Streamlit reruns so edits take effect without restarting the process.
for _mod in (_db_mod, _board_mod, _lang_mod, _parser_mod, _tpl_mod, _chat_mod, _seed_mod, _cli_mod):
    importlib.reload(_mod)

from app.cli import DEFAULT_SIM_START, advance_clock, fetch_board_rows
from gramik.chat import get_pending_notices, handle_message_with_trace
from gramik.config import ConfigError, load_config
from scripts.seed_demo import ensure_demo_db, reset_demo_db

EVAL_RESULTS_PATH = ROOT_DIR / "eval" / "results.md"

CUSTOM_CSS = """
<style>
  .gramik-banner {
    background: linear-gradient(135deg, #1E5631 0%, #2E7D32 100%);
    color: #FFFFFF;
    padding: 0.9rem 1.2rem;
    border-radius: 10px;
    margin-bottom: 0.8rem;
  }
  .gramik-role-pill {
    display: inline-block;
    background: rgba(255, 255, 255, 0.2);
    color: #FFFFFF;
    padding: 0.15rem 0.65rem;
    border-radius: 999px;
    font-size: 0.82rem;
    font-weight: 600;
    margin-left: 0.5rem;
  }
  .gramik-subtext {
    font-size: 0.88rem;
    opacity: 0.92;
    margin-top: 0.25rem;
  }
</style>
"""


def _init_session_state() -> None:
    """Initialize persistent Streamlit UI state across reruns."""
    if "sim_now" not in st.session_state:
        st.session_state["sim_now"] = DEFAULT_SIM_START
    if "last_real_tick" not in st.session_state:
        st.session_state["last_real_tick"] = datetime.now(timezone.utc)
    if "chat_histories" not in st.session_state:
        st.session_state["chat_histories"] = {}
    if "msg_seq" not in st.session_state:
        st.session_state["msg_seq"] = 0
    if "last_diag_by_user" not in st.session_state:
        st.session_state["last_diag_by_user"] = {}
    if "last_clock_status" not in st.session_state:
        st.session_state["last_clock_status"] = ""


def _sync_sim_clock() -> datetime:
    """Advance simulated clock by real elapsed seconds so Age updates automatically."""
    now_real = datetime.now(timezone.utc)
    last_tick: datetime = st.session_state.get("last_real_tick", now_real)
    elapsed = now_real - last_tick
    if elapsed.total_seconds() > 0:
        st.session_state["sim_now"] = st.session_state["sim_now"] + elapsed
        st.session_state["last_real_tick"] = now_real
    return st.session_state["sim_now"]


def _append_message(user_id: str, role: str, text: str) -> None:
    """Append a message to a specific user's isolated chat history."""
    histories: dict[str, list[dict[str, str]]] = st.session_state["chat_histories"]
    histories.setdefault(user_id, []).append({"role": role, "text": text})


def _drain_notices_into_history(conn: sqlite3.Connection, user_id: str) -> None:
    """Deliver queued outbound notices (deals, 48h reminders) into the user's chat window."""
    for notice in get_pending_notices(conn, user_id, mark_delivered=True):
        _append_message(user_id, "assistant", f"🔔 {notice}")


def _process_user_input(conn: sqlite3.Connection, user_id: str, prompt_text: str, cfg: object) -> None:
    """Send a real chat or quick-action message through handle_message_with_trace."""
    cleaned = prompt_text.strip()
    if not cleaned:
        return
    st.session_state["msg_seq"] += 1
    msg_id = f"st_{user_id}_{st.session_state['msg_seq']}"
    _append_message(user_id, "user", cleaned)
    replies, diag = handle_message_with_trace(conn, user_id, cleaned, msg_id, cfg, now=st.session_state["sim_now"])
    st.session_state["last_diag_by_user"][user_id] = diag
    for recipient, reply_text in replies:
        if recipient == user_id:
            _append_message(user_id, "assistant", reply_text)
        else:
            st.toast("Seller deal notice queued.")


def _load_active_session_snapshot(conn: sqlite3.Connection, user_id: str) -> tuple[str, dict[str, Any]]:
    """Read current user's session state safely for structured UI cards."""
    import json

    row = conn.execute("SELECT state, pending_json FROM sessions WHERE user_id = ?", (user_id,)).fetchone()
    if row is None:
        return "idle", {}
    try:
        return str(row["state"]), json.loads(str(row["pending_json"] or "{}"))
    except ValueError:
        return "idle", {}


def main() -> None:
    """Render the Gramik Streamlit trading simulator."""
    st.set_page_config(page_title="Gramik Trading Assistant", page_icon="🌾", layout="wide")
    st.markdown(CUSTOM_CSS, unsafe_allow_html=True)
    _init_session_state()

    try:
        cfg = load_config()
    except ConfigError as exc:
        st.error(f"Configuration error: {exc}")
        return

    try:
        conn = ensure_demo_db(cfg=cfg)
    except sqlite3.Error as exc:
        st.error(f"Database unavailable or locked: {exc}")
        return

    try:
        _render_app(conn, cfg)
    finally:
        conn.close()


@st.fragment(run_every=10)
def _render_sidebar_live_board(
    cfg: object,
    chosen_cluster: str,
    viewer_id: str | None = None,
    viewer_role: str | None = None,
) -> None:
    """Auto-refreshing sidebar clock & compact rate board with buyer vendor anonymity."""
    sim_now = _sync_sim_clock()
    st.caption(f"Live Board Clock: {sim_now.strftime('%Y-%m-%d %H:%M:%S UTC')}")
    fconn = ensure_demo_db(cfg=cfg)
    try:
        board_rows = fetch_board_rows(
            fconn,
            sim_now,
            cfg,
            cluster_filter=chosen_cluster,
            viewer_id=viewer_id,
            viewer_role=viewer_role,
        )
        if board_rows:
            compact_rows = [
                {
                    "product": r["product"],
                    "pack": r["pack"],
                    "vendor": r["vendor"].split(" (")[0],
                    "₹/kg": f"₹{r['price_per_kg']}",
                    "bag ₹": f"₹{r['price']}",
                    "stock (kg)": f"{r['total_kg']:,}kg",
                    "age": r["age"],
                    "status": r["stock_status"],
                }
                for r in board_rows
            ]
            st.dataframe(compact_rows, hide_index=True, width="stretch")
        else:
            st.info("No active listings in this cluster.")
    except sqlite3.Error as exc:
        st.error(f"Failed to load rate board: {exc}")
    finally:
        fconn.close()


@st.fragment(run_every=10)
def _render_full_rate_board(
    cfg: object,
    chosen_cluster: str,
    viewer_id: str | None = None,
    viewer_role: str | None = None,
) -> None:
    """Auto-refreshing full Rate Card tab with ₹/kg, pack sizes, expiry countdown, Age, and buyer anonymity."""
    sim_now = _sync_sim_clock()
    st.subheader("Live Cluster Rate Board (₹/kg Primary • Product-Specific Bag Size)")
    if viewer_role == "buyer":
        st.caption(f"Auto-updating every 10s • Clock: {sim_now.strftime('%Y-%m-%d %H:%M:%S UTC')} • Vendor names hidden until deal confirmation")
    else:
        st.caption(f"Auto-updating every 10s • Clock: {sim_now.strftime('%Y-%m-%d %H:%M:%S UTC')} • Peer vendor names hidden until deal confirmation")
    fconn = ensure_demo_db(cfg=cfg)
    try:
        all_rows = fetch_board_rows(
            fconn,
            sim_now,
            cfg,
            cluster_filter=chosen_cluster,
            viewer_id=viewer_id,
            viewer_role=viewer_role,
        )
        prod_filter = st.selectbox("Filter by product", options=["All"] + sorted({r["product"] for r in all_rows}))
        filtered_rows = [r for r in all_rows if prod_filter == "All" or r["product"] == prod_filter]
        total_kg = sum(r["total_kg"] for r in filtered_rows)
        total_bags = sum(r["stock"] for r in filtered_rows)
        total_val = sum(r["stock_value"] for r in filtered_rows)
        updated_cnt = sum(1 for r in filtered_rows if r.get("stock_status", "Not updated") != "Not updated")
        m1, m2, m3, m4, m5 = st.columns(5)
        m1.metric("Active Listings", len(filtered_rows))
        m2.metric("Updated Stocks", f"{updated_cnt}/{len(filtered_rows)}")
        m3.metric("Total Stock (kg)", f"{total_kg:,} kg")
        m4.metric("Total Bags", f"{total_bags:,}")
        m5.metric("Total Stock Value", f"₹{total_val:,}")
        if filtered_rows:
            display_rows = [
                {
                    "Product": r["product"],
                    "Cluster": r["cluster"].title(),
                    "Vendor": r["vendor"],
                    "Pack": r["pack"],
                    "₹ / kg": f"₹{r['price_per_kg']:.2f}/kg",
                    "Bag Rate": f"₹{r['price']}",
                    "Stock (kg)": f"{r['total_kg']:,} kg",
                    "Bags": r["stock"],
                    "Stock Value": f"₹{r['stock_value']:,}",
                    "Status": r.get("status", "active"),
                    "Expires In": r.get("expires_in", "-"),
                    "Age": r["age"],
                    "Update Status": r["stock_status"],
                    "Flag": r["flag"],
                }
                for r in filtered_rows
            ]
            st.dataframe(display_rows, hide_index=True, width="stretch")
        else:
            st.info("No active listings match this filter. Switch cluster to 'All' or post a listing in Chat.")
    except sqlite3.Error as exc:
        st.error(f"Failed to load rate board: {exc}")
    finally:
        fconn.close()


def _render_contextual_cards(conn: sqlite3.Connection, user_id: str, history: list[dict[str, str]], diag: dict[str, Any] | None) -> None:
    """Render helpful update, anomaly, matching score breakdown, split-order, or deal confirmation cards."""
    cur_state, pending = _load_active_session_snapshot(conn, user_id)

    if cur_state == "awaiting_outlier_confirm" and pending.get("items"):
        it0 = pending["items"][int(pending.get("outlier_idx", 0))]
        st.warning(
            f"**Anomaly Alert (>20% Cluster Median):** {it0.get('product', '').upper()} quoted at "
            f"**₹{it0.get('price')}/bag** (Old: ₹{it0.get('orig_price') or '-'}). Reply `Haan` to confirm or `Nahi` to change."
        )
    elif cur_state == "awaiting_listing_confirm" and pending.get("is_update") and pending.get("items"):
        it0 = pending["items"][0]
        c1, c2, c3 = st.columns(3)
        old_p = it0.get("orig_price")
        new_p = it0.get("price")
        old_q = it0.get("orig_qty")
        new_q = it0.get("qty")
        c1.metric("Product & Location", f"{str(it0.get('product', '')).upper()} ({str(it0.get('location', '')).title()})")
        c2.metric("Bag Rate", f"₹{new_p}", delta=f"{int(new_p) - int(old_p):+d} vs ₹{old_p}" if old_p is not None and new_p is not None else None)
        c3.metric("Stock (Bags)", f"{new_q}", delta=f"{int(new_q) - int(old_q):+d} vs {old_q}" if old_q is not None and new_q is not None else None)

    mb = (diag or {}).get("matching_breakdown")
    if cur_state == "awaiting_buy_pick" and mb:
        if mb.get("options"):
            st.caption("Matching Explanation (Anonymous Options • Weights: 50% Price / 30% Distance / 20% Stock)")
            st.dataframe(
                [
                    {
                        "Option": f"#{o['option']}",
                        "District": str(o["district"]).title(),
                        "₹/bag": f"₹{o['price_per_bag']}",
                        "Avail Bags": o["available_bags"],
                        "Distance": f"{o['distance_km']} km",
                        "Price Score": o["price_score"],
                        "Dist Score": o["distance_score"],
                        "Stock Score": o["stock_score"],
                        "Total Score": o["total_score"],
                        "Tag": o["reason"],
                    }
                    for o in mb["options"]
                ],
                hide_index=True,
                width="stretch",
            )
        elif mb.get("legs"):
            st.caption("Split-Order Allocation Breakdown (Anonymous Vendors)")
            st.dataframe(
                [
                    {
                        "Leg": f"#{lg['leg']}",
                        "District": str(lg["district"]).title(),
                        "Allocated Bags": lg["bags"],
                        "₹/bag": f"₹{lg['price_per_bag']}",
                        "Distance": f"{lg['distance_km']} km",
                    }
                    for lg in mb["legs"]
                ],
                hide_index=True,
                width="stretch",
            )

    if history and history[-1]["role"] == "assistant":
        last_txt = history[-1]["text"]
        if any(k in last_txt for k in ("Deal confirmed!", "Deal pakki!", "डील पक्की!")):
            st.success(f"**Deal Confirmed:** {last_txt}")


def _render_explainability_panel(diag: dict[str, Any] | None) -> None:
    """Optional developer/demo panel showing exactly how Gramik Bot parsed, validated, and matched the turn."""
    with st.expander("How Gramik Bot Understood This Message", expanded=False):
        if diag is None:
            st.caption("Send any message or click a quick action to inspect deterministic rule & state diagnostics.")
            return
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Intent", str(diag.get("detected_intent", "-")))
        c2.metric("Language", str(diag.get("detected_language", "-")))
        c3.metric("State Transition", f"{diag.get('session_state_before', '-')} → {diag.get('session_state_after', '-')}")
        c4.metric("Compute Time", f"{diag.get('processing_time_ms', 0.0)} ms")

        st.markdown(
            f"- **Original Message:** `{diag.get('original_message', '')}`\n"
            f"- **Normalized Text:** `{diag.get('normalized_text', '')}`\n"
            f"- **Extracted Entities:** product=`{diag.get('extracted_product')}`, price=`{diag.get('extracted_price')}`, "
            f"qty=`{diag.get('extracted_qty')}`, location=`{diag.get('extracted_location')}`, stock_delta=`{diag.get('stock_delta')}`\n"
            f"- **Vendor Resolution & Validation:** `{diag.get('vendor_resolution', '-')}` | status=`{diag.get('validation_result', '-')}`\n"
            f"- **Missing / Notes:** `{diag.get('missing_or_ambiguous', {})}`\n"
            f"- **Response Reason:** `{diag.get('response_reason', '-')}`"
        )
        if diag.get("failure_reason"):
            st.info(f"**Rule / Clarification Explanation:** {diag['failure_reason']}")
        if diag.get("matching_breakdown"):
            st.json(diag["matching_breakdown"])


def _render_app(conn: sqlite3.Connection, cfg: object) -> None:
    """Render sidebar controls, polished chat workspace, rate board, and eval report."""
    _sync_sim_clock()
    users = conn.execute("SELECT user_id, name, role, district, cluster FROM users ORDER BY user_id").fetchall()
    user_map = {str(u["user_id"]): u for u in users}
    user_ids = list(user_map.keys())
    user_labels = {uid: f"{u['name']} ({u['role']} • {u['district']})" for uid, u in user_map.items()}

    with st.sidebar:
        st.header("🌾 Gramik Controls")
        selected_user = st.selectbox(
            "Chatting as",
            options=user_ids,
            format_func=lambda uid: user_labels.get(uid, uid),
        )

        st.subheader("Simulated Clock (UTC)")
        st.caption(st.session_state["sim_now"].strftime("%Y-%m-%d %H:%M:%S UTC"))
        row1 = st.columns(2)
        row2 = st.columns(2)
        for col, hours in zip(row1 + row2, (1, 24, 48, 73)):
            if col.button(f"+{hours}h", width="stretch"):
                try:
                    new_now, exp, rems = advance_clock(conn, st.session_state["sim_now"], timedelta(hours=hours), cfg)
                    st.session_state["sim_now"] = new_now
                    st.session_state["last_real_tick"] = datetime.now(timezone.utc)
                    rem_vendors = ", ".join(sorted({v for v, _ in rems})) or "none"
                    st.session_state["last_clock_status"] = (
                        f"Jump +{hours}h -> expired: {len(exp)}, reminders: {len(rems)} ({rem_vendors})"
                    )
                    st.rerun()
                except sqlite3.Error as exc:
                    st.error(f"Database error during clock jump: {exc}")

        if st.session_state["last_clock_status"]:
            st.info(st.session_state["last_clock_status"])

        if st.button("Reset demo data", type="secondary", width="stretch"):
            try:
                reset_demo_db(now=DEFAULT_SIM_START, cfg=cfg, conn=conn)
                st.session_state["sim_now"] = DEFAULT_SIM_START
                st.session_state["last_real_tick"] = datetime.now(timezone.utc)
                st.session_state["chat_histories"] = {}
                st.session_state["msg_seq"] = 0
                st.session_state["last_diag_by_user"] = {}
                st.session_state["last_clock_status"] = ""
                st.rerun()
            except sqlite3.Error as exc:
                st.error(f"Reset failed: {exc}")

        st.divider()
        st.subheader("Live Rate Board")
        cluster_opts = ["All"] + sorted(cfg.clusters.keys())
        chosen_cluster = st.selectbox("Filter by cluster", options=cluster_opts)
        _render_sidebar_live_board(
            cfg,
            chosen_cluster,
            viewer_id=selected_user,
            viewer_role=str(user_map[selected_user]["role"]),
        )

    chat_tab, board_tab, eval_tab = st.tabs(["💬 Chat Assistant", "📊 Rate Board", "🧪 Evaluation"])

    cur_u = user_map[selected_user]
    cur_role = str(cur_u["role"])
    cur_dist = str(cur_u["district"] or "unset").title()

    with chat_tab:
        st.markdown(
            f"<div class='gramik-banner'>"
            f"<strong>🌾 {cur_u['name']}</strong>"
            f"<span class='gramik-role-pill'>{cur_role.upper()} • {cur_dist}</span>"
            f"<div class='gramik-subtext'>Gramik Agri-Input Trading Assistant • Multilingual Hindi / Hinglish / English • Zero-API Offline Engine</div>"
            f"</div>",
            unsafe_allow_html=True,
        )

        try:
            _drain_notices_into_history(conn, selected_user)
        except sqlite3.Error as exc:
            st.error(f"Failed to load pending notices: {exc}")

        history = st.session_state["chat_histories"].get(selected_user, [])
        if not history:
            if cur_role == "vendor":
                st.info("**Namaste! Main Gramik Trading Assistant hoon.** Aap *'Mera stock dikhao'*, *'Price change krna hai'*, *'50 bag aur aa gaye'*, ya nayi listing bhej sakte hain.")
            elif cur_role == "both":
                st.info("**Namaste! Main Gramik Trading Assistant hoon.** Vendor aur Buyer dono actions supported hain: stock manage karein ya order lagayein.")
            else:
                st.info("**Namaste! Main Gramik Trading Assistant hoon.** Aap *'DAP ka kya rate hai?'*, *'100 bag DAP chahiye'*, ya *'Sabse sasta DAP dikhao'* pooch sakte hain.")

        # Role-permitted real backend quick actions (never simulated/hardcoded replies).
        if cur_role == "vendor":
            qa_items = [
                ("📦 Mera stock dikhao", "Mera stock dikhao"),
                ("✏️ Price change krna hai", "mujhe mere bag ka price change krna hai"),
                ("➕ 50 bag aur aa gaye", "Mere paas 50 bag aur aa gaye"),
                ("❓ Help", "Help"),
            ]
        elif cur_role == "both":
            qa_items = [
                ("📦 Mera stock dikhao", "Mera stock dikhao"),
                ("💰 DAP price check", "DAP ka kya rate hai?"),
                ("🛒 50 bag Urea chahiye", "Need 50 bags Urea"),
                ("❓ Help", "Help"),
            ]
        else:
            qa_items = [
                ("💰 DAP ka rate?", "DAP ka kya rate hai?"),
                ("🏷️ Sabse sasta DAP", "Sabse sasta DAP dikhao"),
                ("🛒 100 bag DAP chahiye", "Mujhe 100 bag DAP chahiye"),
                ("❓ Help", "Help"),
            ]
        q_cols = st.columns(len(qa_items))
        for q_col, (btn_lbl, btn_cmd) in zip(q_cols, qa_items):
            if q_col.button(btn_lbl, key=f"qa_{selected_user}_{btn_lbl}", width="stretch"):
                try:
                    _process_user_input(conn, selected_user, btn_cmd, cfg)
                    st.rerun()
                except sqlite3.Error as exc:
                    st.error(f"Database error processing quick action: {exc}")

        for entry in history:
            with st.chat_message(entry["role"]):
                st.markdown(entry["text"])

        last_diag = st.session_state["last_diag_by_user"].get(selected_user)
        _render_contextual_cards(conn, selected_user, history, last_diag)

        prompt = st.chat_input("Type message (Hindi / Hinglish / English)...")
        if prompt and prompt.strip():
            try:
                _process_user_input(conn, selected_user, prompt, cfg)
                st.rerun()
            except sqlite3.Error as exc:
                st.error(f"Database error processing message: {exc}")

        _render_explainability_panel(last_diag)

    with board_tab:
        _render_full_rate_board(cfg, chosen_cluster, viewer_id=selected_user, viewer_role=cur_role)

    with eval_tab:
        if EVAL_RESULTS_PATH.exists():
            st.markdown(EVAL_RESULTS_PATH.read_text(encoding="utf-8"))
        else:
            st.info("Run `python eval/run_eval.py` to generate eval/results.md.")


if __name__ == "__main__":
    main()
