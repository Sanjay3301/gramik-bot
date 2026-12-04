"""Per-user conversational state machine for WhatsApp-style trading flows."""

from __future__ import annotations

import json
import math
import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from gramik.board import (
    AmbiguousProductError,
    BoardError,
    DealRematchError,
    UnauthorizedVendorError,
    apply_update,
    compute_outlier,
    confirm_deal,
    confirm_listing,
    create_pending_listing,
    get_reminder_candidates,
    remove_all,
    remove_listing,
    reserve,
    validate_vendor_identity,
)
from gramik.config import AppConfig
from gramik.db import get_user, log_event, upsert_user, utc_now_iso
from gramik.geo import cluster_of, distance_between_districts
from gramik.lang import ENGLISH_MARKERS, HINGLISH_MARKERS, detect_language
from gramik.matcher import MatchOutcome, MatchRequest, match_request
from gramik.models import Language, ParsedItem, ParsedMessage
from gramik.parser import disambiguate_numbers, find_location, find_products, parse_message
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
ASK_UPDATE_VALUE_MSGS: dict[Language, str] = {
    "hi": "{product} का नया रेट (₹/बैग) या स्टॉक (बैग) बताएं।",
    "hinglish": "{product} ka naya price (₹/bag) ya stock (bag) batayein.",
    "en": "Enter the new price (₹/bag) or stock (bags) for {product}.",
}
UPDATE_TARGET_PREFIX: dict[Language, str] = {
    "hi": "आपकी सक्रिय लिस्टिंग {product} (₹{price}, {qty} बैग) चुनी गई है।\n",
    "hinglish": "Aapki active listing {product} (₹{price}, {qty} bag) chuni gayi hai.\n",
    "en": "Selected your active {product} listing (₹{price}, {qty} bags).\n",
}
START_AGAIN_MSGS: dict[Language, str] = {
    "hi": "बातचीत रीसेट कर दी गई है। आप नया रेट, अपडेट या ऑर्डर भेज सकते हैं।",
    "hinglish": "Conversation reset ho gayi. Naya listing, update, ya order bhej sakte hain.",
    "en": "Conversation reset. Send a fresh listing, update, or buy request anytime.",
}
STOCK_NEGATIVE_MSGS: dict[Language, str] = {
    "hi": "आपके पास केवल {current} बैग उपलब्ध हैं, {delta} बैग कम नहीं किए जा सकते।",
    "hinglish": "Aapke paas sirf {current} bag hain, {delta} bag kam nahi kar sakte.",
    "en": "You only have {current} bags active; cannot subtract {delta} bags.",
}
AMBIGUOUS_STOCK_MSGS: dict[Language, str] = {
    "hi": "स्टॉक जोड़ना है, घटाना है, या कुल नया स्टॉक सेट करना है? कृपया साफ संख्या बताएं (जैसे '50 bag aur aa gaye' या 'stock 300 krdo')।",
    "hinglish": "Stock badhana hai, kam karna hai, ya total naya stock rakhna hai? Kripya saaf batayein (jaise '50 bag aur aa gaye' ya 'stock 300 krdo').",
    "en": "Please clarify whether to add, subtract, or set total bags (e.g. 'add 50 bags' or 'set stock to 300').",
}


def _smalltalk_reply(act: str, role: str, lang: Language) -> str:
    """Return short domain-specific Gramik trading assistant replies for greetings/help/thanks/bye."""
    is_v = role in ("vendor", "both")
    if act == "identity":
        return {
            "hi": "मैं ग्रामिक (Gramik) का कृषि व्यापार सहायक हूँ। मैं खाद (DAP, Urea, MOP, SSP, NPK) के रेट, स्टॉक लिस्टिंग और खरीद-बिक्री में मदद करता हूँ।",
            "hinglish": "Main Gramik ka agricultural trading assistant hoon. Main DAP, Urea, MOP, SSP, NPK ke rate check, stock listing aur buy-sell deals me madad karta hoon.",
            "en": "I am Gramik's agricultural trading assistant. I help distributors and retailers check rates, manage listings, and book fertilizer deals.",
        }[lang]
    if act == "wellbeing":
        return {
            "hi": "मैं बिल्कुल ठीक हूँ! बताइए, आज DAP/Urea/MOP का भाव देखना है, स्टॉक अपडेट करना है, या ऑर्डर लगाना है?",
            "hinglish": "Main badhiya hoon! Batayein aaj DAP/Urea ka rate dekhna hai, stock update karna hai, ya order book karna hai?",
            "en": "Doing well! How can I help you trade today — check rates, update stock, or place an order?",
        }[lang]
    if act == "thanks":
        return {
            "hi": "धन्यवाद! खाद व्यापार से जुड़ी किसी भी मदद के लिए बताएं।",
            "hinglish": "Shukriya! Jab bhi rate, stock update ya order ho, message karein.",
            "en": "You're welcome! Message anytime for rates, stock updates, or orders.",
        }[lang]
    if act == "bye":
        return {
            "hi": "नमस्ते! फिर मिलेंगे। ग्रामिक पर व्यापार के लिए धन्यवाद।",
            "hinglish": "Bye! Phir milenge. Gramik par trade karne ke liye dhanyavad.",
            "en": "Goodbye! Come back anytime to trade on Gramik.",
        }[lang]
    if act == "help":
        if role == "vendor":
            return {
                "hi": "मैं आपका विक्रेता सहायक हूँ: 1) 'मेरा स्टॉक दिखाओ' 2) 'DAP रेट 1400 कर दो' 3) '50 बैग और आ गए' 4) 'DAP लिस्टिंग हटा दो'।",
                "hinglish": "Main Gramik trading bot hoon (Vendor): 'Mera stock dikhao', 'DAP price 1400 krdo', '50 bag aur aa gaye', ya 'DAP listing hata do' likhein.",
                "en": "I'm Gramik's trading bot (Vendor). Try: 'Mera stock dikhao', 'DAP price 1400 krdo', '50 bag aur aa gaye', or 'Remove DAP listing'.",
            }[lang]
        if role == "both":
            return {
                "hi": "मैं ग्रामिक व्यापार सहायक हूँ: विक्रेता हेतु 'मेरा स्टॉक दिखाओ', 'DAP रेट 1400 कर दो'; खरीदार हेतु '100 बैग DAP चाहिए' या 'DAP का भाव क्या है?' लिखें।",
                "hinglish": "Main Gramik trading bot hoon: 'Mera stock dikhao', 'DAP price 1400 krdo', 'DAP ka kya rate hai?', ya '100 bag DAP chahiye Lucknow' likhein.",
                "en": "I'm Gramik's trading assistant. Try: 'Mera stock dikhao', 'DAP price 1400 krdo', 'DAP rate in Lucknow?', or 'Need 100 bags DAP'.",
            }[lang]
        return {
            "hi": "मैं ग्रामिक खरीदार सहायक हूँ: 1) 'DAP का भाव क्या है?' 2) '100 बैग DAP चाहिए लखनऊ' 3) 'सबसे सस्ता DAP दिखाओ'।",
            "hinglish": "Main Gramik trading bot hoon (Buyer): 'DAP ka kya rate hai?', '100 bag DAP chahiye Lucknow', ya 'Sabse sasta DAP dikhao' likhein.",
            "en": "I'm Gramik's trading assistant (Buyer). Try: 'What is DAP price in Lucknow?', 'Need 100 bags DAP', or 'Show cheapest DAP'.",
        }[lang]
    # Default greeting
    if is_v:
        return {
            "hi": "नमस्ते! मैं ग्रामिक व्यापार सहायक हूँ। आप 'मेरा स्टॉक दिखाओ', रेट अपडेट, या नई लिस्टिंग भेज सकते हैं।",
            "hinglish": "Namaste! Main Gramik trading assistant hoon. Aap 'Mera stock dikhao', rate update, ya 'DAP 1400 krdo' bhej sakte hain.",
            "en": "Hello! I'm Gramik's agricultural trading assistant. You can view your stock, post listings, or update rates.",
        }[lang]
    return {
        "hi": "नमस्ते! मैं ग्रामिक व्यापार सहायक हूँ। आप खाद का भाव ('DAP का भाव?') पूछ सकते हैं या ऑर्डर ('100 बैग DAP चाहिए') लगा सकते हैं।",
        "hinglish": "Namaste! Main Gramik trading assistant hoon. Try: 'DAP ka kya rate hai?' ya '100 bag DAP chahiye'.",
        "en": "Hello! I'm Gramik's agricultural trading assistant. Try: 'What is DAP price in Lucknow?' or 'Need 50 bags DAP'.",
    }[lang]


def _detect_update_field(text: str) -> str | None:
    """Detect whether an update request targets price or stock quantity."""
    norm_txt = normalize(text).text
    toks = set(norm_txt.split())
    if toks & {"price", "rate", "bhav", "bhaav", "daam", "dam", "rupay", "rupaye", "रुपये", "रेट", "भाव", "दाम"}:
        return "price"
    if toks & {"stock", "qty", "quantity", "maal", "kitne", "स्टॉक", "माल"}:
        return "qty"
    return None


def _resolve_now(now: datetime | None) -> datetime:
    """Normalize optional simulated clock timestamp to UTC datetime."""
    dt = now if now is not None else datetime.now(timezone.utc)
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _detect_reply_lang(conn: sqlite3.Connection, user_id: str, text: str) -> Language:
    """Detect user reply language purely without auto-provisioning privileged user rows."""
    user = get_user(conn, user_id)
    has_dev = bool(re.search(r"[\u0900-\u097f]", text))
    latin = re.findall(r"[a-zA-Z]+", text.lower())
    # Ignore single prompt field keywords (e.g. "price 1340", "Option 1") so Hinglish users aren't flipped to English.
    non_field_latin = [w for w in latin if w not in {"price", "qty", "product", "location", "stock", "bag", "bags", "rate", "option", "options", "select"}]
    has_cue = has_dev or any(w in HINGLISH_MARKERS or w in ENGLISH_MARKERS for w in non_field_latin)
    detected = detect_language(text)

    if user is None:
        return detected

    lang: Language = detected if has_cue else str(user["lang"])  # type: ignore[assignment]
    if lang not in ("hi", "hinglish", "en"):
        lang = "hinglish"
    if has_cue and lang != user["lang"]:
        conn.execute("UPDATE users SET lang = ? WHERE user_id = ?", (lang, user_id))
        conn.commit()
    return lang


def _ensure_buyer_profile(conn: sqlite3.Connection, user_id: str, lang: Language, now_iso: str) -> None:
    """Provision an unknown chat caller strictly with buyer-only privileges."""
    if get_user(conn, user_id) is None:
        upsert_user(conn, user_id, user_id, "buyer", "", "", lang, now_iso)
        conn.commit()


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
    for row in get_reminder_candidates(conn, dt, reminder_hours=cfg.settings.reminder_hours):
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
        price_str: Any = it["price"]
        qty_str: Any = it["qty"]
        if is_update and it.get("orig_price") is not None and int(it["orig_price"]) != int(it["price"]):
            price_str = f"{it['orig_price']} → ₹{it['price']}"
        if is_update and it.get("orig_qty") is not None and int(it["orig_qty"]) != int(it["qty"]):
            qty_str = f"{it['orig_qty']} → {it['qty']}"
        return render(
            tpl_id,
            lang,
            cfg,
            product=product_display(it["product"], cfg),
            pack_kg=cfg.products[it["product"]].pack_kg,
            price=price_str,
            qty=qty_str,
            location=location_display(it["location"], cfg),
        )
    parts = [
        f"{product_display(it['product'], cfg)} {cfg.products[it['product']].pack_kg}kg ₹{it['price']} ({it['qty']}b, {location_display(it['location'], cfg)})"
        for it in items
    ]
    suffix = {"hi": "सही है? हाँ / नहीं", "hinglish": "Sahi hai? Haan / Nahi", "en": "Confirm? Yes / No"}[lang]
    return f"{' + '.join(parts)}. {suffix}"


def _commit_items(conn: sqlite3.Connection, user_id: str, items: list[dict[str, Any]], lang: Language, cfg: AppConfig, dt: datetime) -> str:
    """Persist confirmed listing or update items after re-verifying vendor auth and ownership."""
    confirm_lines: list[str] = []
    for it in items:
        target_lid = it.get("listing_id")
        action = "update" if it.get("is_update") else "listing"
        auth = validate_vendor_identity(conn, user_id, action=action, listing_id=target_lid)
        if not auth.ok:
            raise UnauthorizedVendorError(auth.reason)
        existing = conn.execute(
            "SELECT listing_id FROM listings WHERE vendor_id = ? AND product = ? AND status IN ('active', 'sold_out')",
            (user_id, it["product"]),
        ).fetchone()
        if it.get("is_update") or existing is not None:
            apply_update(
                conn,
                user_id,
                it["product"],
                cfg,
                price_per_bag=it["price"],
                stock_bags=it["qty"],
                district=it["location"],
                now=dt,
                target_listing_id=target_lid,
            )
            tpl = "update_live" if it.get("is_update") else "listing_live"
        else:
            res = create_pending_listing(conn, user_id, it["product"], it["price"], it["qty"], it["location"], cfg, now=dt)
            confirm_listing(conn, res.listing_id, now=dt, cfg=cfg)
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
    """Format buyer match response (<=3 lines) showing both bags and product-specific kg."""
    prod = product_display(req.product, cfg)
    pack_kg = cfg.products[req.product].pack_kg
    bag_word = "बैग" if lang == "hi" else "bag"
    qty_label = f"{req.qty_bags} {bag_word} ({req.qty_bags * pack_kg}kg)"
    if outcome.kind == "top_matches":
        opts_line = format_options_line(outcome.options, cfg, pack_kg=pack_kg)
        body = render("top_matches", lang, cfg, product=prod, qty=qty_label, options=opts_line)
        return "awaiting_buy_pick", f"{body}\n{render('pick_prompt', lang, cfg)}"
    if outcome.kind == "split_plan" and outcome.split:
        legs_line = format_split_legs(outcome.split.legs, cfg, pack_kg=pack_kg)
        body = render("split_plan", lang, cfg, qty=qty_label, total=outcome.split.total_amount, blended=outcome.split.blended_price, legs=legs_line)
        return "awaiting_buy_pick", f"{body}\n{render('pick_prompt', lang, cfg)}"
    if outcome.kind == "partial_cover" and outcome.partial:
        p = outcome.partial
        hint = f"{location_display(p.nearest_best.district, cfg)} ₹{round(p.nearest_best.price_per_bag / pack_kg, 2):g}/kg (₹{p.nearest_best.price_per_bag}/bag)" if p.nearest_best else "-"
        nc = cluster_display(p.nearest_cluster, cfg) if p.nearest_cluster else "-"
        body = render("partial_cover", lang, cfg, cluster=cluster_display(p.cluster, cfg), available=f"{p.available_bags} ({p.available_bags * pack_kg}kg)", shortfall=f"{p.shortfall_bags} ({p.shortfall_bags * pack_kg}kg)", nearest_cluster=nc, nearest_hint=hint)
        return "awaiting_buy_pick", f"{body}\n{render('pick_prompt', lang, cfg)}"
    if outcome.kind == "nearest_cluster" and outcome.nearest_cluster:
        nc_name = cluster_display(outcome.nearest_cluster, cfg)
        cl_name = cluster_display(outcome.cluster or "", cfg)
        if outcome.split and outcome.split.legs:
            legs_line = format_split_legs(outcome.split.legs, cfg, pack_kg=pack_kg)
            avg_dist = round(sum(l.distance_km for l in outcome.split.legs) / len(outcome.split.legs), 1)
            best_str = f"split ₹{outcome.split.total_amount} (~{avg_dist:g}km): {legs_line}"
        elif outcome.options:
            best = outcome.options[0]
            best_str = (
                f"{location_display(best.district, cfg)} (~{best.distance_km:g}km) ₹{round(best.price_per_bag / pack_kg, 2):g}/kg "
                f"(₹{best.price_per_bag}/{pack_kg}kg bag, {best.available_bags} bag / {best.available_bags * pack_kg}kg)"
            )
        else:
            best_str = "-"
        body = render("no_match_nearest_cluster", lang, cfg, cluster=cl_name, product=prod, nearest_cluster=nc_name, best_option=best_str)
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
    idempotency_key: str | None = None,
) -> list[tuple[str, str]]:
    """Reserve and confirm deal atomically, advancing multi-product buy_queue or rematching."""
    now_iso = utc_now_iso(dt)
    req_data = pending["req"]
    req = MatchRequest(**req_data)
    try:
        for lid, bags in allocations:
            reserve(conn, lid, user_id, bags, now=dt, ttl_minutes=cfg.settings.reservation_ttl_minutes)
        deal_id = confirm_deal(conn, user_id, allocations, now=dt, idempotency_key=idempotency_key)
    except DealRematchError:
        fresh = match_request(conn, req, cfg, now=dt)
        if fresh.kind in ("top_matches", "nearest_cluster") and fresh.options:
            next_p = _serialize_outcome(fresh, req)
            if "buy_queue" in pending:
                next_p["buy_queue"] = pending["buy_queue"]
                next_p["queue_idx"] = pending.get("queue_idx", 0)
            _save_session(conn, user_id, "awaiting_buy_pick", next_p, now_iso)
            opts_line = format_options_line(fresh.options, cfg, pack_kg=cfg.products[req.product].pack_kg)
            return [(user_id, f"{render('sold_out_rematch', lang, cfg, options=opts_line)}\n{render('pick_prompt', lang, cfg)}")]
        next_st, fallback_msg = _render_buy_outcome(fresh, req, lang, cfg)
        _save_session(conn, user_id, next_st, _serialize_outcome(fresh, req) if next_st == "awaiting_buy_pick" else {}, now_iso)
        return [(user_id, fallback_msg)]

    queue: list[dict[str, Any]] = list(pending.get("buy_queue") or [])
    q_idx = int(pending.get("queue_idx", 0))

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
    pack_kg = cfg.products[str(deal["product"])].pack_kg
    buyer_msg = render(
        "deal_confirmed_buyer",
        lang,
        cfg,
        product=product_display(str(deal["product"]), cfg),
        qty=f"{int(deal['total_bags'])} ({int(deal['total_bags']) * pack_kg}kg)",
        total=int(deal["total_amount"]),
        vendor_details=", ".join(vendor_parts),
    )

    # Advance sequentially if multi-product buy_queue has more products pending.
    for next_pos in range(q_idx + 1, len(queue)):
        next_req = MatchRequest(**queue[next_pos]["req"])
        next_outcome = match_request(conn, next_req, cfg, now=dt)
        next_st, next_msg = _render_buy_outcome(next_outcome, next_req, lang, cfg)
        if next_st == "awaiting_buy_pick":
            next_payload = _serialize_outcome(next_outcome, next_req)
            next_payload["buy_queue"] = queue
            next_payload["queue_idx"] = next_pos
            _save_session(conn, user_id, "awaiting_buy_pick", next_payload, now_iso)
            next_flat = " ".join(next_msg.splitlines())
            combined = "\n".join([buyer_msg, f"[{next_pos + 1}/{len(queue)}] {next_flat}"][:3])
            return [(user_id, combined)] + replies
        buyer_msg = "\n".join([buyer_msg, next_msg][:3])

    _clear_session(conn, user_id, now_iso)
    return [(user_id, buyer_msg)] + replies


def _parse_pick_allocations(text: str, pending: dict[str, Any]) -> list[tuple[int, int]] | None:
    """Map buyer pick ('1', 'Option 1 select karo', 'split theek hai', 'dono lo') to (listing_id, bags)."""
    norm_txt = normalize(text).text
    kind = pending["kind"]
    req_qty = int(pending["req"]["qty_bags"])
    if kind in ("split_plan", "partial_cover") or (kind == "nearest_cluster" and pending.get("legs")):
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


def _render_buy_pick_prompt(pending: dict[str, Any], lang: Language, cfg: AppConfig, show_all: bool = False) -> str:
    """Format stored match options or split legs cleanly for repeat or 'more options' requests."""
    req = MatchRequest(**pending["req"])
    kind = pending["kind"]
    if kind in ("top_matches", "nearest_cluster"):
        pack_kg = cfg.products[req.product].pack_kg
        bag_word = "बैग" if lang == "hi" else "bag"
        opts = pending["options"] if show_all else pending["options"][:3]
        opts_str = " | ".join(
            f"({i+1}) {location_display(o['district'], cfg)} ₹{round(int(o['price_per_bag']) / pack_kg, 2):g}/kg (₹{o['price_per_bag']}/{pack_kg}kg, {o['available_bags']} bag)"
            for i, o in enumerate(opts)
        )
        msg = render("top_matches", lang, cfg, product=product_display(req.product, cfg), qty=f"{req.qty_bags} {bag_word} ({req.qty_bags * pack_kg}kg)", options=opts_str)
    else:
        legs_str = " + ".join(f"{location_display(l['district'], cfg)} {l['bags']} bag @₹{l['price_per_bag']}" for l in pending["legs"])
        msg = f"{legs_str}"
    return f"{msg}\n{render('pick_prompt', lang, cfg)}"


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
    msg_id: str = "",
) -> list[tuple[str, str]]:
    """Handle buyer option selection, 'more options', expiry rematch, cancellation, or new intent."""
    now_iso = utc_now_iso(dt)
    if "chat_act:start_again" in parsed.notes:
        _clear_session(conn, user_id, now_iso)
        return [(user_id, START_AGAIN_MSGS[lang])]
    if "chat_act:help" in parsed.notes:
        return [(user_id, f"{render('pick_prompt', lang, cfg)}")]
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

    if "chat_act:more_options" in parsed.notes or "chat_act:repeat" in parsed.notes:
        return [(user_id, _render_buy_pick_prompt(pending, lang, cfg, show_all=True))]

    if "chat_act:confirm_deal" in parsed.notes and not extract_numbers(text):
        opts = pending.get("options") or []
        if pending.get("legs") or len(opts) == 1:
            allocs = [(int(l["listing_id"]), int(l["bags"])) for l in pending["legs"]] if pending.get("legs") else [(int(opts[0]["listing_id"]), min(int(pending["req"]["qty_bags"]), int(opts[0]["available_bags"])))]
            idem = f"msg:{msg_id}" if msg_id else None
            return _execute_buy_pick(conn, user_id, pending, allocs, lang, cfg, dt, idempotency_key=idem)
        choose_msg = {
            "hi": f"कृपया चुनने के लिए विकल्प नंबर लिखें (1–{len(opts)})।",
            "hinglish": f"Kaunsa option confirm karna hai? Number likhein (1–{len(opts)}).",
            "en": f"Which option should I confirm? Reply with a number (1–{len(opts)}).",
        }[lang]
        return [(user_id, f"{choose_msg}\n{render('pick_prompt', lang, cfg)}")]

    allocs = _parse_pick_allocations(text, pending)
    if allocs is None:
        return [(user_id, _render_buy_pick_prompt(pending, lang, cfg))]
    idem = f"msg:{msg_id}" if msg_id else None
    return _execute_buy_pick(conn, user_id, pending, allocs, lang, cfg, dt, idempotency_key=idem)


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
    d_price, d_qty, d_notes = disambiguate_numbers(text, item.get("product"), cfg, is_buy=False)
    has_frac = "fractional_rounded_down" in d_notes or any(n.startswith("fractional_bags:") for n in d_notes)
    if any(w in tokens for w in ("qty", "quantity", "stock", "bag", "bags", "bori", "katta", "kg", "kilo", "quintal", "qtl", "ton")):
        if d_qty is not None and not has_frac:
            item["qty"] = d_qty
            return True
        return False
    if any(w in tokens for w in ("price", "rate", "bhav")) and (d_price is not None or nums):
        item["price"] = d_price if d_price is not None else int(nums[0])
        item["outlier_accepted"] = False
        return True
    if nums:
        if d_price is not None and d_qty is None:
            item["price"] = d_price
            item["outlier_accepted"] = False
            return True
        if has_frac:
            return False
        val = int(nums[0])
        low, high = cfg.products[item["product"]].price_range_per_bag
        if low <= val <= high:
            item["price"] = val
            item["outlier_accepted"] = False
        else:
            item["qty"] = d_qty if d_qty is not None else val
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
    prod = item.get("product")
    is_buy = draft.get("flow") == "buy"
    d_price, d_qty, d_notes = disambiguate_numbers(text, prod, cfg, is_buy=is_buy)
    has_frac = any(n.startswith("fractional_bags:") for n in d_notes)
    if fld == "update_value":
        norm_txt = normalize(text).text
        toks = set(norm_txt.split())
        nums = extract_numbers(text)
        explicit_qty_unit = toks & {"stock", "qty", "quantity", "bag", "bags", "bori", "bora", "katta", "kg", "kilo", "quintal", "qtl", "ton", "tonne", "बोरी", "बैग", "बोरा", "किलो", "क्विंटल", "टन"}
        explicit_price_cue = toks & {"price", "rate", "bhav", "bhaav", "daam", "dam", "₹", "rs", "/bag", "/kg", "/qtl", "/quintal"}
        if explicit_qty_unit and not explicit_price_cue:
            if has_frac:
                return False, "fractional_bags"
            if d_qty is not None:
                item["qty"] = d_qty
                draft["needs_change"] = False
                return True, None
        if d_price is not None:
            item["price"] = d_price
            item["outlier_accepted"] = False
            draft["needs_change"] = False
            return True, None
        outlier_val = _extract_outlier_note_price(d_notes)
        if outlier_val is not None:
            item["price"] = outlier_val
            item["outlier_accepted"] = False
            draft["needs_change"] = False
            return True, None
        if explicit_qty_unit and not explicit_price_cue and nums and float(nums[0]) > 0 and float(nums[0]) == math.floor(float(nums[0])):
            item["qty"] = int(nums[0])
            draft["needs_change"] = False
            return True, None
        if nums and float(nums[0]) > 0:
            if explicit_price_cue or d_qty is None:
                item["price"] = int(nums[0])
                item["outlier_accepted"] = False
                draft["needs_change"] = False
                return True, None
            if not has_frac:
                item["qty"] = d_qty
                draft["needs_change"] = False
                return True, None
        return False, None
    if fld == "price":
        if d_price is not None:
            item["price"] = d_price
            item["outlier_accepted"] = False
            return True, None
        outlier_val = _extract_outlier_note_price(d_notes)
        if outlier_val is not None:
            item["price"] = outlier_val
            item["outlier_accepted"] = False
            return True, None
        nums = extract_numbers(text)
        if not nums or int(nums[0]) <= 0:
            return False, None
        item["price"] = int(nums[0])
        item["outlier_accepted"] = False
        return True, None
    if any(n.startswith("fractional_bags:") for n in d_notes):
        return False, "fractional_bags"
    if d_qty is not None:
        item["qty"] = d_qty
        return True, None
    nums = extract_numbers(text)
    if not nums or float(nums[0]) <= 0 or float(nums[0]) != math.floor(float(nums[0])):
        return False, None
    item["qty"] = int(nums[0])
    return True, None


def _apply_self_correction_in_pending(
    conn: sqlite3.Connection,
    user_id: str,
    pending: dict[str, Any],
    parsed: ParsedMessage,
    lang: Language,
    cfg: AppConfig,
    dt: datetime,
) -> list[tuple[str, str]] | None:
    """Apply '1400 nahi 1450' self-correction cleanly without cancelling pending draft."""
    corr_note = next((n for n in parsed.notes if n.startswith("self_correct:")), None)
    if not corr_note or not pending.get("items"):
        return None
    new_val = int(corr_note.split(":", 1)[1])
    if new_val <= 0:
        return None
    idx = int(pending.get("outlier_idx", 0))
    pending["items"][idx]["price"] = new_val
    pending["items"][idx]["outlier_accepted"] = False
    pending["needs_change"] = False
    now_iso = utc_now_iso(dt)
    next_st, updated, reply = _check_draft_ready(conn, user_id, pending, lang, cfg, dt)
    _save_session(conn, user_id, next_st, updated, now_iso)
    return [(user_id, reply)]


def _handle_intent_choice_reply(
    conn: sqlite3.Connection,
    user_id: str,
    text: str,
    parsed: ParsedMessage,
    pending: dict[str, Any],
    lang: Language,
    cfg: AppConfig,
    dt: datetime,
) -> list[tuple[str, str]]:
    """Route numbered or keyword reply after entity-aware fallback prompt."""
    now_iso = utc_now_iso(dt)
    if parsed.intent == "no" or "chat_act:start_again" in parsed.notes:
        _clear_session(conn, user_id, now_iso)
        return [(user_id, CANCEL_MSGS[lang])]

    norm_txt = normalize(text).text
    toks = set(norm_txt.split())
    nums = extract_numbers(text)
    roles = pending.get("allowed_actions") or ["rate_check", "buy"]
    chosen_action: str | None = None
    if nums and isinstance(nums[0], int) and 1 <= nums[0] <= len(roles):
        chosen_action = str(roles[nums[0] - 1])
    elif toks & {"rate", "bhav", "bhaav", "price", "check"}:
        chosen_action = "rate_check"
    elif toks & {"buy", "purchase", "kharid", "kharidna", "order", "lena"}:
        chosen_action = "buy"
    elif toks & {"update", "change", "edit", "badal"}:
        chosen_action = "update"
    elif toks & {"listing", "sell", "bech", "bechna", "list"}:
        chosen_action = "listing"
    elif toks & {"remove", "hata", "delete"}:
        chosen_action = "remove"

    if not chosen_action or chosen_action not in roles:
        _save_session(conn, user_id, "awaiting_intent_choice", pending, now_iso)
        return [(user_id, str(pending.get("prompt_text") or render("unknown_message", lang, cfg)))]

    _clear_session(conn, user_id, now_iso)
    synthetic_parsed = ParsedMessage(
        raw=text,
        language=lang,
        intent=chosen_action if chosen_action != "rate_check" else "price_check",  # type: ignore[arg-type]
        items=[
            ParsedItem(
                product=pending.get("product"),
                price_per_bag=pending.get("price"),
                qty_bags=pending.get("qty"),
                location=pending.get("location"),
            )
        ],
        confidence="medium",
    )
    return _route_idle(conn, user_id, text, synthetic_parsed, lang, cfg, dt)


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

    if "chat_act:start_again" in parsed.notes:
        _clear_session(conn, user_id, now_iso)
        return [(user_id, START_AGAIN_MSGS[lang])]

    if state == "awaiting_intent_choice":
        return _handle_intent_choice_reply(conn, user_id, text, parsed, pending, lang, cfg, dt)

    if state in ("awaiting_listing_confirm", "awaiting_outlier_confirm", "awaiting_correction", "awaiting_missing_field"):
        corr_reply = _apply_self_correction_in_pending(conn, user_id, pending, parsed, lang, cfg, dt)
        if corr_reply is not None:
            return corr_reply

    if "chat_act:help" in parsed.notes or "chat_act:repeat" in parsed.notes:
        if state == "awaiting_listing_confirm":
            return [(user_id, _format_readback(pending["items"], lang, cfg, is_update=bool(pending.get("is_update"))))]
        if state == "awaiting_outlier_confirm":
            it_o = pending["items"][int(pending.get("outlier_idx", 0))]
            _, med_o = compute_outlier(conn, it_o["product"], it_o["price"], cluster_of(it_o["location"], cfg), user_id, cfg, dt)
            return [(user_id, render("outlier_warning", lang, cfg, product=product_display(it_o["product"], cfg), price=it_o["price"], median=int(round(med_o or it_o["price"]))))]
        if state == "awaiting_missing_field":
            tgt = pending["missing_target"]
            it_m = pending["items"][int(tgt["idx"])]
            p_lbl = product_display(it_m["product"], cfg) if it_m.get("product") else "Product"
            return [(user_id, ASK_UPDATE_VALUE_MSGS[lang].format(product=p_lbl) if tgt["field"] == "update_value" else render(f"ask_missing_{tgt['field']}", lang, cfg, product=p_lbl))]
        if state == "awaiting_which_product":
            return [(user_id, render("ask_which_product", lang, cfg, products=", ".join(product_display(p, cfg) for p in pending.get("candidates", []))))]
        return [(user_id, CORRECTION_PROMPTS[lang])]

    # E7.3: Complete new domain intent (with its own product or remove_all) replaces an unconfirmed draft,
    # while keeping active multi-turn update drafts alive for follow-up product/price/qty turns.
    has_new_product = any(it.product is not None for it in parsed.items)
    current_prod = pending["items"][0].get("product") if pending.get("items") else None
    same_update_product = bool(
        pending.get("is_update")
        and state == "awaiting_missing_field"
        and "unknown_product" not in parsed.notes
        and parsed.intent in ("listing", "update", "unknown")
        and (
            not has_new_product
            or parsed.items[0].product == current_prod
            or (parsed.intent == "listing" and parsed.items[0].qty_bags is None)
        )
    )
    is_full_new_intent = (
        not same_update_product
        and parsed.intent in ("listing", "buy", "remove", "price_check")
        and (has_new_product or "remove_all" in parsed.notes or "unknown_product" in parsed.notes)
    )
    if is_full_new_intent and (state != "awaiting_missing_field" or has_new_product or "unknown_product" in parsed.notes):
        if state in ("awaiting_listing_confirm", "awaiting_outlier_confirm", "awaiting_correction", "awaiting_missing_field"):
            _clear_session(conn, user_id, now_iso)
            replies = _route_idle(conn, user_id, text, parsed, lang, cfg, dt)
            first_uid, first_msg = replies[0]
            combined = f"{REPLACED_PREFIX[lang]} {first_msg}"
            return [(first_uid, "\n".join(combined.splitlines()[:3]))] + replies[1:]

    if state == "awaiting_listing_confirm":
        if parsed.intent == "yes":
            try:
                msg = _commit_items(conn, user_id, pending["items"], lang, cfg, dt)
            except UnauthorizedVendorError:
                _clear_session(conn, user_id, now_iso)
                return [(user_id, render("unauthorized_role", lang, cfg))]
            _clear_session(conn, user_id, now_iso)
            return [(user_id, msg)]
        if parsed.intent == "no":
            norm_no = normalize(text).text
            if any(w in norm_no for w in ("cancel", "rehne do", "chhod do", "drop", "mat karo", "रद्द", "छोड़ दो", "रहने दो")):
                _clear_session(conn, user_id, now_iso)
                return [(user_id, CANCEL_MSGS[lang])]
            _save_session(conn, user_id, "awaiting_correction", pending, now_iso)
            return [(user_id, CORRECTION_PROMPTS[lang])]
        return [(user_id, _format_readback(pending["items"], lang, cfg, is_update=bool(pending.get("is_update"))))]

    if state == "awaiting_outlier_confirm":
        o_idx = int(pending.get("outlier_idx", 0))
        if parsed.intent == "yes":
            pending["items"][o_idx]["outlier_accepted"] = True
            next_st, updated, reply = _check_draft_ready(conn, user_id, pending, lang, cfg, dt)
            if next_st == "awaiting_listing_confirm":
                try:
                    msg = _commit_items(conn, user_id, updated["items"], lang, cfg, dt)
                except UnauthorizedVendorError:
                    _clear_session(conn, user_id, now_iso)
                    return [(user_id, render("unauthorized_role", lang, cfg))]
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

        target = pending["missing_target"]
        fld = str(target["field"])
        # Preserve pending update context if vendor sends a product clarification like "DPA bag ka" before giving a value.
        if pending.get("is_update") and fld in ("price", "qty", "update_value") and not extract_numbers(text):
            prods_ctx, p_notes_ctx = find_products(text, cfg)
            if "unknown_product" in p_notes_ctx and not prods_ctx:
                supported = ", ".join(p.display for p in cfg.products.values())
                return [(user_id, render("unknown_product", lang, cfg, supported=supported))]
            if prods_ctx:
                chosen_ctx = prods_ctx[0]
                row_ctx = conn.execute(
                    "SELECT * FROM listings WHERE vendor_id = ? AND product = ? AND status IN ('active', 'sold_out') ORDER BY listing_id DESC LIMIT 1",
                    (user_id, chosen_ctx),
                ).fetchone()
                if row_ctx is not None:
                    it0 = pending["items"][int(target["idx"])]
                    it0["product"] = chosen_ctx
                    it0["listing_id"] = int(row_ctx["listing_id"])
                    it0["location"] = str(row_ctx["district"])
                    it0["orig_price"] = int(row_ctx["price_per_bag"])
                    it0["orig_qty"] = int(row_ctx["stock_bags"])
                    if fld == "price":
                        it0["qty"] = int(row_ctx["stock_bags"])
                    elif fld == "qty":
                        it0["price"] = int(row_ctx["price_per_bag"])
                    else:
                        it0["price"] = int(row_ctx["price_per_bag"])
                        it0["qty"] = int(row_ctx["stock_bags"])
                    target["retries"] = 0
                    _save_session(conn, user_id, "awaiting_missing_field", pending, now_iso)
                    p_disp = product_display(chosen_ctx, cfg)
                    msg = ASK_UPDATE_VALUE_MSGS[lang].format(product=p_disp) if fld == "update_value" else render(f"ask_missing_{fld}", lang, cfg, product=p_disp)
                    return [(user_id, msg)]
                active_alt = conn.execute("SELECT DISTINCT product FROM listings WHERE vendor_id = ? AND status = 'active'", (user_id,)).fetchall()
                if not active_alt:
                    _clear_session(conn, user_id, now_iso)
                    return [(user_id, NO_ACTIVE_MSGS[lang])]
                return [(user_id, render("ask_which_product", lang, cfg, products=", ".join(product_display(str(r["product"]), cfg) for r in active_alt)))]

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
            if err_tpl == "fractional_bags":
                it_f = pending["items"][int(target["idx"])]
                prod_f = it_f.get("product")
                if prod_f and prod_f in cfg.products:
                    frac_notes = disambiguate_numbers(text, prod_f, cfg, is_buy=(pending.get("flow") == "buy"))[2]
                    frac_ex = next((float(n.split(":", 1)[1]) for n in frac_notes if n.startswith("fractional_bags:")), None)
                    if frac_ex is not None:
                        pack_kg = cfg.products[prod_f].pack_kg
                        low_b, high_b = max(1, math.floor(frac_ex)), math.ceil(frac_ex)
                        opts_txt = f"{low_b} ({low_b * pack_kg}kg) / {high_b} ({high_b * pack_kg}kg)"
                        return [(user_id, render("fractional_clarify", lang, cfg, product=product_display(prod_f, cfg), pack_kg=pack_kg, options=opts_txt))]
            fld = target["field"]
            it = pending["items"][int(target["idx"])]
            prod_label = product_display(it["product"], cfg) if it.get("product") else "Product"
            if fld == "update_value":
                return [(user_id, ASK_UPDATE_VALUE_MSGS[lang].format(product=prod_label))]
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

        # If this was a buy flow waiting on missing fields across 1 or more items, run now.
        if pending.get("flow") == "buy":
            for b_idx, it in enumerate(pending["items"]):
                if not it.get("product"):
                    pending["missing_target"] = {"idx": b_idx, "field": "product", "retries": 0}
                    _save_session(conn, user_id, "awaiting_missing_field", pending, now_iso)
                    return [(user_id, render("ask_missing_product", lang, cfg))]
                if not it.get("qty"):
                    pending["missing_target"] = {"idx": b_idx, "field": "qty", "retries": 0}
                    _save_session(conn, user_id, "awaiting_missing_field", pending, now_iso)
                    return [(user_id, render("ask_missing_qty", lang, cfg, product=product_display(it["product"], cfg)))]
                if not it.get("location") or it["location"] not in cfg.locations:
                    pending["missing_target"] = {"idx": b_idx, "field": "location", "retries": 0}
                    _save_session(conn, user_id, "awaiting_missing_field", pending, now_iso)
                    return [(user_id, render("ask_missing_location", lang, cfg))]
            return _dispatch_buy_items(conn, user_id, pending["items"], pending.get("max_price"), lang, cfg, dt)

        next_st, updated, reply = _check_draft_ready(conn, user_id, pending, lang, cfg, dt)
        _save_session(conn, user_id, next_st, updated, now_iso)
        return [(user_id, reply)]

    if state == "awaiting_which_product":
        if parsed.intent == "no":
            _clear_session(conn, user_id, now_iso)
            return [(user_id, CANCEL_MSGS[lang])]
        auth = validate_vendor_identity(conn, user_id, action=str(pending.get("action") or "update"))
        if not auth.ok:
            _clear_session(conn, user_id, now_iso)
            return [(user_id, render("unauthorized_role", lang, cfg))]
        if "remove_all" in parsed.notes and pending.get("action") == "remove":
            remove_all(conn, user_id, now=dt)
            _clear_session(conn, user_id, now_iso)
            return [(user_id, render("removed", lang, cfg, product="All"))]
        prods, p_notes = find_products(text, cfg)
        if not prods and "unknown_product" in p_notes:
            supported = ", ".join(p.display for p in cfg.products.values())
            return [(user_id, render("unknown_product", lang, cfg, supported=supported))]
        if not prods or prods[0] not in pending.get("candidates", []):
            return [(user_id, render("ask_which_product", lang, cfg, products=", ".join(product_display(p, cfg) for p in pending["candidates"])))]
        chosen = prods[0]
        _clear_session(conn, user_id, now_iso)
        if pending.get("action") == "remove":
            remove_listing(conn, user_id, chosen, now=dt)
            return [(user_id, render("removed", lang, cfg, product=product_display(chosen, cfg)))]
        follow_p = pending.get("price")
        follow_q = pending.get("qty")
        follow_frac = pending.get("fractional_exact")
        if extract_numbers(text):
            fp_parsed = parse_message(text, cfg)
            fp_item = fp_parsed.items[0] if fp_parsed.items else ParsedItem()
            if follow_p is None:
                follow_p = fp_item.price_per_bag or _extract_outlier_note_price(fp_parsed.notes)
            if follow_q is None:
                follow_q = fp_item.qty_bags
            if follow_frac is None:
                follow_frac = next((float(n.split(":", 1)[1]) for n in fp_parsed.notes if n.startswith("fractional_bags:")), None)
        return _start_update_flow(
            conn,
            user_id,
            chosen,
            follow_p,
            follow_q,
            pending.get("location"),
            lang,
            cfg,
            dt,
            fractional_exact=follow_frac,
            requested_field=pending.get("update_field"),
            stock_delta=pending.get("stock_delta"),
        )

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
    fractional_exact: float | None = None,
    requested_field: str | None = None,
    proposed_single: bool = False,
    stock_delta: str | None = None,
) -> list[tuple[str, str]]:
    """Merge partial update fields (or relative +/- stock delta) against existing listing without unchanged confirms."""
    now_iso = utc_now_iso(dt)
    row = conn.execute(
        "SELECT * FROM listings WHERE vendor_id = ? AND product = ? AND status IN ('active', 'sold_out') ORDER BY listing_id DESC LIMIT 1",
        (user_id, product),
    ).fetchone()
    listing_id = int(row["listing_id"]) if row else None
    auth = validate_vendor_identity(conn, user_id, action="update", listing_id=listing_id)
    if not auth.ok:
        return [(user_id, render("unauthorized_role", lang, cfg))]
    user = get_user(conn, user_id)
    orig_price = int(row["price_per_bag"]) if row else None
    orig_qty = int(row["stock_bags"]) if row else None
    merged_loc = location or (str(row["district"]) if row else (str(user["district"]) if user and user["district"] else None))

    if stock_delta == "ambiguous":
        return [(user_id, AMBIGUOUS_STOCK_MSGS[lang])]

    if fractional_exact is not None:
        merged_price = price if price is not None else orig_price
        pack_kg = cfg.products[product].pack_kg
        low_b = max(1, math.floor(fractional_exact))
        high_b = math.ceil(fractional_exact)
        opts_txt = f"{low_b} ({low_b * pack_kg}kg) / {high_b} ({high_b * pack_kg}kg)"
        draft: dict[str, Any] = {
            "flow": "listing",
            "is_update": True,
            "items": [{"product": product, "listing_id": listing_id, "price": merged_price, "qty": None, "location": merged_loc, "orig_price": orig_price, "orig_qty": orig_qty, "is_update": True}],
            "missing_target": {"idx": 0, "field": "qty", "retries": 0},
        }
        _save_session(conn, user_id, "awaiting_missing_field", draft, now_iso)
        return [(user_id, render("fractional_clarify", lang, cfg, product=product_display(product, cfg), pack_kg=pack_kg, options=opts_txt))]

    if stock_delta in ("add", "sub") and qty is not None:
        if orig_qty is None:
            return [(user_id, NO_ACTIVE_MSGS[lang])]
        new_qty = orig_qty + qty if stock_delta == "add" else orig_qty - qty
        if new_qty < 0:
            return [(user_id, STOCK_NEGATIVE_MSGS[lang].format(current=orig_qty, delta=qty))]
        qty = new_qty

    # Never confirm an unchanged existing listing when no new price or quantity was provided.
    if price is None and qty is None:
        if row is None:
            active_alt = conn.execute("SELECT DISTINCT product FROM listings WHERE vendor_id = ? AND status = 'active'", (user_id,)).fetchall()
            if len(active_alt) > 1:
                cands = [str(r["product"]) for r in active_alt]
                _save_session(conn, user_id, "awaiting_which_product", {"action": "update", "candidates": cands, "location": location, "update_field": requested_field}, now_iso)
                return [(user_id, render("ask_which_product", lang, cfg, products=", ".join(product_display(p, cfg) for p in cands)))]
            if len(active_alt) == 0:
                return [(user_id, NO_ACTIVE_MSGS[lang])]
        prod_disp = product_display(product, cfg)
        prefix = UPDATE_TARGET_PREFIX[lang].format(product=prod_disp, price=orig_price, qty=orig_qty) if (proposed_single and row is not None) else ""
        if requested_field == "price":
            target_fld = "price"
            draft_price, draft_qty = None, orig_qty
            ask_msg = render("ask_missing_price", lang, cfg, product=prod_disp)
        elif requested_field == "qty":
            target_fld = "qty"
            draft_price, draft_qty = orig_price, None
            ask_msg = render("ask_missing_qty", lang, cfg, product=prod_disp)
        else:
            target_fld = "update_value"
            draft_price, draft_qty = orig_price, orig_qty
            ask_msg = ASK_UPDATE_VALUE_MSGS[lang].format(product=prod_disp)
        draft = {
            "flow": "listing",
            "is_update": True,
            "needs_change": True,
            "items": [{"product": product, "listing_id": listing_id, "price": draft_price, "qty": draft_qty, "location": merged_loc, "orig_price": orig_price, "orig_qty": orig_qty, "is_update": True}],
            "missing_target": {"idx": 0, "field": target_fld, "retries": 0},
        }
        _save_session(conn, user_id, "awaiting_missing_field", draft, now_iso)
        return [(user_id, f"{prefix}{ask_msg}")]

    merged_price = price if price is not None else orig_price
    merged_qty = qty if qty is not None else orig_qty
    draft = {
        "flow": "listing",
        "is_update": True,
        "items": [{"product": product, "listing_id": listing_id, "price": merged_price, "qty": merged_qty, "location": merged_loc, "orig_price": orig_price, "orig_qty": orig_qty, "is_update": True}],
    }
    next_st, updated, reply = _check_draft_ready(conn, user_id, draft, lang, cfg, dt)
    _save_session(conn, user_id, next_st, updated, now_iso)
    return [(user_id, reply)]


def _dispatch_buy_items(
    conn: sqlite3.Connection,
    user_id: str,
    buy_items: list[dict[str, Any]],
    max_price: int | None,
    lang: Language,
    cfg: AppConfig,
    dt: datetime,
) -> list[tuple[str, str]]:
    """Run independent matching for 1 or more requested products and enter buy_pick or no_stock."""
    now_iso = utc_now_iso(dt)
    if len(buy_items) == 1:
        it = buy_items[0]
        req = MatchRequest(user_id, it["product"], int(it["qty"]), it["location"], it.get("max_price", max_price))
        outcome = match_request(conn, req, cfg, now=dt)
        next_st, msg = _render_buy_outcome(outcome, req, lang, cfg)
        _save_session(conn, user_id, next_st, _serialize_outcome(outcome, req) if next_st == "awaiting_buy_pick" else {}, now_iso)
        return [(user_id, msg)]

    summary_parts: list[str] = []
    actionable: list[tuple[MatchRequest, MatchOutcome, str]] = []
    for it in buy_items:
        req = MatchRequest(user_id, it["product"], int(it["qty"]), it["location"], it.get("max_price", max_price))
        outcome = match_request(conn, req, cfg, now=dt)
        pname = product_display(req.product, cfg)
        next_st, msg = _render_buy_outcome(outcome, req, lang, cfg)
        if next_st == "awaiting_buy_pick":
            tag = "split" if outcome.split else ("nearest" if outcome.kind == "nearest_cluster" else ("partial" if outcome.kind == "partial_cover" else "ok"))
            summary_parts.append(f"{pname} {req.qty_bags}b ({tag})")
            actionable.append((req, outcome, msg))
        else:
            summary_parts.append(f"{pname} {req.qty_bags}b (no stock)")

    header = "Order items: " + " | ".join(summary_parts)
    if not actionable:
        _clear_session(conn, user_id, now_iso)
        return [(user_id, f"{header}\n{NO_STOCK_MSGS[lang].format(cluster=cluster_display(cluster_of(buy_items[0]['location'], cfg), cfg), product=', '.join(product_display(i['product'], cfg) for i in buy_items))}")]

    queue_serialized = [_serialize_outcome(out, req) for req, out, _ in actionable]
    first_payload = dict(queue_serialized[0])
    first_payload["buy_queue"] = queue_serialized
    first_payload["queue_idx"] = 0
    _save_session(conn, user_id, "awaiting_buy_pick", first_payload, now_iso)
    first_flat = " ".join(actionable[0][2].splitlines())
    reply = "\n".join([header, f"[1/{len(actionable)}] {first_flat}"][:3])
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


def _handle_my_inventory(conn: sqlite3.Connection, user_id: str, lang: Language, cfg: AppConfig, dt: datetime) -> list[tuple[str, str]]:
    """Return a vendor's own active listings (prices, available bags, expiry) with auth enforcement."""
    auth = validate_vendor_identity(conn, user_id, action="update")
    if not auth.ok:
        return [(user_id, render("unauthorized_role", lang, cfg))]
    now_iso = utc_now_iso(dt)
    rows = conn.execute(
        """
        SELECT l.listing_id, l.product, l.price_per_bag, l.stock_bags, l.district, l.expires_at,
               COALESCE((SELECT SUM(r.bags) FROM reservations r WHERE r.listing_id = l.listing_id AND r.status = 'active' AND r.expires_at > ?), 0) AS res_bags
        FROM listings l
        WHERE l.vendor_id = ? AND l.status = 'active' AND l.expires_at > ?
        ORDER BY l.product
        """,
        (now_iso, user_id, now_iso),
    ).fetchall()
    if not rows:
        return [(user_id, NO_ACTIVE_MSGS[lang])]
    lines: list[str] = []
    for r in rows[:5]:
        prod = str(r["product"])
        pack_kg = cfg.products[prod].pack_kg
        avail = max(0, int(r["stock_bags"]) - int(r["res_bags"]))
        hrs_left = max(0, int((datetime.fromisoformat(str(r["expires_at"])) - dt).total_seconds() // 3600))
        per_kg = round(int(r["price_per_bag"]) / pack_kg, 2)
        lines.append(f"{product_display(prod, cfg)} ({pack_kg}kg): ₹{per_kg:g}/kg (₹{r['price_per_bag']}/bag), {avail} bag ({avail * pack_kg}kg), {location_display(str(r['district']), cfg)}, ~{hrs_left}h left")
    header = {"hi": "आपका सक्रिय स्टॉक:", "hinglish": "Aapka active stock:", "en": "Your active listings:"}[lang]
    return [(user_id, f"{header} " + " | ".join(lines))]


def _run_sorted_or_avail_check(
    conn: sqlite3.Connection,
    user_id: str,
    prod: str | None,
    dist: str | None,
    sort_mode: str,
    lang: Language,
    cfg: AppConfig,
    dt: datetime,
    now_iso: str,
) -> list[tuple[str, str]]:
    """Show anonymous active offers sorted by cheapest rate or nearest distance for buyer inquiries."""
    cluster = cluster_of(dist, cfg) if dist and dist in cfg.locations else None
    query = """
        SELECT product, district, cluster, price_per_bag, stock_bags,
               COALESCE((SELECT SUM(r.bags) FROM reservations r WHERE r.listing_id = listings.listing_id AND r.status = 'active' AND r.expires_at > ?), 0) AS res_bags
        FROM listings
        WHERE status = 'active' AND expires_at > ? AND vendor_id != ?
    """
    params: list[Any] = [now_iso, now_iso, user_id]
    if cluster:
        query += " AND cluster = ?"
        params.append(cluster)
    if prod:
        query += " AND product = ?"
        params.append(prod)
    rows = conn.execute(query, params).fetchall()
    if not rows:
        if prod and cluster:
            return [(user_id, NO_STOCK_MSGS[lang].format(cluster=cluster_display(cluster, cfg), product=product_display(prod, cfg)))]
        return [(user_id, NO_STOCK_MSGS[lang].format(cluster=cluster_display(cluster or "lucknow", cfg), product=product_display(prod or "dap", cfg)))]
    enriched = []
    for r in rows:
        avail = int(r["stock_bags"]) - int(r["res_bags"])
        if avail <= 0:
            continue
        p_key = str(r["product"])
        p_kg = cfg.products[p_key].pack_kg
        d_km = distance_between_districts(dist, str(r["district"]), cfg) if dist and dist in cfg.locations else 0.0
        enriched.append((int(r["price_per_bag"]), round(d_km, 1), p_key, p_kg, avail, str(r["district"])))
    if not enriched:
        return [(user_id, NO_STOCK_MSGS[lang].format(cluster=cluster_display(cluster or "lucknow", cfg), product=product_display(prod or "dap", cfg)))]
    if sort_mode == "nearest":
        enriched.sort(key=lambda x: (x[1], x[0]))
    else:
        enriched.sort(key=lambda x: (x[0], x[1]))
    parts = [f"({i+1}) {product_display(e[2], cfg)} {location_display(e[5], cfg)} (~{e[1]:g}km) ₹{round(e[0]/e[3], 2):g}/kg (₹{e[0]}/{e[3]}kg, {e[4]} bag)" for i, e in enumerate(enriched[:3])]
    ask_qty_hint = {"hi": "ऑर्डर करने के लिए बैग की संख्या लिखें (जैसे '50 bag DAP chahiye')।", "hinglish": "Book karne ke liye bags likhein (jaise '50 bag DAP chahiye').", "en": "To order, send quantity (e.g., 'Need 50 bags DAP')."}[lang]
    return [(user_id, f"{' | '.join(parts)}\n{ask_qty_hint}")]


def _guided_unknown_fallback(
    conn: sqlite3.Connection,
    user_id: str,
    parsed: ParsedMessage,
    role: str,
    lang: Language,
    cfg: AppConfig,
    now_iso: str,
) -> list[tuple[str, str]]:
    """Offer role-permitted next actions while preserving any known product/qty/location from ambiguous text."""
    it = parsed.items[0] if parsed.items else ParsedItem()
    known_prod = next((i.product for i in parsed.items if i.product is not None), None)
    if "unknown_product" in parsed.notes and known_prod is None:
        supported = ", ".join(p.display for p in cfg.products.values())
        return [(user_id, render("unknown_product", lang, cfg, supported=supported))]

    if known_prod or it.qty_bags is not None or it.location is not None:
        subj = product_display(known_prod, cfg) if known_prod else (f"{it.qty_bags} bag" if it.qty_bags else location_display(it.location or "", cfg))
        if role == "vendor":
            allowed = ["rate_check", "update", "remove"]
            opts = {"hi": "1. रेट जांच 2. लिस्टिंग अपडेट 3. लिस्टिंग हटाना", "hinglish": "1. Rate check  2. Listing update  3. Remove", "en": "1. Rate check  2. Update listing  3. Remove"}[lang]
        elif role == "both":
            allowed = ["rate_check", "buy", "update"]
            opts = {"hi": "1. रेट जांच 2. खरीदना 3. लिस्टिंग अपडेट", "hinglish": "1. Rate check  2. Purchase  3. Listing update", "en": "1. Rate check  2. Purchase  3. Listing update"}[lang]
        else:
            allowed = ["rate_check", "buy"]
            opts = {"hi": "1. रेट जांच 2. खरीदना", "hinglish": "1. Rate check  2. Purchase", "en": "1. Rate check  2. Purchase"}[lang]
        prompt = {
            "hi": f"{subj} के लिए आप क्या करना चाहते हैं?\n{opts}",
            "hinglish": f"{subj} ke liye aap kya karna chahte hain?\n{opts}",
            "en": f"What would you like to do with {subj}?\n{opts}",
        }[lang]
        _save_session(
            conn,
            user_id,
            "awaiting_intent_choice",
            {"product": known_prod, "price": it.price_per_bag, "qty": it.qty_bags, "location": it.location, "allowed_actions": allowed, "prompt_text": prompt},
            now_iso,
        )
        return [(user_id, prompt)]

    return [(user_id, _smalltalk_reply("help", role, lang))]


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
    role = str(user["role"]) if user else "buyer"
    profile_dist = str(user["district"]) if user and user["district"] else None

    if "chat_act:start_again" in parsed.notes:
        _clear_session(conn, user_id, now_iso)
        return [(user_id, START_AGAIN_MSGS[lang])]

    if "chat_act:my_inventory" in parsed.notes:
        return _handle_my_inventory(conn, user_id, lang, cfg, dt)

    if parsed.intent in ("yes", "no"):
        _ensure_buyer_profile(conn, user_id, lang, now_iso)
        return [(user_id, render("nothing_pending", lang, cfg))]

    if parsed.intent == "unknown":
        _ensure_buyer_profile(conn, user_id, lang, now_iso)
        for act in ("identity", "wellbeing", "help", "thanks", "bye", "greeting"):
            if f"chat_act:{act}" in parsed.notes:
                return [(user_id, _smalltalk_reply(act, role, lang))]
        return _guided_unknown_fallback(conn, user_id, parsed, role, lang, cfg, now_iso)

    if parsed.intent in ("remove", "update", "listing"):
        auth = validate_vendor_identity(conn, user_id, action=parsed.intent)
        if not auth.ok:
            return [(user_id, render("unauthorized_role", lang, cfg))]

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

    # Provision unknown callers strictly as buyer-only before price_check/buy flows.
    _ensure_buyer_profile(conn, user_id, lang, now_iso)

    if parsed.intent == "price_check":
        prod = parsed.items[0].product if parsed.items else None
        explicit_loc = parsed.items[0].location if parsed.items else None
        if explicit_loc is None and "unknown_location" in parsed.notes:
            return [(user_id, render("unknown_location", lang, cfg))]
        dist = explicit_loc or profile_dist
        if "chat_act:sort_cheapest" in parsed.notes or "chat_act:sort_nearest" in parsed.notes:
            mode = "nearest" if "chat_act:sort_nearest" in parsed.notes else "cheapest"
            return _run_sorted_or_avail_check(conn, user_id, prod, dist, mode, lang, cfg, dt, now_iso)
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
        if "chat_act:availability_check" in parsed.notes:
            return _run_sorted_or_avail_check(conn, user_id, prod, dist, "cheapest", lang, cfg, dt, now_iso)
        return _run_price_check(conn, user_id, prod, dist, lang, cfg, now_iso, text)

    if parsed.intent == "update":
        it = parsed.items[0] if parsed.items else ParsedItem()
        price = it.price_per_bag or _extract_outlier_note_price(parsed.notes)
        fractional_exact = next((float(n.split(":", 1)[1]) for n in parsed.notes if n.startswith("fractional_bags:")), None)
        stock_delta = "ambiguous" if "ambiguous_stock_op" in parsed.notes else next((n.split(":", 1)[1] for n in parsed.notes if n.startswith("stock_delta:")), None)
        req_field = _detect_update_field(text)
        if stock_delta == "ambiguous":
            return [(user_id, AMBIGUOUS_STOCK_MSGS[lang])]
        if it.product is None:
            if "unknown_product" in parsed.notes:
                supported = ", ".join(p.display for p in cfg.products.values())
                return [(user_id, render("unknown_product", lang, cfg, supported=supported))]
            active_rows = conn.execute(
                "SELECT DISTINCT product FROM listings WHERE vendor_id = ? AND status = 'active'",
                (user_id,),
            ).fetchall()
            if not active_rows:
                return [(user_id, NO_ACTIVE_MSGS[lang])]
            if len(active_rows) > 1:
                cands = [str(r["product"]) for r in active_rows]
                _save_session(
                    conn,
                    user_id,
                    "awaiting_which_product",
                    {"action": "update", "candidates": cands, "price": price, "qty": it.qty_bags, "location": it.location, "fractional_exact": fractional_exact, "update_field": req_field, "stock_delta": stock_delta},
                    now_iso,
                )
                return [(user_id, render("ask_which_product", lang, cfg, products=", ".join(product_display(p, cfg) for p in cands)))]
            chosen = str(active_rows[0]["product"])
            return _start_update_flow(
                conn,
                user_id,
                chosen,
                price,
                it.qty_bags,
                it.location,
                lang,
                cfg,
                dt,
                fractional_exact=fractional_exact,
                requested_field=req_field,
                proposed_single=True,
                stock_delta=stock_delta,
            )
        return _start_update_flow(
            conn,
            user_id,
            it.product,
            price,
            it.qty_bags,
            it.location,
            lang,
            cfg,
            dt,
            fractional_exact=fractional_exact,
            requested_field=req_field,
            stock_delta=stock_delta,
        )

    if parsed.intent == "listing":
        known = [it for it in parsed.items if it.product is not None]
        if not known:
            supported = ", ".join(p.display for p in cfg.products.values())
            if "pack_size_unknown" in parsed.notes:
                return [(user_id, render("unknown_pack_size", lang, cfg, supported=supported))]
            if "unknown_product" in parsed.notes:
                return [(user_id, render("unknown_product", lang, cfg, supported=supported))]
            return [(user_id, render("ask_missing_product", lang, cfg))]
        if "unknown_location" in parsed.notes and all(it.location is None for it in known):
            return [(user_id, render("unknown_location", lang, cfg))]
        fractional_exact = next((float(n.split(":", 1)[1]) for n in parsed.notes if n.startswith("fractional_bags:")), None)
        if fractional_exact is not None and len(known) == 1 and known[0].product:
            prod_k = known[0].product
            pack_kg = cfg.products[prod_k].pack_kg
            low_b = max(1, math.floor(fractional_exact))
            high_b = math.ceil(fractional_exact)
            opts_txt = f"{low_b} ({low_b * pack_kg}kg) / {high_b} ({high_b * pack_kg}kg)"
            draft_items = [{"product": prod_k, "price": known[0].price_per_bag or _extract_outlier_note_price(parsed.notes), "qty": None, "location": known[0].location or profile_dist, "is_update": False}]
            draft = {"flow": "listing", "is_update": False, "items": draft_items, "missing_target": {"idx": 0, "field": "qty", "retries": 0}}
            _save_session(conn, user_id, "awaiting_missing_field", draft, now_iso)
            return [(user_id, render("fractional_clarify", lang, cfg, product=product_display(prod_k, cfg), pack_kg=pack_kg, options=opts_txt))]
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

    # Buy intent (single or multi-product)
    raw_items = parsed.items if parsed.items else [ParsedItem()]
    known_buy = [it for it in raw_items if it.product is not None]
    if not known_buy and "unknown_product" in parsed.notes:
        supported = ", ".join(p.display for p in cfg.products.values())
        return [(user_id, render("unknown_product", lang, cfg, supported=supported))]
    max_price = next((int(n.split(":", 1)[1]) for n in parsed.notes if n.startswith("max_price:")), None)
    if "unknown_location" in parsed.notes and all(it.location is None for it in raw_items):
        return [(user_id, render("unknown_location", lang, cfg))]

    buy_items = [
        {"product": it.product, "qty": it.qty_bags, "location": (it.location or profile_dist), "max_price": max_price}
        for it in (known_buy if known_buy else raw_items)
    ]
    fractional_exact = next((float(n.split(":", 1)[1]) for n in parsed.notes if n.startswith("fractional_bags:")), None)
    if len(buy_items) == 1 and buy_items[0]["product"] and fractional_exact is not None:
        prod_b = str(buy_items[0]["product"])
        pack_kg = cfg.products[prod_b].pack_kg
        low_b = max(1, math.floor(fractional_exact))
        high_b = math.ceil(fractional_exact)
        opts_txt = f"{low_b} ({low_b * pack_kg}kg) / {high_b} ({high_b * pack_kg}kg)"
        loc_b = buy_items[0]["location"]
        draft = {"flow": "buy", "max_price": max_price, "items": [{"product": prod_b, "qty": None, "location": loc_b if loc_b in cfg.locations else None}], "missing_target": {"idx": 0, "field": "qty", "retries": 0}}
        _save_session(conn, user_id, "awaiting_missing_field", draft, now_iso)
        return [(user_id, render("fractional_clarify", lang, cfg, product=product_display(prod_b, cfg), pack_kg=pack_kg, options=opts_txt))]

    for b_idx, bi in enumerate(buy_items):
        if bi["product"] is None or bi["qty"] is None or not bi["location"] or bi["location"] not in cfg.locations:
            fld = "product" if bi["product"] is None else ("qty" if bi["qty"] is None else "location")
            for k in buy_items:
                if k["location"] not in cfg.locations:
                    k["location"] = None
            draft = {"flow": "buy", "max_price": max_price, "items": buy_items, "missing_target": {"idx": b_idx, "field": fld, "retries": 0}}
            _save_session(conn, user_id, "awaiting_missing_field", draft, now_iso)
            prod_label = product_display(bi["product"], cfg) if bi["product"] else "Product"
            return [(user_id, render(f"ask_missing_{fld}", lang, cfg, product=prod_label))]

    return _dispatch_buy_items(conn, user_id, buy_items, max_price, lang, cfg, dt)


def _build_diagnostics(
    text: str,
    parsed: ParsedMessage,
    user_before: sqlite3.Row | None,
    state_before: str,
    state_after: str,
    pending_after: dict[str, Any],
    replies: list[tuple[str, str]],
    auth_status: str,
    elapsed_ms: float,
    cfg: AppConfig,
) -> dict[str, Any]:
    """Assemble safe, transparent developer diagnostics without fabricating scores or leaking peer vendor IDs."""
    it0 = parsed.items[0] if parsed.items else ParsedItem()
    norm_text = normalize(text).text
    user_reply = next((txt for uid, txt in replies), "")
    stock_delta = next((n.split(":", 1)[1] for n in parsed.notes if n.startswith("stock_delta:")), None)

    match_info: dict[str, Any] | None = None
    if state_after == "awaiting_buy_pick" and pending_after:
        opts = pending_after.get("options") or []
        req_d = pending_after.get("req") or {}
        if opts:
            prices = [int(o["price_per_bag"]) for o in opts]
            dists = [float(o.get("distance_km", 0.0)) for o in opts]
            min_p, max_p = min(prices), max(prices)
            max_d = max(dists) if dists else 0.0
            req_qty = max(1, int(req_d.get("qty_bags") or 1))
            match_info = {
                "kind": pending_after.get("kind"),
                "options": [
                    {
                        "option": i + 1,
                        "district": o["district"],
                        "price_per_bag": o["price_per_bag"],
                        "available_bags": o["available_bags"],
                        "distance_km": o.get("distance_km", 0.0),
                        "price_score": round(1.0 if max_p == min_p else 1.0 - (int(o["price_per_bag"]) - min_p) / (max_p - min_p), 3),
                        "distance_score": round(1.0 if max_d == 0 else 1.0 - (float(o.get("distance_km", 0.0)) / max_d), 3),
                        "stock_score": round(min(int(o["available_bags"]), req_qty) / req_qty, 3),
                        "total_score": round(float(o.get("score", 0.0)), 3),
                        "reason": o.get("reason", ""),
                    }
                    for i, o in enumerate(opts)
                ],
            }
        elif pending_after.get("legs"):
            match_info = {
                "kind": pending_after.get("kind"),
                "legs": [
                    {
                        "leg": i + 1,
                        "district": l["district"],
                        "bags": l["bags"],
                        "price_per_bag": l["price_per_bag"],
                        "distance_km": l.get("distance_km", 0.0),
                    }
                    for i, l in enumerate(pending_after["legs"])
                ],
            }

    reason = f"intent={parsed.intent}, state={state_before}->{state_after}"
    failure_reason = ""
    if parsed.intent == "unknown" and not any(n.startswith("chat_act:") for n in parsed.notes):
        if "unknown_product" in parsed.notes:
            failure_reason = "Rule triggered: unknown_product (non-catalog noun)."
        elif "ambiguous_intent" in parsed.notes:
            failure_reason = "Rule triggered: ambiguous_intent (conflicting sell + buy cues)."
        elif "ambiguous_stock_op" in parsed.notes:
            failure_reason = "Rule triggered: ambiguous_stock_op (missing or conflicting add/sub direction)."
        else:
            failure_reason = "No unambiguous trade keyword matched; routed to context-aware fallback."
    elif parsed.missing:
        failure_reason = f"Missing required field(s): {', '.join(parsed.missing)}."
    elif "unauthorized" in auth_status or "not authorized" in user_reply.lower() or "buyer role" in user_reply.lower():
        failure_reason = "Authorization guard: action restricted to registered vendor/both role."

    return {
        "original_message": text,
        "normalized_text": norm_text,
        "detected_language": parsed.language,
        "detected_intent": parsed.intent,
        "extracted_product": it0.product,
        "extracted_price": it0.price_per_bag or _extract_outlier_note_price(parsed.notes),
        "extracted_qty": it0.qty_bags,
        "extracted_location": it0.location,
        "stock_delta": stock_delta,
        "vendor_resolution": f"Authenticated user_id ({str(user_before['role']) if user_before else 'unregistered -> buyer_on_read'})",
        "missing_or_ambiguous": {"missing": list(parsed.missing), "notes": list(parsed.notes)},
        "session_state_before": state_before,
        "session_state_after": state_after,
        "validation_result": auth_status,
        "matching_breakdown": match_info,
        "response_reason": reason,
        "failure_reason": failure_reason,
        "processing_time_ms": round(elapsed_ms, 3),
    }


def handle_message_with_trace(
    conn: sqlite3.Connection,
    user_id: str,
    text: str,
    msg_id: str,
    cfg: AppConfig,
    now: datetime | None = None,
    rate_limit: int | None = None,
) -> tuple[list[tuple[str, str]], dict[str, Any]]:
    """Process one inbound message idempotently and return (replies, safe_diagnostics)."""
    if not user_id or not str(user_id).strip():
        raise ValueError("user_id is required")
    t0 = time.perf_counter()
    dt = _resolve_now(now)
    now_iso = utc_now_iso(dt)

    if conn.execute("SELECT 1 FROM processed_messages WHERE msg_id = ?", (msg_id,)).fetchone():
        return [], {"validation_result": "duplicate_msg_id_ignored", "processing_time_ms": round((time.perf_counter() - t0) * 1000, 3)}
    conn.execute("INSERT INTO processed_messages (msg_id) VALUES (?)", (msg_id,))

    lang = _detect_reply_lang(conn, user_id, text)
    user_before = get_user(conn, user_id)

    eff_limit = rate_limit if rate_limit is not None else cfg.settings.rate_limit_per_min
    if _is_rate_limited(conn, user_id, dt, eff_limit):
        conn.commit()
        rep = [(user_id, render("rate_limited", lang, cfg))]
        p_dummy = parse_message(text, cfg)
        diag = _build_diagnostics(text, p_dummy, user_before, "idle", "idle", {}, rep, "rate_limited", (time.perf_counter() - t0) * 1000, cfg)
        return rep, diag
    log_event(conn, now_iso, user_id, "msg_received", {"msg_id": msg_id})
    conn.commit()

    state_before, pending, updated_at = _load_session(conn, user_id)
    parsed = parse_message(text, cfg)
    is_expired = False
    if state_before != "idle" and updated_at:
        elapsed = dt - datetime.fromisoformat(updated_at)
        is_expired = elapsed >= timedelta(minutes=cfg.settings.pending_ttl_minutes)

    auth_status = "ok"
    if parsed.intent in ("remove", "update", "listing"):
        auth = validate_vendor_identity(conn, user_id, action=parsed.intent)
        auth_status = auth.status

    state_cur = state_before
    if state_cur == "awaiting_buy_pick":
        replies = _handle_awaiting_buy_pick(conn, user_id, text, parsed, pending, is_expired, lang, cfg, dt, msg_id=msg_id)
    elif state_cur != "idle" and is_expired:
        _clear_session(conn, user_id, now_iso)
        if parsed.intent in ("yes", "no", "unknown"):
            replies = [(user_id, render("confirm_expired", lang, cfg))]
        else:
            replies = _route_idle(conn, user_id, text, parsed, lang, cfg, dt)
    elif state_cur != "idle":
        replies = _handle_pending_vendor_states(conn, user_id, text, parsed, state_cur, pending, lang, cfg, dt)
    else:
        replies = _route_idle(conn, user_id, text, parsed, lang, cfg, dt)

    state_after, pending_after, _ = _load_session(conn, user_id)
    diag = _build_diagnostics(text, parsed, user_before, state_before, state_after, pending_after, replies, auth_status, (time.perf_counter() - t0) * 1000, cfg)
    return replies, diag


def handle_message(
    conn: sqlite3.Connection,
    user_id: str,
    text: str,
    msg_id: str,
    cfg: AppConfig,
    now: datetime | None = None,
    rate_limit: int | None = None,
) -> list[tuple[str, str]]:
    """Process one inbound message idempotently and return [(recipient_user_id, reply_text)]."""
    replies, _ = handle_message_with_trace(conn, user_id, text, msg_id, cfg, now=now, rate_limit=rate_limit)
    return replies
