"""Terminal CLI chat simulator sharing the core Gramik trading engine."""

from __future__ import annotations

import json
import re
import sqlite3
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from gramik.board import expire_old_listings, release_expired_reservations
from gramik.chat import emit_48h_reminders, get_pending_notices, handle_message
from gramik.config import AppConfig, load_config
from gramik.db import get_user
from scripts.seed_demo import ensure_demo_db, reset_demo_db

DEFAULT_SIM_START = datetime(2026, 6, 1, 8, 0, 0, tzinfo=timezone.utc)


@dataclass
class SimulatorState:
    """In-memory UI/CLI state wrapper around SQLite persistence."""

    current_user: str = "vendor_a"
    sim_now: datetime = field(default_factory=lambda: DEFAULT_SIM_START)
    msg_counter: int = 0


def advance_clock(
    conn: sqlite3.Connection,
    sim_now: datetime,
    delta: timedelta,
    cfg: AppConfig,
) -> tuple[datetime, list[int], list[tuple[str, str]]]:
    """Advance simulated clock and trigger listing expiry, reservation release, and 48h reminders."""
    new_now = sim_now + delta
    expired_ids = expire_old_listings(conn, now=new_now)
    release_expired_reservations(conn, now=new_now)
    reminders = emit_48h_reminders(conn, cfg, now=new_now)
    return new_now, expired_ids, reminders


def _format_age(updated_at_iso: str, sim_now: datetime) -> str:
    """Format elapsed time since updated_at using seconds, minutes, or hours."""
    secs = max(0, int((sim_now - datetime.fromisoformat(updated_at_iso)).total_seconds()))
    if secs < 60:
        return f"{secs}s"
    mins = secs // 60
    if mins < 60:
        return f"{mins}m"
    hours, rem_mins = divmod(mins, 60)
    return f"{hours}h" if rem_mins == 0 else f"{hours}h {rem_mins}m"


def _load_listing_change_maps(conn: sqlite3.Connection) -> tuple[dict[int, int], set[int]]:
    """Return sold bag totals by listing_id and listing_ids modified by vendor updates."""
    sold_rows = conn.execute(
        "SELECT listing_id, COALESCE(SUM(bags), 0) AS sold_bags FROM deal_items GROUP BY listing_id"
    ).fetchall()
    sold_map = {int(r["listing_id"]): int(r["sold_bags"]) for r in sold_rows if int(r["sold_bags"]) > 0}
    updated_lids: set[int] = set()
    for ev in conn.execute("SELECT details_json FROM events WHERE type = 'listing_updated'").fetchall():
        try:
            lid = json.loads(str(ev["details_json"])).get("listing_id")
            if lid is not None:
                updated_lids.add(int(lid))
        except (ValueError, TypeError):
            continue
    return sold_map, updated_lids


def _format_remaining(expires_at_iso: str, sim_now: datetime) -> str:
    """Format remaining listing validity duration until expires_at."""
    secs = max(0, int((datetime.fromisoformat(expires_at_iso) - sim_now).total_seconds()))
    if secs == 0:
        return "Expired"
    mins = secs // 60
    if mins < 60:
        return f"{mins}m"
    hours, rem_mins = divmod(mins, 60)
    return f"{hours}h" if rem_mins == 0 else f"{hours}h {rem_mins}m"


def fetch_board_rows(
    conn: sqlite3.Connection,
    sim_now: datetime,
    cfg: AppConfig,
    cluster_filter: str | None = None,
    *,
    mask_vendors: bool = False,
    viewer_id: str | None = None,
    viewer_role: str | None = None,
) -> list[dict[str, Any]]:
    """Query active rate board rows with live age, update status, flag indicator, and buyer anonymity."""
    expire_old_listings(conn, now=sim_now)
    release_expired_reservations(conn, now=sim_now)
    sold_map, updated_lids = _load_listing_change_maps(conn)
    query = """
        SELECT l.listing_id, l.vendor_id, l.product, l.cluster, l.district, u.name AS vendor_name,
               l.price_per_bag, l.stock_bags, l.created_at, l.updated_at, l.expires_at, l.status, l.flagged
        FROM listings l
        JOIN users u ON u.user_id = l.vendor_id
        WHERE l.status = 'active'
    """
    params: list[Any] = []
    if cluster_filter and cluster_filter != "All":
        query += " AND l.cluster = ?"
        params.append(cluster_filter)
    query += " ORDER BY l.cluster, l.product, l.price_per_bag"

    rows = conn.execute(query, params).fetchall()
    board: list[dict[str, Any]] = []
    for r in rows:
        lid = int(r["listing_id"])
        row_vid = str(r["vendor_id"])
        prod_key = str(r["product"])
        pack_kg = cfg.products[prod_key].pack_kg
        price_val = int(r["price_per_bag"])
        stock_val = int(r["stock_bags"])
        price_per_kg = round(price_val / pack_kg, 2)
        total_kg = stock_val * pack_kg
        sold_bags = sold_map.get(lid, 0)
        vendor_updated = lid in updated_lids
        if vendor_updated and sold_bags > 0:
            stock_status = f"Updated (Rate/Stock, -{sold_bags}b sold)"
        elif sold_bags > 0:
            stock_status = f"Updated (-{sold_bags} bag / -{sold_bags * pack_kg}kg)"
        elif vendor_updated or str(r["updated_at"]) != str(r["created_at"]):
            stock_status = "Updated (Rate/Stock)"
        else:
            stock_status = "Not updated"
        hide_vendor = (
            mask_vendors
            or viewer_role == "buyer"
            or (viewer_role in ("vendor", "both") and viewer_id is not None and row_vid != str(viewer_id))
        )
        vendor_label = f"Verified Seller ({r['district']})" if hide_vendor else f"{r['vendor_name']} ({r['district']})"
        board.append(
            {
                "product": cfg.products[prod_key].display if prod_key in cfg.products else prod_key,
                "cluster": str(r["cluster"]),
                "vendor": vendor_label,
                "price_per_kg": price_per_kg,
                "bag_price": price_val,
                "total_kg": total_kg,
                "price": price_val,
                "pack": f"{pack_kg}kg",
                "approx_per_kg": f"~₹{round(price_per_kg, 1)}/kg",
                "stock": stock_val,
                "stock_value": price_val * stock_val,
                "age": _format_age(str(r["updated_at"]), sim_now),
                "expires_in": _format_remaining(str(r["expires_at"]), sim_now),
                "status": str(r["status"]),
                "stock_status": stock_status,
                "flag": "⚠️ OUTLIER" if int(r["flagged"]) else "",
            }
        )
    return board


def _format_board_text(rows: list[dict[str, Any]]) -> str:
    """Render rate board rows with primary ₹/kg rate, product pack size, stock status, and age."""
    if not rows:
        return "Rate board is empty."
    lines = ["Product | Cluster | Vendor | Pack | ₹/kg (Primary) | Bag Price | Stock (kg) | Bags | Total Value | Age | Status | Flag"]
    for r in rows:
        lines.append(
            f"{r['product']} | {r['cluster']} | {r['vendor']} | {r['pack']} | ₹{r['price_per_kg']}/kg | ₹{r['bag_price']} | "
            f"{r['total_kg']}kg | {r['stock']} | ₹{r['stock_value']} | {r['age']} | {r['stock_status']} | {r['flag']}"
        )
    return "\n".join(lines)


def _parse_time_jump(arg: str) -> timedelta | None:
    """Parse '+24h' or '+30m' into a timedelta, or return None if invalid."""
    m = re.fullmatch(r"\+(\d+)([hm])", arg.strip().lower())
    if not m:
        return None
    val = int(m.group(1))
    return timedelta(hours=val) if m.group(2) == "h" else timedelta(minutes=val)


def process_cli_line(
    line: str,
    conn: sqlite3.Connection,
    state: SimulatorState,
    cfg: AppConfig,
) -> tuple[bool, list[str]]:
    """Process one CLI line (command or chat message); returns (should_continue, output_lines)."""
    text = line.strip()
    if not text:
        return True, []

    if text.startswith("/"):
        parts = text.split(maxsplit=1)
        cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd in ("/quit", "/exit"):
            return False, ["Bye!"]
        if cmd == "/users":
            users = conn.execute("SELECT user_id, name, role, district, cluster FROM users ORDER BY user_id").fetchall()
            return True, [f"{u['user_id']}: {u['name']} ({u['role']}, {u['district']})" for u in users]
        if cmd == "/as":
            if not arg or get_user(conn, arg) is None:
                return True, [f"Unknown user '{arg}'. Use /users to list available users."]
            state.current_user = arg
            out = [f"Switched active user to {arg}."]
            for notice in get_pending_notices(conn, arg):
                out.append(f"[Notice for {arg}] {notice}")
            return True, out
        if cmd == "/board":
            cur_u = get_user(conn, state.current_user)
            cur_role = str(cur_u["role"]) if cur_u is not None else "buyer"
            rows = fetch_board_rows(
                conn,
                state.sim_now,
                cfg,
                cluster_filter=arg or None,
                viewer_id=state.current_user,
                viewer_role=cur_role,
            )
            return True, [_format_board_text(rows)]
        if cmd == "/time":
            delta = _parse_time_jump(arg)
            if delta is None:
                return True, ["Usage: /time +1h | +24h | +48h | +73h"]
            state.sim_now, expired, reminders = advance_clock(conn, state.sim_now, delta, cfg)
            out = [f"Clock: {state.sim_now.isoformat()} (expired: {len(expired)}, reminders: {len(reminders)})"]
            for vid, rmsg in reminders:
                out.append(f"[Reminder -> {vid}] {rmsg}")
            return True, out
        if cmd == "/reset":
            reset_demo_db(now=DEFAULT_SIM_START, cfg=cfg, conn=conn)
            state.sim_now = DEFAULT_SIM_START
            state.msg_counter = 0
            return True, ["Demo database, sessions, and processed messages reset."]
        return True, [f"Unknown command '{cmd}'. Supported: /as <user>, /users, /board [cluster], /time +24h, /reset, /quit"]

    state.msg_counter += 1
    msg_id = f"cli_{state.current_user}_{state.msg_counter}"
    replies = handle_message(conn, state.current_user, text, msg_id, cfg, now=state.sim_now)
    out_lines: list[str] = []
    for recipient, reply in replies:
        if recipient == state.current_user:
            out_lines.append(f"Bot -> {recipient}: {reply}")
        else:
            out_lines.append(f"[Queued Notice -> {recipient}]: {reply}")
    return True, out_lines


def main() -> None:
    """Run the interactive terminal loop with UTF-8 Devanagari and Ctrl-C handling."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")

    cfg = load_config()
    try:
        conn = ensure_demo_db(cfg=cfg)
    except sqlite3.Error as exc:
        print(f"Database error: {exc} (check if another process locked data/gramik.db)")
        return

    state = SimulatorState()
    print("Gramik CLI Simulator. Commands: /as <user>, /users, /board, /time +24h, /reset, /quit")
    while True:
        try:
            line = input(f"[{state.current_user}] > ")
            keep_going, outputs = process_cli_line(line, conn, state, cfg)
            for out in outputs:
                print(out)
            if not keep_going:
                break
        except sqlite3.Error as exc:
            print(f"Database error: {exc}")
        except (KeyboardInterrupt, EOFError):
            print("\nExiting Gramik CLI.")
            break


if __name__ == "__main__":
    main()
