"""Streamlit WhatsApp-style trading simulator with simulated clock and rate board."""

from __future__ import annotations

import dataclasses
import importlib
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import streamlit as st

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import app.cli as _cli_mod
import gramik.chat as _chat_mod
import gramik.lang as _lang_mod
import gramik.parser as _parser_mod
import gramik.templates as _tpl_mod
import scripts.seed_demo as _seed_mod

# Reload local modules on Streamlit reruns so edits to submodules take effect without restart.
for _mod in (_lang_mod, _parser_mod, _tpl_mod, _chat_mod, _seed_mod, _cli_mod):
    importlib.reload(_mod)

from app.cli import DEFAULT_SIM_START, advance_clock, fetch_board_rows
from gramik.chat import get_pending_notices, handle_message
from gramik.config import ConfigError, load_config
from gramik.parser import parse_message
from scripts.seed_demo import ensure_demo_db, reset_demo_db

EVAL_RESULTS_PATH = ROOT_DIR / "eval" / "results.md"


def _init_session_state() -> None:
    """Initialize persistent Streamlit UI state across reruns."""
    if "sim_now" not in st.session_state:
        st.session_state["sim_now"] = DEFAULT_SIM_START
    if "chat_histories" not in st.session_state:
        st.session_state["chat_histories"] = {}
    if "msg_seq" not in st.session_state:
        st.session_state["msg_seq"] = 0
    if "last_parsed" not in st.session_state:
        st.session_state["last_parsed"] = None
    if "last_clock_status" not in st.session_state:
        st.session_state["last_clock_status"] = ""


def _append_message(user_id: str, role: str, text: str) -> None:
    """Append a message to a specific user's isolated chat history."""
    histories: dict[str, list[dict[str, str]]] = st.session_state["chat_histories"]
    histories.setdefault(user_id, []).append({"role": role, "text": text})


def _drain_notices_into_history(conn: sqlite3.Connection, user_id: str) -> None:
    """Deliver any queued outbound notices (deals, 48h reminders) into the user's window."""
    for notice in get_pending_notices(conn, user_id, mark_delivered=True):
        _append_message(user_id, "assistant", f"🔔 {notice}")


def main() -> None:
    """Render the Gramik Streamlit simulator."""
    st.set_page_config(page_title="Gramik Trading Bot", layout="wide")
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


def _render_app(conn: sqlite3.Connection, cfg: object) -> None:
    """Render sidebar controls, rate board, chat window, and eval tab."""
    users = conn.execute("SELECT user_id, name, role, district, cluster FROM users ORDER BY user_id").fetchall()
    user_ids = [str(u["user_id"]) for u in users]
    user_labels = {str(u["user_id"]): f"{u['name']} ({u['role']} • {u['district']})" for u in users}

    with st.sidebar:
        st.header("Gramik Simulator")
        selected_user = st.selectbox(
            "Chatting as",
            options=user_ids,
            format_func=lambda uid: user_labels.get(uid, uid),
        )

        st.subheader("Simulated Clock (UTC)")
        st.caption(st.session_state["sim_now"].strftime("%Y-%m-%d %H:%M UTC"))
        row1 = st.columns(2)
        row2 = st.columns(2)
        for col, hours in zip(row1 + row2, (1, 24, 48, 73)):
            if col.button(f"+{hours}h", width="stretch"):
                try:
                    new_now, exp, rems = advance_clock(conn, st.session_state["sim_now"], timedelta(hours=hours), cfg)
                    st.session_state["sim_now"] = new_now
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
                st.session_state["chat_histories"] = {}
                st.session_state["msg_seq"] = 0
                st.session_state["last_parsed"] = None
                st.session_state["last_clock_status"] = ""
                st.rerun()
            except sqlite3.Error as exc:
                st.error(f"Reset failed: {exc}")

        st.divider()
        st.subheader("Live Rate Board")
        cluster_opts = ["All"] + sorted(cfg.clusters.keys())
        chosen_cluster = st.selectbox("Filter by cluster", options=cluster_opts)
        try:
            board_rows = fetch_board_rows(conn, st.session_state["sim_now"], cfg, cluster_filter=chosen_cluster)
            if board_rows:
                compact_rows = [
                    {
                        "product": r["product"],
                        "cluster": r["cluster"],
                        "₹/bag": r["price"],
                        "~₹/kg": r.get("approx_per_kg", f"~₹{round(r['price'] / 50, 1)}/kg"),
                        "stock": r["stock"],
                        "total ₹": f"₹{r.get('stock_value', r['price'] * r['stock']):,}",
                    }
                    for r in board_rows
                ]
                st.dataframe(compact_rows, hide_index=True, width="stretch")
            else:
                st.info("No active listings in this cluster.")
        except sqlite3.Error as exc:
            st.error(f"Failed to load rate board: {exc}")

    chat_tab, board_tab, eval_tab = st.tabs(["Chat", "Rate Board", "Eval"])

    with chat_tab:
        st.title(f"Chat: {user_labels.get(selected_user, selected_user)}")
        try:
            _drain_notices_into_history(conn, selected_user)
        except sqlite3.Error as exc:
            st.error(f"Failed to load pending notices: {exc}")

        history = st.session_state["chat_histories"].get(selected_user, [])
        for entry in history:
            with st.chat_message(entry["role"]):
                st.markdown(entry["text"])

        prompt = st.chat_input("Type message (Hindi / Hinglish / English)...")
        if prompt and prompt.strip():
            st.session_state["msg_seq"] += 1
            msg_id = f"st_{selected_user}_{st.session_state['msg_seq']}"
            _append_message(selected_user, "user", prompt.strip())
            st.session_state["last_parsed"] = dataclasses.asdict(parse_message(prompt, cfg))

            try:
                replies = handle_message(conn, selected_user, prompt, msg_id, cfg, now=st.session_state["sim_now"])
                for recipient, reply_text in replies:
                    if recipient == selected_user:
                        _append_message(selected_user, "assistant", reply_text)
                    else:
                        # Other users receive queued notices from DB when their window opens (E8.9).
                        st.toast(f"Notice queued for {recipient}")
                st.rerun()
            except sqlite3.Error as exc:
                st.error(f"Database error processing message: {exc}")

        with st.expander("Debug (Last Parsed JSON)"):
            if st.session_state["last_parsed"] is not None:
                st.json(st.session_state["last_parsed"])
            else:
                st.caption("Send a message to inspect its ParsedMessage JSON.")

        with st.expander("Quick Test Examples (Copy-Paste)"):
            st.markdown(
                "- **Buy (Buyer):** `50 bag DAP chiye` -> reply `1`\n"
                "- **Split Order (Buyer):** `DAP 250 bag chahiye Lucknow` -> reply `split theek hai`\n"
                "- **Partial Cover (Buyer):** `DAP 300 bag chahiye Lucknow`\n"
                "- **Price Check (Any):** `mujhe 1 bag of DAP ka price batao` or `1 bag kitne ka hai`\n"
                "- **New Listing (Vendor):** `SSP 450 me 100 bag hai, Barabanki` -> reply `haan`\n"
                "- **Update Price (Vendor):** `DAP ab 1340 kar do` -> reply `haan`\n"
                "- **Empty Cluster (Agra Buyer):** `Need 50 bags DAP in Agra`"
            )

    with board_tab:
        st.subheader("Full Live Rate Board")
        try:
            all_rows = fetch_board_rows(conn, st.session_state["sim_now"], cfg, cluster_filter=chosen_cluster)
            prod_filter = st.selectbox("Filter by product", options=["All"] + sorted({r["product"] for r in all_rows}))
            filtered_rows = [r for r in all_rows if prod_filter == "All" or r["product"] == prod_filter]
            total_bags = sum(r["stock"] for r in filtered_rows)
            total_val = sum(r["stock_value"] for r in filtered_rows)
            m1, m2, m3 = st.columns(3)
            m1.metric("Active Listings", len(filtered_rows))
            m2.metric("Total Available Bags", f"{total_bags:,}")
            m3.metric("Total Stock Value", f"₹{total_val:,}")
            if filtered_rows:
                display_rows = [
                    {
                        "Product": r["product"],
                        "Cluster": r["cluster"],
                        "Vendor": r["vendor"],
                        "₹ / Bag": f"₹{r['price']}",
                        "Pack": r["pack"],
                        "Approx / kg": r["approx_per_kg"],
                        "Stock (Bags)": r["stock"],
                        "Total Stock Value": f"₹{r['stock_value']:,}",
                        "Age": r["age"],
                        "Flag": r["flag"],
                    }
                    for r in filtered_rows
                ]
                st.dataframe(display_rows, hide_index=True, width="stretch")
            else:
                st.info("No matching active listings.")
        except sqlite3.Error as exc:
            st.error(f"Failed to load rate board: {exc}")

    with eval_tab:
        if EVAL_RESULTS_PATH.exists():
            st.markdown(EVAL_RESULTS_PATH.read_text(encoding="utf-8"))
        else:
            st.info("Run `python eval/run_eval.py` to generate eval/results.md.")


if __name__ == "__main__":
    main()
