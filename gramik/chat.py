"""Per-user conversational state machine for WhatsApp-style trading flows."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from gramik.board import (
    AmbiguousProductError,
    BoardError,
    DealRematchError,
    apply_update,
    compute_outlier,
    confirm_deal,
    confirm_listing,
    create_pending_listing,
    get_reminder_candidates,
    remove_all,
    remove_listing,
    reserve,
)
from gramik.config import AppConfig
from gramik.db import get_user, log_event, upsert_user, utc_now_iso
from gramik.geo import cluster_of
from gramik.lang import ENGLISH_MARKERS, HINGLISH_MARKERS, detect_language
from gramik.matcher import MatchOutcome, MatchRequest, match_request
from gramik.models import Language, ParsedItem, ParsedMessage
from gramik.parser import find_location, find_products, parse_message
from gramik.suggest import suggest_price_hint
from gramik.templates import (
    cluster_display,
    format_options_line,
    format_split_legs,
    location_display,
    product_display,
    render,
)
from gramik.textnorm import extract_numbers, normalize

PENDING_TTL_MINUTES = 10
DEFAULT_RATE_LIMIT_PER_MIN = 20

CORRECTION_PROMPTS: dict[Language, str] = {
    "hi": "क्या बदलना है? (price / qty / product / location)",
    "hinglish": "Kya badalna hai? (price / qty / product / location)",
    "en": "What should I change? (price / qty / product / location)",
}
CANCEL_MSGS: dict[Language, str] = {
    "hi": "ठीक है, रद्द कर दिया गया। नया संदेश भेज सकते हैं।",
    "hinglish": "Theek hai, cancel kar diya. Naya message bhej sakte hain.",
    "en": "Okay, cancelled. Send a new message anytime.",
}
NO_ACTIVE_MSGS: dict[Language, str] = {
    "hi": "अभी आपकी कोई सक्रिय लिस्टिंग नहीं है।",
    "hinglish": "Abhi aapki koi active listing nahi hai.",
    "en": "You have no active listings right now.",
}
REPLACED_PREFIX: dict[Language, str] = {
    "hi": "(पिछला अधूरा अनुरोध बदला गया)",
    "hinglish": "(Pichhla draft replace kar diya)",
    "en": "(Replaced previous draft)",
}
NO_STOCK_MSGS: dict[Language, str] = {
    "hi": "{cluster} और आसपास {product} उपलब्ध नहीं है। कृपया बाद में पूछें।",
    "hinglish": "{cluster} aur aaspaas {product} available nahi hai. Baad me poochein.",
    "en": "No {product} stock available in {cluster} or nearby clusters right now. Try again later.",
}


def _resolve_now(now: datetime | None) -> datetime:
    """Normalize optional simulated clock timestamp to UTC datetime."""
    dt = now if now is not None else datetime.now(timezone.utc)
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _resolve_reply_lang(conn: sqlite3.Connection, user_id: str, text: str, now_iso: str) -> Language:
    """Use explicit message language cues to switch mid-chat, else keep saved user language."""
    user = get_user(conn, user_id)
    has_dev = bool(re.search(r"[\u0900-\u097f]", text))
    latin = re.findall(r"[a-zA-Z]+", text.lower())
    # Ignore single prompt field keywords (e.g. "price 1340") so Hinglish users aren't flipped to English.
    non_field_latin = [w for w in latin if w not in {"price", "qty", "product", "location", "stock", "bag", "bags", "rate"}]
    has_cue = has_dev or any(w in HINGLISH_MARKERS or w in ENGLISH_MARKERS for w in non_field_latin)
    detected = detect_language(text)

    if user is None:
        upsert_user(conn, user_id, user_id, "both", "", "", detected, now_iso)
        conn.commit()
        return detected

    lang: Language = detected if has_cue else str(user["lang"])  # type: ignore[assignment]
    if lang not in ("hi", "hinglish", "en"):
        lang = "hinglish"
    if has_cue and lang != user["lang"]:
        conn.execute("UPDATE users SET lang = ? WHERE user_id = ?", (lang, user_id))
        conn.commit()
    return lang


def _load_session(conn: sqlite3.Connection, user_id: str) -> tuple[str, dict[str, Any], str]:
    """Load current session state and JSON payload for user_id."""
    row = conn.execute("SELECT state, pending_json, updated_at FROM sessions WHERE user_id = ?", (user_id,)).fetchone()
    if row is None:
        return "idle", {}, ""
    return str(row["state"]), json.loads(row["pending_json"] or "{}"), str(row["updated_at"])


def _save_session(conn: sqlite3.Connection, user_id: str, state: str, payload: dict[str, Any], now_iso: str) -> None:
    """Upsert user session state and pending JSON payload."""
    conn.execute(
        """
        INSERT INTO sessions (user_id, state, pending_json, updated_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            state = excluded.state, pending_json = excluded.pending_json, updated_at = excluded.updated_at
        """,
        (user_id, state, json.dumps(payload, ensure_ascii=False), now_iso),
    )
    conn.commit()


def _clear_session(conn: sqlite3.Connection, user_id: str, now_iso: str) -> None:
    """Reset session back to idle."""
    _save_session(conn, user_id, "idle", {}, now_iso)


def _queue_notice(conn: sqlite3.Connection, recipient_id: str, text: str, now_iso: str) -> None:
    """Persist outbound notices so offline vendors see them when opening their chat."""
    log_event(conn, now_iso, recipient_id, "outbound_notice", {"text": text, "delivered": False})


def get_pending_notices(conn: sqlite3.Connection, user_id: str, mark_delivered: bool = True) -> list[str]:
    """Fetch queued outbound notices for a user (for UI/CLI display)."""
    rows = conn.execute(
        "SELECT event_id, details_json FROM events WHERE user_id = ? AND type = 'outbound_notice' ORDER BY event_id",
        (user_id,),
    ).fetchall()
    notices: list[str] = []
    for r in rows:
        data = json.loads(r["details_json"])
        if not data.get("delivered", False):
            notices.append(str(data["text"]))
            if mark_delivered:
                data["delivered"] = True
                conn.execute("UPDATE events SET details_json = ? WHERE event_id = ?", (json.dumps(data, ensure_ascii=False), int(r["event_id"])))
    if mark_delivered and notices:
        conn.commit()
    return notices


def emit_48h_reminders(conn: sqlite3.Connection, cfg: AppConfig, now: datetime | None = None) -> list[tuple[str, str]]:
    """Generate and queue 48-hour refresh reminders for eligible active listings."""
    dt = _resolve_now(now)
    now_iso = utc_now_iso(dt)
    sent: list[tuple[str, str]] = []
    for row in get_reminder_candidates(conn, dt):
        lid = int(row["listing_id"])
        already = conn.execute(
            "SELECT 1 FROM events WHERE type = 'reminder_sent' AND ts >= ? AND details_json LIKE ?",
            (str(row["updated_at"]), f'%"listing_id": {lid}%'),
        ).fetchone()
        if already:
            continue
        user = get_user(conn, str(row["vendor_id"]))
        lang: Language = str(user["lang"]) if user else "hinglish"  # type: ignore[assignment]
        msg = render(
            "expired_reminder",
            lang,
            cfg,
            product=product_display(str(row["product"]), cfg),
            price=int(row["price_per_bag"]),
            qty=int(row["stock_bags"]),
        )
        _queue_notice(conn, str(row["vendor_id"]), msg, now_iso)
        log_event(conn, now_iso, str(row["vendor_id"]), "reminder_sent", {"listing_id": lid})
        sent.append((str(row["vendor_id"]), msg))
    if sent:
        conn.commit()
    return sent


def _is_rate_limited(conn: sqlite3.Connection, user_id: str, dt: datetime, limit: int) -> bool:
    """Return True if user sent >= limit messages in the last 60 seconds."""
    cutoff = utc_now_iso(dt - timedelta(seconds=60))
    row = conn.execute(
        "SELECT COUNT(*) AS c FROM events WHERE user_id = ? AND type = 'msg_received' AND ts > ?",
        (user_id, cutoff),
    ).fetchone()
    return int(row["c"]) >= limit


def _format_readback(items: list[dict[str, Any]], lang: Language, cfg: AppConfig, is_update: bool = False) -> str:
    """Format single-item or combined 2-product listing/update read-back within 3 lines."""
    if len(items) == 1:
        it = items[0]
        tpl_id = "update_readback" if is_update else "listing_readback"
        return render(
            tpl_id,
            lang,
            cfg,
            product=product_display(it["product"], cfg),
            pack_kg=cfg.products[it["product"]].pack_kg,
            price=it["price"],
            qty=it["qty"],
            location=location_display(it["location"], cfg),
        )
    parts = [
        f"{product_display(it['product'], cfg)} {cfg.products[it['product']].pack_kg}kg ₹{it['price']} ({it['qty']}b, {location_display(it['location'], cfg)})"
        for it in items
    ]
    suffix = {"hi": "सही है? हाँ / नहीं", "hinglish": "Sahi hai? Haan / Nahi", "en": "Confirm? Yes / No"}[lang]
    return f"{' + '.join(parts)}. {suffix}"


def _commit_items(conn: sqlite3.Connection, user_id: str, items: list[dict[str, Any]], lang: Language, cfg: AppConfig, dt: datetime) -> str:
    """Persist confirmed listing or update items to board.py and render confirmation reply."""
    confirm_lines: list[str] = []
    for it in items:
        existing = conn.execute(
            "SELECT listing_id FROM listings WHERE vendor_id = ? AND product = ? AND status IN ('active', 'sold_out')",
            (user_id, it["product"]),
        ).fetchone()
        if it.get("is_update") or existing is not None:
            apply_update(conn, user_id, it["product"], cfg, price_per_bag=it["price"], stock_bags=it["qty"], district=it["location"], now=dt)
            tpl = "update_live" if it.get("is_update") else "listing_live"
        else:
            res = create_pending_listing(conn, user_id, it["product"], it["price"], it["qty"], it["location"], cfg, now=dt)
            confirm_listing(conn, res.listing_id, now=dt)
            tpl = "listing_live"
        confirm_lines.append(
            render(tpl, lang, cfg, product=product_display(it["product"], cfg), price=it["price"], qty=it["qty"], location=location_display(it["location"], cfg))
        )
    if len(confirm_lines) == 1:
        return confirm_lines[0]
    return " | ".join(confirm_lines)


def _check_draft_ready(
    conn: sqlite3.Connection,
    user_id: str,
    draft: dict[str, Any],
    lang: Language,
    cfg: AppConfig,
    dt: datetime,
) -> tuple[str, dict[str, Any], str]:
    """Either ask the next missing field, flag outlier confirmation, or present read-back."""
    now_iso = utc_now_iso(dt)
    items = draft["items"]
    for idx, it in enumerate(items):
        for fld in ("product", "price", "qty", "location"):
            if it.get(fld) is None:
                draft["missing_target"] = {"idx": idx, "field": fld, "retries": 0}
                prod_label = product_display(it["product"], cfg) if it.get("product") else "Product"
                reply = render(f"ask_missing_{fld}", lang, cfg, product=prod_label)
                return "awaiting_missing_field", draft, reply

    # All fields present: check outlier against cluster peers for each item.
    for idx, it in enumerate(items):
        if it.get("outlier_accepted"):
            continue
        cluster = cluster_of(it["location"], cfg)
        flagged, med = compute_outlier(conn, it["product"], it["price"], cluster, user_id, cfg, dt)
        if flagged and med is not None:
            draft["outlier_idx"] = idx
            reply = render("outlier_warning", lang, cfg, product=product_display(it["product"], cfg), price=it["price"], median=int(round(med)))
            return "awaiting_outlier_confirm", draft, reply

    readback = _format_readback(items, lang, cfg, is_update=bool(draft.get("is_update")))
    if len(items) == 1 and not draft.get("unknown_note"):
        it0 = items[0]
        hint = suggest_price_hint(conn, it0["product"], it0["price"], cluster_of(it0["location"], cfg), user_id, lang, cfg, dt)
        if hint:
            readback = f"{readback}\n{hint}"
    if draft.get("unknown_note"):
        readback = f"{readback}\n{draft['unknown_note']}"
    return "awaiting_listing_confirm", draft, readback


def _serialize_outcome(outcome: MatchOutcome, req: MatchRequest) -> dict[str, Any]:
    """Serialize MatchOutcome and MatchRequest into JSON-safe session state."""
    return {
        "req": {
            "buyer_id": req.buyer_id,
            "product": req.product,
            "qty_bags": req.qty_bags,
            "buyer_district": req.buyer_district,
            "max_price": req.max_price,
        },
        "kind": outcome.kind,
        "options": [
            {"listing_id": o.listing_id, "vendor_id": o.vendor_id, "vendor_name": o.vendor_name, "district": o.district, "price_per_bag": o.price_per_bag, "available_bags": o.available_bags, "reason": o.reason}
            for o in outcome.options
        ],
        "legs": (
            [{"listing_id": l.listing_id, "vendor_id": l.vendor_id, "vendor_name": l.vendor_name, "district": l.district, "price_per_bag": l.price_per_bag, "bags": l.bags} for l in outcome.split.legs]
            if outcome.split
            else (
                [{"listing_id": l.listing_id, "vendor_id": l.vendor_id, "vendor_name": l.vendor_name, "district": l.district, "price_per_bag": l.price_per_bag, "bags": l.bags} for l in outcome.partial.legs]
                if outcome.partial
                else []
            )
        ),
    }


def _render_buy_outcome(outcome: MatchOutcome, req: MatchRequest, lang: Language, cfg: AppConfig) -> tuple[str, str]:
    """Format buyer match response (<=3 lines) showing both bags and kg (1 bag = 25kg)."""
    prod = product_display(req.product, cfg)
    pack_kg = cfg.products[req.product].pack_kg if req.product in cfg.products else 25
    bag_word = "बैग" if lang == "hi" else "bag"
    qty_label = f"{req.qty_bags} {bag_word} ({req.qty_bags * pack_kg}kg)"
    if outcome.kind == "top_matches":
        opts_line = format_options_line(outcome.options, cfg)
        body = render("top_matches", lang, cfg, product=prod, qty=qty_label, options=opts_line)
        return "awaiting_buy_pick", f"{body}\n{render('pick_prompt', lang, cfg)}"
    if outcome.kind == "split_plan" and outcome.split:
        legs_line = format_split_legs(outcome.split.legs, cfg)
        body = render("split_plan", lang, cfg, qty=qty_label, total=outcome.split.total_amount, blended=outcome.split.blended_price, legs=legs_line)
        return "awaiting_buy_pick", f"{body}\n{render('pick_prompt', lang, cfg)}"
    if outcome.kind == "partial_cover" and outcome.partial:
        p = outcome.partial
        hint = f"{location_display(p.nearest_best.district, cfg)} ₹{round(p.nearest_best.price_per_bag / pack_kg, 2):g}/kg (₹{p.nearest_best.price_per_bag}/bag)" if p.nearest_best else "-"
        nc = cluster_display(p.nearest_cluster, cfg) if p.nearest_cluster else "-"
        body = render("partial_cover", lang, cfg, cluster=cluster_display(p.cluster, cfg), available=f"{p.available_bags} ({p.available_bags * pack_kg}kg)", shortfall=f"{p.shortfall_bags} ({p.shortfall_bags * pack_kg}kg)", nearest_cluster=nc, nearest_hint=hint)
        return "awaiting_buy_pick", f"{body}\n{render('pick_prompt', lang, cfg)}"
    if outcome.kind == "nearest_cluster" and outcome.options and outcome.nearest_cluster:
        best = outcome.options[0]
        best_str = f"{location_display(best.district, cfg)} ₹{round(best.price_per_bag / pack_kg, 2):g}/kg (₹{best.price_per_bag}/25kg bag, {best.available_bags} bag)"
        body = render("no_match_nearest_cluster", lang, cfg, cluster=cluster_display(outcome.cluster or "", cfg), product=prod, nearest_cluster=cluster_display(outcome.nearest_cluster, cfg), best_option=best_str)
        return "awaiting_buy_pick", f"{body}\n{render('pick_prompt', lang, cfg)}"
    msg = NO_STOCK_MSGS[lang].format(cluster=cluster_display(outcome.cluster or "", cfg), product=prod)
    return "idle", msg


def _execute_buy_pick(
    conn: sqlite3.Connection,
    user_id: str,
    pending: dict[str, Any],
    allocations: list[tuple[int, int]],
    lang: Language,
    cfg: AppConfig,
    dt: datetime,
) -> list[tuple[str, str]]:
    """Reserve and confirm deal atomically, rematching on DealRematchError."""
    now_iso = utc_now_iso(dt)
    req_data = pending["req"]
    req = MatchRequest(**req_data)
    try:
        for lid, bags in allocations:
            reserve(conn, lid, user_id, bags, now=dt)
        deal_id = confirm_deal(conn, user_id, allocations, now=dt)
    except DealRematchError:
        fresh = match_request(conn, req, cfg, now=dt)
        if fresh.kind in ("top_matches", "nearest_cluster") and fresh.options:
            _save_session(conn, user_id, "awaiting_buy_pick", _serialize_outcome(fresh, req), now_iso)
            opts_line = format_options_line(fresh.options, cfg)
            return [(user_id, f"{render('sold_out_rematch', lang, cfg, options=opts_line)}\n{render('pick_prompt', lang, cfg)}")]
        next_st, fallback_msg = _render_buy_outcome(fresh, req, lang, cfg)
        _save_session(conn, user_id, next_st, _serialize_outcome(fresh, req) if next_st == "awaiting_buy_pick" else {}, now_iso)
        return [(user_id, fallback_msg)]

    _clear_session(conn, user_id, now_iso)
    deal = conn.execute("SELECT * FROM deals WHERE deal_id = ?", (deal_id,)).fetchone()
    items = conn.execute("SELECT * FROM deal_items WHERE deal_id = ?", (deal_id,)).fetchall()
    buyer_row = get_user(conn, user_id)
    buyer_name = str(buyer_row["name"]) if buyer_row else user_id
    buyer_loc = location_display(str(buyer_row["district"] or req.buyer_district or ""), cfg)

    vendor_parts: list[str] = []
    replies: list[tuple[str, str]] = []
    for it in items:
        vid = str(it["vendor_id"])
        vrow = get_user(conn, vid)
        lrow = conn.execute("SELECT district, stock_bags FROM listings WHERE listing_id = ?", (int(it["listing_id"]),)).fetchone()
        vname = str(vrow["name"]) if vrow else vid
        vdist = location_display(str(lrow["district"]), cfg) if lrow else ""
        pack_kg = cfg.products[str(deal["product"])].pack_kg if str(deal["product"]) in cfg.products else 25
        vendor_parts.append(f"{vname} ({vdist}, {it['bags']} bag / {int(it['bags']) * pack_kg}kg)")
        vlang: Language = str(vrow["lang"]) if vrow else "hinglish"  # type: ignore[assignment]
        rem_bags = int(lrow["stock_bags"]) if lrow else 0
        vmsg = render(
            "deal_notice_vendor",
            vlang,
            cfg,
            buyer_name=buyer_name,
            buyer_location=buyer_loc,
            product=product_display(str(deal["product"]), cfg),
            qty=f"{int(it['bags'])} ({int(it['bags']) * pack_kg}kg)",
            price=int(it["price_per_bag"]),
            remaining=f"{rem_bags} bag ({rem_bags * pack_kg}kg)",
        )
        _queue_notice(conn, vid, vmsg, now_iso)
        replies.append((vid, vmsg))

    conn.commit()
    pack_kg = cfg.products[str(deal["product"])].pack_kg if str(deal["product"]) in cfg.products else 25
    buyer_msg = render(
        "deal_confirmed_buyer",
        lang,
        cfg,
        product=product_display(str(deal["product"]), cfg),
        qty=f"{int(deal['total_bags'])} ({int(deal['total_bags']) * pack_kg}kg)",
        total=int(deal["total_amount"]),
        vendor_details=", ".join(vendor_parts),
    )
    return [(user_id, buyer_msg)] + replies


def _parse_pick_allocations(text: str, pending: dict[str, Any]) -> list[tuple[int, int]] | None:
    """Map buyer pick ('1', '2', 'split theek hai', 'dono lo') to (listing_id, bags) tuples."""
    norm_txt = normalize(text).text
    kind = pending["kind"]
    req_qty = int(pending["req"]["qty_bags"])
    if kind in ("split_plan", "partial_cover"):
        if any(w in norm_txt for w in ("split", "dono", "theek", "haan", "han", "yes", "ok", "confirm", "1")):
            return [(int(l["listing_id"]), int(l["bags"])) for l in pending["legs"]]
        return None

    options = pending["options"]
    nums = extract_numbers(text)
    if nums and isinstance(nums[0], int):
        idx = nums[0] - 1
        if 0 <= idx < len(options):
            opt = options[idx]
            return [(int(opt["listing_id"]), min(req_qty, int(opt["available_bags"])))]
        return None
    if len(options) == 1 and any(w in norm_txt.split() for w in ("haan", "han", "yes", "ok", "confirm")):
        opt = options[0]
        return [(int(opt["listing_id"]), min(req_qty, int(opt["available_bags"])))]
    return None


def _handle_awaiting_buy_pick(
    conn: sqlite3.Connection,
    user_id: str,
    text: str,
    parsed: ParsedMessage,
    pending: dict[str, Any],
    is_expired: bool,
    lang: Language,
    cfg: AppConfig,
    dt: datetime,
) -> list[tuple[str, str]]:
    """Handle buyer option selection, expiry rematch, cancellation, or new intent."""
    now_iso = utc_now_iso(dt)
    if parsed.intent in ("listing", "update", "remove", "buy", "price_check"):
        _clear_session(conn, user_id, now_iso)
        return _route_idle(conn, user_id, text, parsed, lang, cfg, dt)
    if parsed.intent == "no":
        _clear_session(conn, user_id, now_iso)
        return [(user_id, CANCEL_MSGS[lang])]

    if is_expired:
        req = MatchRequest(**pending["req"])
        fresh = match_request(conn, req, cfg, now=dt)
        next_st, msg = _render_buy_outcome(fresh, req, lang, cfg)
        _save_session(conn, user_id, next_st, _serialize_outcome(fresh, req) if next_st == "awaiting_buy_pick" else {}, now_iso)
        return [(user_id, msg)]

    allocs = _parse_pick_allocations(text, pending)
    if allocs is None:
        # Repeat options when buyer enters an invalid choice like "5".
        req = MatchRequest(**pending["req"])
        kind = pending["kind"]
        if kind in ("top_matches", "nearest_cluster"):
            pack_kg = cfg.products[req.product].pack_kg if req.product in cfg.products else 25
            bag_word = "बैग" if lang == "hi" else "bag"
            opts_str = " | ".join(f"({i+1}) {location_display(o['district'], cfg)} ₹{o['price_per_bag']} ({o['available_bags']} bag)" for i, o in enumerate(pending["options"]))
            msg = render("top_matches", lang, cfg, product=product_display(req.product, cfg), qty=f"{req.qty_bags} {bag_word} ({req.qty_bags * pack_kg}kg)", options=opts_str)
        else:
            legs_str = " + ".join(f"{location_display(l['district'], cfg)} {l['bags']} bag @₹{l['price_per_bag']}" for l in pending["legs"])
            msg = f"{legs_str}"
        return [(user_id, f"{msg}\n{render('pick_prompt', lang, cfg)}")]
    return _execute_buy_pick(conn, user_id, pending, allocs, lang, cfg, dt)


def _apply_correction(draft: dict[str, Any], text: str, cfg: AppConfig) -> bool:
    """Apply a user's field correction (e.g. 'price 1340' or '1340') onto draft['items'][0]."""
    item = draft["items"][0]
    norm_txt = normalize(text).text
    tokens = norm_txt.split()
    prods, _ = find_products(text, cfg)
    loc, _ = find_location(text, cfg)
    nums = extract_numbers(text)

    if any(w in tokens for w in ("product", "khad")) or (prods and not nums and not loc):
        if prods:
            item["product"] = prods[0]
            item["outlier_accepted"] = False
            return True
    if any(w in tokens for w in ("location", "district", "jila", "shehar")) or (loc and not nums and not prods):
        if loc:
            item["location"] = loc
            return True
    if any(w in tokens for w in ("qty", "quantity", "stock", "bag", "bags", "bori", "katta")) and nums:
        item["qty"] = int(nums[0])
        return True
    if any(w in tokens for w in ("price", "rate", "bhav")) and nums:
        item["price"] = int(nums[0])
        item["outlier_accepted"] = False
        return True
    if nums:
        val = int(nums[0])
        low, high = cfg.products[item["product"]].price_range_per_bag
        if low <= val <= high:
            item["price"] = val
            item["outlier_accepted"] = False
        else:
            item["qty"] = val
        return True
    return False


def _fill_missing_value(draft: dict[str, Any], text: str, cfg: AppConfig) -> tuple[bool, str | None]:
    """Attempt to extract the currently requested missing field from user reply."""
    target = draft["missing_target"]
    idx, fld = int(target["idx"]), str(target["field"])
    item = draft["items"][idx]
    if fld == "product":
        prods, notes = find_products(text, cfg)
        if prods:
            item["product"] = prods[0]
            return True, None
        return False, "unknown_product" if "unknown_product" in notes else None
    if fld == "location":
        loc, _ = find_location(text, cfg)
        if loc:
            item["location"] = loc
            return True, None
        return False, "unknown_location"
    nums = extract_numbers(text)
    if not nums or int(nums[0]) <= 0:
        return False, None
    val = int(nums[0])
    if fld == "price":
        item["price"] = val
        item["outlier_accepted"] = False
    else:
        item["qty"] = val
    return True, None


def _handle_pending_vendor_states(
    conn: sqlite3.Connection,
    user_id: str,
    text: str,
    parsed: ParsedMessage,
    state: str,
    pending: dict[str, Any],
    lang: Language,
    cfg: AppConfig,
    dt: datetime,
) -> list[tuple[str, str]]:
    """Route messages when session is in a non-idle listing/update/remove state."""
    now_iso = utc_now_iso(dt)

    # E7.3: Complete new domain intent (with its own product or remove_all) replaces an unconfirmed draft.
    has_new_product = any(it.product is not None for it in parsed.items)
    is_full_new_intent = (
        parsed.intent in ("listing", "buy", "remove", "price_check")
        and (has_new_product or "remove_all" in parsed.notes)
    )
    if is_full_new_intent and (state != "awaiting_missing_field" or has_new_product):
        if state in ("awaiting_listing_confirm", "awaiting_outlier_confirm", "awaiting_correction", "awaiting_missing_field"):
            _clear_session(conn, user_id, now_iso)
            replies = _route_idle(conn, user_id, text, parsed, lang, cfg, dt)
            first_uid, first_msg = replies[0]
            combined = f"{REPLACED_PREFIX[lang]} {first_msg}"
            return [(first_uid, "\n".join(combined.splitlines()[:3]))] + replies[1:]

    if state == "awaiting_listing_confirm":
        if parsed.intent == "yes":
            msg = _commit_items(conn, user_id, pending["items"], lang, cfg, dt)
            _clear_session(conn, user_id, now_iso)
            return [(user_id, msg)]
        if parsed.intent == "no":
            _save_session(conn, user_id, "awaiting_correction", pending, now_iso)
            return [(user_id, CORRECTION_PROMPTS[lang])]
        return [(user_id, _format_readback(pending["items"], lang, cfg, is_update=bool(pending.get("is_update"))))]

    if state == "awaiting_outlier_confirm":
        o_idx = int(pending.get("outlier_idx", 0))
        if parsed.intent == "yes":
            pending["items"][o_idx]["outlier_accepted"] = True
            next_st, updated, reply = _check_draft_ready(conn, user_id, pending, lang, cfg, dt)
            if next_st == "awaiting_listing_confirm":
                msg = _commit_items(conn, user_id, updated["items"], lang, cfg, dt)
                _clear_session(conn, user_id, now_iso)
                return [(user_id, msg)]
            _save_session(conn, user_id, next_st, updated, now_iso)
            return [(user_id, reply)]
        if parsed.intent == "no":
            pending["items"][o_idx]["price"] = None
            pending["missing_target"] = {"idx": o_idx, "field": "price", "retries": 0}
            _save_session(conn, user_id, "awaiting_missing_field", pending, now_iso)
            return [(user_id, render("ask_missing_price", lang, cfg, product=product_display(pending["items"][o_idx]["product"], cfg)))]
        return [(user_id, CORRECTION_PROMPTS[lang])]

    if state == "awaiting_correction":
        if parsed.intent == "no":
            _clear_session(conn, user_id, now_iso)
            return [(user_id, CANCEL_MSGS[lang])]
        if not _apply_correction(pending, text, cfg):
            return [(user_id, CORRECTION_PROMPTS[lang])]
        next_st, updated, reply = _check_draft_ready(conn, user_id, pending, lang, cfg, dt)
        _save_session(conn, user_id, next_st, updated, now_iso)
        return [(user_id, reply)]

    if state == "awaiting_missing_field":
        if parsed.intent == "no":
            _clear_session(conn, user_id, now_iso)
            return [(user_id, CANCEL_MSGS[lang])]
        ok, err_tpl = _fill_missing_value(pending, text, cfg)
        if not ok:
            target = pending["missing_target"]
            if int(target.get("retries", 0)) >= 1:
                _clear_session(conn, user_id, now_iso)
                return [(user_id, CANCEL_MSGS[lang])]
            target["retries"] = int(target.get("retries", 0)) + 1
            _save_session(conn, user_id, "awaiting_missing_field", pending, now_iso)
            if err_tpl == "unknown_product":
                supported = ", ".join(p.display for p in cfg.products.values())
                return [(user_id, render("unknown_product", lang, cfg, supported=supported))]
            if err_tpl == "unknown_location":
                return [(user_id, render("unknown_location", lang, cfg))]
            fld = target["field"]
            it = pending["items"][int(target["idx"])]
            prod_label = product_display(it["product"], cfg) if it.get("product") else "Product"
            return [(user_id, render(f"ask_missing_{fld}", lang, cfg, product=prod_label))]

        # If this was a price_check flow waiting on product/location, run it now.
        if pending.get("flow") == "price_check":
            it = pending["items"][0]
            if not it.get("product"):
                pending["missing_target"] = {"idx": 0, "field": "product", "retries": 0}
                _save_session(conn, user_id, "awaiting_missing_field", pending, now_iso)
                return [(user_id, render("ask_missing_product", lang, cfg))]
            if not it.get("location") or it["location"] not in cfg.locations:
                pending["missing_target"] = {"idx": 0, "field": "location", "retries": 0}
                _save_session(conn, user_id, "awaiting_missing_field", pending, now_iso)
                return [(user_id, render("ask_missing_location", lang, cfg))]
            _clear_session(conn, user_id, now_iso)
            return _run_price_check(conn, user_id, it["product"], it["location"], lang, cfg, now_iso, pending.get("raw_query", ""))

        # If this was a buy or price_check flow waiting on one field, run it now.
        if pending.get("flow") == "buy":
            it = pending["items"][0]
            if not it.get("product"):
                pending["missing_target"] = {"idx": 0, "field": "product", "retries": 0}
                _save_session(conn, user_id, "awaiting_missing_field", pending, now_iso)
                return [(user_id, render("ask_missing_product", lang, cfg))]
            if not it.get("qty"):
                pending["missing_target"] = {"idx": 0, "field": "qty", "retries": 0}
                _save_session(conn, user_id, "awaiting_missing_field", pending, now_iso)
                return [(user_id, render("ask_missing_qty", lang, cfg, product=product_display(it["product"], cfg)))]
            if not it.get("location"):
                pending["missing_target"] = {"idx": 0, "field": "location", "retries": 0}
                _save_session(conn, user_id, "awaiting_missing_field", pending, now_iso)
                return [(user_id, render("ask_missing_location", lang, cfg))]
            req = MatchRequest(user_id, it["product"], it["qty"], it["location"], pending.get("max_price"))
            outcome = match_request(conn, req, cfg, now=dt)
            next_st, msg = _render_buy_outcome(outcome, req, lang, cfg)
            _save_session(conn, user_id, next_st, _serialize_outcome(outcome, req) if next_st == "awaiting_buy_pick" else {}, now_iso)
            return [(user_id, msg)]

        next_st, updated, reply = _check_draft_ready(conn, user_id, pending, lang, cfg, dt)
        _save_session(conn, user_id, next_st, updated, now_iso)
        return [(user_id, reply)]

    if state == "awaiting_which_product":
        if parsed.intent == "no":
            _clear_session(conn, user_id, now_iso)
            return [(user_id, CANCEL_MSGS[lang])]
        if "remove_all" in parsed.notes and pending.get("action") == "remove":
            remove_all(conn, user_id, now=dt)
            _clear_session(conn, user_id, now_iso)
            return [(user_id, render("removed", lang, cfg, product="All"))]
        prods, _ = find_products(text, cfg)
        if not prods or prods[0] not in pending.get("candidates", []):
            return [(user_id, render("ask_which_product", lang, cfg, products=", ".join(product_display(p, cfg) for p in pending["candidates"])))]
        chosen = prods[0]
        _clear_session(conn, user_id, now_iso)
        if pending.get("action") == "remove":
            remove_listing(conn, user_id, chosen, now=dt)
            return [(user_id, render("removed", lang, cfg, product=product_display(chosen, cfg)))]
        # Update chosen product with saved partial price/qty.
        return _start_update_flow(conn, user_id, chosen, pending.get("price"), pending.get("qty"), pending.get("location"), lang, cfg, dt)

    return [(user_id, render("unknown_message", lang, cfg))]


def _start_update_flow(
    conn: sqlite3.Connection,
    user_id: str,
    product: str,
    price: int | None,
    qty: int | None,
    location: str | None,
    lang: Language,
    cfg: AppConfig,
    dt: datetime,
) -> list[tuple[str, str]]:
    """Merge partial update fields against existing listing and present read-back."""
    now_iso = utc_now_iso(dt)
    row = conn.execute(
        "SELECT * FROM listings WHERE vendor_id = ? AND product = ? AND status IN ('active', 'sold_out') ORDER BY listing_id DESC LIMIT 1",
        (user_id, product),
    ).fetchone()
    user = get_user(conn, user_id)
    merged_price = price if price is not None else (int(row["price_per_bag"]) if row else None)
    merged_qty = qty if qty is not None else (int(row["stock_bags"]) if row else None)
    merged_loc = location or (str(row["district"]) if row else (str(user["district"]) if user and user["district"] else None))
    draft: dict[str, Any] = {
        "flow": "listing",
        "is_update": True,
        "items": [{"product": product, "price": merged_price, "qty": merged_qty, "location": merged_loc, "is_update": True}],
    }
    next_st, updated, reply = _check_draft_ready(conn, user_id, draft, lang, cfg, dt)
    _save_session(conn, user_id, next_st, updated, now_iso)
    return [(user_id, reply)]


def _unit_price_breakdown(raw_query: str, prod: str, med: int, lang: Language, cfg: AppConfig) -> str | None:
    """Compute a 1-line unit/quantity price estimate (kg, quintal, ton, or N bags) if requested."""
    if not raw_query:
        return None
    norm = normalize(raw_query)
    pack_kg = cfg.products[prod].pack_kg
    per_kg = round(med / pack_kg, 1)
    pname = product_display(prod, cfg)

    for tok in norm.tokens:
        parts = tok.split()
        if len(parts) < 2:
            continue
        try:
            qty_val = float(parts[0])
        except ValueError:
            continue
        unit = " ".join(parts[1:])
        if qty_val <= 0:
            continue
        if unit in {"kg", "kilo", "किलो"}:
            est = int(round(qty_val * (med / pack_kg)))
            return f"{qty_val:g} kg {pname} ≈ ₹{est} (~₹{per_kg}/kg, {pack_kg}kg bag ₹{med})"
        if unit in {"quintal", "qtl", "क्विंटल"}:
            bags = max(1, int(qty_val * 100 // pack_kg))
            est = int(round((qty_val * 100 / pack_kg) * med))
            return f"{qty_val:g} quintal {pname} ({bags} bag @ ₹{med}) ≈ ₹{est}"
        if unit in {"ton", "tonne", "टन"}:
            bags = max(1, int(qty_val * 1000 // pack_kg))
            est = int(round((qty_val * 1000 / pack_kg) * med))
            return f"{qty_val:g} ton {pname} ({bags} bag @ ₹{med}) ≈ ₹{est}"
        if unit in {"bag", "bags", "bori", "bora", "katta", "kattey", "बोरी", "बैग", "बोरा"}:
            bags = max(1, int(qty_val))
            est = bags * med
            return f"{bags} bag {pname} ({pack_kg}kg/bag, ~₹{per_kg}/kg) ≈ ₹{est}"
    return None


def _run_price_check(
    conn: sqlite3.Connection,
    user_id: str,
    prod: str,
    dist: str,
    lang: Language,
    cfg: AppConfig,
    now_iso: str,
    raw_query: str = "",
) -> list[tuple[str, str]]:
    """Query active cluster prices for prod and render min/median/max plus unit breakdown."""
    cluster = cluster_of(dist, cfg)
    rows = conn.execute(
        "SELECT price_per_bag FROM listings WHERE cluster = ? AND product = ? AND status = 'active' AND expires_at > ?",
        (cluster, prod, now_iso),
    ).fetchall()
    if not rows:
        return [(user_id, NO_STOCK_MSGS[lang].format(cluster=cluster_display(cluster, cfg), product=product_display(prod, cfg)))]
    prices = sorted(int(r["price_per_bag"]) for r in rows)
    med = prices[len(prices) // 2]
    base = render("price_check_result", lang, cfg, cluster=cluster_display(cluster, cfg), product=product_display(prod, cfg), min_p=min(prices), median_p=med, max_p=max(prices), count=len(prices))
    unit_line = _unit_price_breakdown(raw_query, prod, med, lang, cfg)
    if unit_line:
        return [(user_id, f"{base}\n{unit_line}")]
    return [(user_id, base)]


def _extract_outlier_note_price(notes: list[str]) -> int | None:
    """Recover explicit out-of-range numeric price from parser notes for outlier confirmation."""
    for n in notes:
        if n.startswith("price_out_of_range:"):
            val = int(n.split(":", 1)[1])
            if 0 < val <= 50_000:
                return val
    return None


def _route_idle(
    conn: sqlite3.Connection,
    user_id: str,
    text: str,
    parsed: ParsedMessage,
    lang: Language,
    cfg: AppConfig,
    dt: datetime,
) -> list[tuple[str, str]]:
    """Handle a message starting from idle state according to parsed intent."""
    now_iso = utc_now_iso(dt)
    user = get_user(conn, user_id)
    profile_dist = str(user["district"]) if user and user["district"] else None

    if parsed.intent in ("yes", "no"):
        return [(user_id, render("nothing_pending", lang, cfg))]

    if parsed.intent == "unknown":
        if "unknown_product" in parsed.notes:
            supported = ", ".join(p.display for p in cfg.products.values())
            return [(user_id, render("unknown_product", lang, cfg, supported=supported))]
        return [(user_id, render("unknown_message", lang, cfg))]

    if parsed.intent == "remove":
        if "remove_all" in parsed.notes:
            ids = remove_all(conn, user_id, now=dt)
            return [(user_id, render("removed", lang, cfg, product="All") if ids else NO_ACTIVE_MSGS[lang])]
        prod = parsed.items[0].product if parsed.items else None
        try:
            ids = remove_listing(conn, user_id, prod, now=dt)
        except AmbiguousProductError as exc:
            _save_session(conn, user_id, "awaiting_which_product", {"action": "remove", "candidates": exc.products}, now_iso)
            return [(user_id, render("ask_which_product", lang, cfg, products=", ".join(product_display(p, cfg) for p in exc.products)))]
        if not ids:
            return [(user_id, NO_ACTIVE_MSGS[lang])]
        return [(user_id, render("removed", lang, cfg, product=product_display(prod, cfg) if prod else "Listing"))]

    if parsed.intent == "price_check":
        prod = parsed.items[0].product if parsed.items else None
        dist = (parsed.items[0].location if parsed.items else None) or profile_dist
        if not prod:
            if "unknown_product" in parsed.notes:
                supported = ", ".join(p.display for p in cfg.products.values())
                return [(user_id, render("unknown_product", lang, cfg, supported=supported))]
            draft = {"flow": "price_check", "raw_query": text, "items": [{"product": None, "location": dist if dist in cfg.locations else None}], "missing_target": {"idx": 0, "field": "product", "retries": 0}}
            _save_session(conn, user_id, "awaiting_missing_field", draft, now_iso)
            return [(user_id, render("ask_missing_product", lang, cfg))]
        if not dist or dist not in cfg.locations:
            draft = {"flow": "price_check", "raw_query": text, "items": [{"product": prod, "location": None}], "missing_target": {"idx": 0, "field": "location", "retries": 0}}
            _save_session(conn, user_id, "awaiting_missing_field", draft, now_iso)
            return [(user_id, render("ask_missing_location", lang, cfg))]
        return _run_price_check(conn, user_id, prod, dist, lang, cfg, now_iso, text)

    if parsed.intent == "update":
        it = parsed.items[0] if parsed.items else ParsedItem()
        price = it.price_per_bag or _extract_outlier_note_price(parsed.notes)
        if it.product is None:
            active_rows = conn.execute(
                "SELECT DISTINCT product FROM listings WHERE vendor_id = ? AND status = 'active'",
                (user_id,),
            ).fetchall()
            if not active_rows:
                return [(user_id, NO_ACTIVE_MSGS[lang])]
            if len(active_rows) > 1:
                cands = [str(r["product"]) for r in active_rows]
                _save_session(conn, user_id, "awaiting_which_product", {"action": "update", "candidates": cands, "price": price, "qty": it.qty_bags, "location": it.location}, now_iso)
                return [(user_id, render("ask_which_product", lang, cfg, products=", ".join(product_display(p, cfg) for p in cands)))]
            chosen = str(active_rows[0]["product"])
            return _start_update_flow(conn, user_id, chosen, price, it.qty_bags, it.location, lang, cfg, dt)
        return _start_update_flow(conn, user_id, it.product, price, it.qty_bags, it.location, lang, cfg, dt)

    if parsed.intent == "listing":
        known = [it for it in parsed.items if it.product is not None]
        if not known:
            if "unknown_product" in parsed.notes:
                supported = ", ".join(p.display for p in cfg.products.values())
                return [(user_id, render("unknown_product", lang, cfg, supported=supported))]
            return [(user_id, render("ask_missing_product", lang, cfg))]
        outlier_price = _extract_outlier_note_price(parsed.notes)
        draft_items: list[dict[str, Any]] = []
        for idx, it in enumerate(known):
            p_val = it.price_per_bag
            loc_val = it.location or profile_dist
            if p_val is None and idx == 0 and outlier_price is not None and loc_val and loc_val in cfg.locations:
                # Only surface an out-of-range price into outlier confirmation when peers exist to compare.
                flagged, _ = compute_outlier(conn, it.product, outlier_price, cluster_of(loc_val, cfg), user_id, cfg, dt)
                if flagged:
                    p_val = outlier_price
            draft_items.append({"product": it.product, "price": p_val, "qty": it.qty_bags, "location": loc_val, "is_update": False})
        unknown_note = render("unknown_product", lang, cfg, supported=", ".join(p.display for p in cfg.products.values())) if len(known) < len(parsed.items) else None
        draft = {"flow": "listing", "is_update": False, "items": draft_items, "unknown_note": unknown_note}
        next_st, updated, reply = _check_draft_ready(conn, user_id, draft, lang, cfg, dt)
        _save_session(conn, user_id, next_st, updated, now_iso)
        return [(user_id, reply)]

    # Buy intent
    it = parsed.items[0] if parsed.items else ParsedItem()
    if it.product is None and "unknown_product" in parsed.notes:
        supported = ", ".join(p.display for p in cfg.products.values())
        return [(user_id, render("unknown_product", lang, cfg, supported=supported))]
    max_price = next((int(n.split(":", 1)[1]) for n in parsed.notes if n.startswith("max_price:")), None)
    loc = it.location or profile_dist
    if it.product is None or it.qty_bags is None or not loc or loc not in cfg.locations:
        draft = {"flow": "buy", "max_price": max_price, "items": [{"product": it.product, "qty": it.qty_bags, "location": loc if loc in cfg.locations else None}]}
        fld = "product" if it.product is None else ("qty" if it.qty_bags is None else "location")
        draft["missing_target"] = {"idx": 0, "field": fld, "retries": 0}
        _save_session(conn, user_id, "awaiting_missing_field", draft, now_iso)
        prod_label = product_display(it.product, cfg) if it.product else "Product"
        return [(user_id, render(f"ask_missing_{fld}", lang, cfg, product=prod_label))]

    req = MatchRequest(user_id, it.product, it.qty_bags, loc, max_price)
    outcome = match_request(conn, req, cfg, now=dt)
    next_st, msg = _render_buy_outcome(outcome, req, lang, cfg)
    _save_session(conn, user_id, next_st, _serialize_outcome(outcome, req) if next_st == "awaiting_buy_pick" else {}, now_iso)
    return [(user_id, msg)]


def handle_message(
    conn: sqlite3.Connection,
    user_id: str,
    text: str,
    msg_id: str,
    cfg: AppConfig,
    now: datetime | None = None,
    rate_limit: int = DEFAULT_RATE_LIMIT_PER_MIN,
) -> list[tuple[str, str]]:
    """Process one inbound message idempotently and return [(recipient_user_id, reply_text)]."""
    dt = _resolve_now(now)
    now_iso = utc_now_iso(dt)

    # 1. Idempotency guard: ignore duplicate message deliveries silently.
    if conn.execute("SELECT 1 FROM processed_messages WHERE msg_id = ?", (msg_id,)).fetchone():
        return []
    conn.execute("INSERT INTO processed_messages (msg_id) VALUES (?)", (msg_id,))

    lang = _resolve_reply_lang(conn, user_id, text, now_iso)

    # 2. Rate limiting check before logging this inbound message.
    if _is_rate_limited(conn, user_id, dt, rate_limit):
        conn.commit()
        return [(user_id, render("rate_limited", lang, cfg))]
    log_event(conn, now_iso, user_id, "msg_received", {"msg_id": msg_id})
    conn.commit()

    # 3. Load session, check 10-minute pending timeout, parse message, and route.
    state, pending, updated_at = _load_session(conn, user_id)
    parsed = parse_message(text, cfg)
    is_expired = False
    if state != "idle" and updated_at:
        elapsed = dt - datetime.fromisoformat(updated_at)
        is_expired = elapsed >= timedelta(minutes=PENDING_TTL_MINUTES)

    if state == "awaiting_buy_pick":
        return _handle_awaiting_buy_pick(conn, user_id, text, parsed, pending, is_expired, lang, cfg, dt)

    if state != "idle" and is_expired:
        _clear_session(conn, user_id, now_iso)
        if parsed.intent in ("yes", "no", "unknown"):
            return [(user_id, render("confirm_expired", lang, cfg))]
        state = "idle"

    if state != "idle":
        return _handle_pending_vendor_states(conn, user_id, text, parsed, state, pending, lang, cfg, dt)

    return _route_idle(conn, user_id, text, parsed, lang, cfg, dt)
