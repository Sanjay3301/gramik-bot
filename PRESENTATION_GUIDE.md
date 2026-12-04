# Gramik Bot — Interview & Presentation Guide

## 1. 2-Minute Elevator Pitch

Gramik Bot is a deterministic, multilingual (Hindi, Hinglish, English) WhatsApp-style trading engine for Uttar Pradesh agri-input distributors and retailers (`DAP`, `Urea`, `MOP`, `SSP`, `NPK`). Vendors post or update stock and rates in natural chat (`"DAP 1350 me 200 bag hai Barabanki"` or `"27/kg"`), confirm a read-back, and go live on a cluster rate board. Buyers search in kg, quintals, tons, or bags, receive neutral 50/30/20 ranked options (or multi-vendor splits / nearest-cluster fallbacks), and confirm deals atomically inside SQLite without overselling or revealing vendor identity prior to deal confirmation.

---

## 2. Step-by-Step Architecture & Execution Flow

1. **Ingress & Safety (`gramik/chat.py:handle_message`):**
   - Validates non-empty `user_id`, deduplicates duplicate webhook deliveries (`processed_messages.msg_id`), enforces `20/min` rate limits (`events`), and loads the user's isolated session (`sessions` with `10-minute` TTL).
2. **Multilingual Rule-Based NLP (`gramik/lang.py`, `gramik/textnorm.py`, `gramik/parser.py`):**
   - `textnorm.normalize()`: NFKC normalization, Devanagari digit mapping (`०-९` -> `0-9`), `"1.2k"` / `"13.5 sau"` / `"dedh sau"` expansion, range lower-bounding (`200-250` -> `200`), and unit-paired tokenization (`400 kg`, `27 /kg`, `2700 /qtl`).
   - `parser.parse_message()`: Splits multi-product segments, extracts products/districts (exact multi-word -> single-word -> `rapidfuzz >= 80` on length `>= 4` outside stopwords), converts `/kg`, `/quintal`, `kg`, `quintal`, `ton` using **product-specific `pack_kg`** (`DAP/MOP/SSP/NPK = 50 kg`, `Urea = 45 kg`), detects unknown pack size or fractional bags, and resolves 8 intents (`listing`, `buy`, `update`, `remove`, `price_check`, `yes`, `no`, `unknown`).
3. **Vendor Authorization & Rate Board (`gramik/board.py`):**
   - `validate_vendor_identity()` ensures registered `vendor`/`both` roles and blocks cross-vendor edits.
   - `create_pending_listing()` checks `> 20%` deviation against active cluster median (`>= 3` peers, else nearest cluster).
   - `confirm_listing()` activates stock with `72h` expiry (`48h` refresh reminder eligibility).
4. **Matching & Settlement (`gramik/matcher.py`, `gramik/board.py`):**
   - Cascade: `top_matches` (<=3 single-vendor options) -> `split_plan` (cheapest `<= 3` vendors, configurable) -> `partial_cover` -> `nearest_cluster` -> `no_stock`.
   - Buyer pick reserves stock (`10m` hold) and executes `confirm_deal()` inside `BEGIN IMMEDIATE` with `idempotency_key` deduplication and conditional SQL `UPDATE listings SET stock_bags = ? ... WHERE stock_bags >= ?`. Multi-product `buy` orders evaluate each item independently and confirm sequentially without dropping items `>= 2`. Nearest-cluster fallback also checks within-cluster splits and displays centroid distance (`~km`) before asking confirmation.

---

## 3. Database Schema Overview (`gramik/db.py`)

- **`users`:** `user_id (PK)`, `name`, `role ('vendor'|'buyer'|'both')`, `district`, `cluster`, `lang`, `created_at`.
- **`listings`:** `listing_id (PK)`, `vendor_id (FK)`, `product`, `price_per_bag (> 0)`, `stock_bags (>= 0)`, `district`, `cluster`, `status ('pending_confirmation'|'active'|'expired'|'removed'|'sold_out')`, `flagged`, timestamps, plus partial unique index `idx_listings_one_live(vendor_id, product)` for `'active'`/`'pending_confirmation'`.
- **`reservations`:** `res_id (PK)`, `listing_id (FK)`, `buyer_id (FK)`, `bags (> 0)`, `expires_at`, `status ('active'|'consumed'|'released'|'expired')`.
- **`deals` & `deal_items`:** Deal header (`buyer_id`, `product`, `total_bags`, `total_amount`, unique `idempotency_key`) and per-vendor split allocation rows.
- **`sessions`:** Per-user conversational state machine (`idle`, `awaiting_listing_confirm`, `awaiting_outlier_confirm`, `awaiting_missing_field`, `awaiting_correction`, `awaiting_which_product`, `awaiting_buy_pick`).
- **`events` & `processed_messages`:** Append-only audit log + webhook deduplication table.

---

## 4. Matching Formula & Worked Numerical Example

$$\text{score} = 0.50 \cdot S_{\text{price}} + 0.30 \cdot S_{\text{dist}} + 0.20 \cdot S_{\text{stock}}$$

- $S_{\text{price}} = 1.0$ if $p_{\max} = p_{\min}$, else $1 - (p - p_{\min}) / (p_{\max} - p_{\min})$
- $S_{\text{dist}} = 1.0$ if $d_{\max} = 0$, else $1 - (d / d_{\max})$
- $S_{\text{stock}} = \min(\text{available\_bags}, \text{requested\_qty}) / \text{requested\_qty}$

**Worked Example:** Buyer in `lucknow` asks for `50 bags DAP`.
- **Vendor 1 (`barabanki`, `₹1,300`, `100 bags`, Haversine `25.43 km`):** $S_p = 1.0$, $S_d = 1 - 25.43/25.43 = 0.0$, $S_s = 50/50 = 1.0$ $\implies 0.50(1.0) + 0.30(0.0) + 0.20(1.0) = \mathbf{0.70}$
- **Vendor 2 (`lucknow`, `₹1,400`, `100 bags`, Haversine `0.0 km`):** $S_p = 0.0$, $S_d = 1.0$, $S_s = 1.0$ $\implies 0.50(0.0) + 0.30(1.0) + 0.20(1.0) = \mathbf{0.50}$
- Winner: Vendor 1 (`0.70 > 0.50`), because price savings outweigh local distance on a 50/30/20 weighting.

---

## 5. Verified Project Statistics (`v1.2` Build)

- **Catalog & Geography:** `5` products (`DAP 50kg`, `Urea 45kg`, `MOP 50kg`, `SSP 50kg`, `NPK 50kg`), `25` UP districts, `8` clusters (`7` seeded clusters with `agra` empty for fallback), `15` demo vendors, `3` buyers, `20` initial listings.
- **Automated Tests:** **`407` passing tests** (`0` failed, `0` skipped, `pip check` clean, Streamlit `AppTest` `0` exceptions) including the **`80/80` practical multi-turn conversation matrix** (`CONVERSATION_TEST_REPORT.md`), unit conversions, E2E vendor auth, buyer board anonymity, relative vs absolute stock updates, and concurrency races.
- **NLP Accuracy (Historical Preserved + Versioned Separation):**
  - Preserved Main Set (`82`): `100.0%` Intent / `100.0%` Exact Match.
  - Preserved Edge Set (`34`): `100.0%` Intent / `97.1%` CSV Exact / `100.0%` Corrected JSONL (`edge_messages_corrected.jsonl`).
  - Dev Sets (`60` & `65`): Dev Set 1 `100.0%` Intent (`90.0%` Exact); Dev Set 2 `98.5%` Intent (`100%` Prod/Qty/Loc).
  - **`v1.0` Original Frozen Holdout (`60`, `UH001–UH060`):** `66.7%` Intent (`40/60`), `94.7%` Product (`54/57`), `92.0%` Price (`23/25`), `89.1%` Qty (`41/46`), `98.1%` Location (`51/52`), `60.0%` Exact (`36/60`), `71.2%` Macro F1, `67.7%` Weighted F1.
  - **`v1.2` Conversational Intelligence Re-run (`60`):** `68.3%` Intent (`41/60`), `100.0%` Product (`57/57`), `96.0%` Price (`24/25`), `95.7%` Qty (`44/46`), `100.0%` Location (`52/52`), `63.3%` Exact (`38/60`), `72.6%` Macro F1, `69.5%` Weighted F1.
  - **Vendor Identity Eval (`11`):** `100.0%` (`11/11`) plus E2E `handle_message()` guards.
- **Local Micro-Benchmarks (`v1.2`, `perf_counter`, Windows 11, Python 3.12.8, `:memory:` SQLite):** Parser avg `2.762 ms` (`P95 4.616 ms`), Matcher avg `0.066 ms`, End-to-end chat avg `2.403 ms`.
- **5-Minute Live Walkthrough:** See [PRESENTATION_DEMO.md](PRESENTATION_DEMO.md).

---

## 6. Why Rule-Based NLP Over LLMs — Business Value, Limitations & Scalability

- **Why Rule-Based:** Zero runtime API keys or per-token cost, deterministic auditability (no hallucinated bag counts or prices), millisecond latency, offline execution, and easy JSON updates without retraining.
- **Business Value:** Converts unstructured Hindi/Hinglish/English WhatsApp chatter directly into structured, time-fresh market liquidity, eliminates double-selling, and protects Gramik platform mediation via pre-deal vendor anonymity.
- **Limitations & Scalability:** Bounded to configured lexicon/districts; blind unseen idioms drop frozen holdout Intent Accuracy (`66.7%`) and Exact Match (`60.0%`) even while entity extraction stays strong (`94.7%` Prod, `98.1%` Loc); Haversine approximates road distance; single-node SQLite serializes writes cleanly (`BEGIN IMMEDIATE`) while multi-node production requires PostgreSQL (`SELECT ... FOR UPDATE`), Redis sessions, and Meta Quick-Reply buttons / optional lightweight ML intent fallback.

---

## 7. 25 Technical Interview Questions & Grounded Answers

1. **Why did you standardize on product-specific `pack_kg` (`50kg` DAP vs `45kg` Urea) instead of a fixed bag weight?**  
   In Indian fertilizer retail, DAP/MOP/SSP/NPK sell in 50 kg bags while Urea sells in 45 kg bags. Fixing one universal weight corrupts per-kg rates (`₹27/kg` DAP vs `₹6/kg` Urea) and stock bag conversions (`450 kg Urea = 10 bags`). Reading `cfg.products[prod].pack_kg` keeps parser, DB, rate board, and chat consistent.
2. **What happens if a user sends kg/quintal quantities without naming a product?**  
   `disambiguate_numbers` does not guess `50 kg`; it records `pack_size_unknown` and returns `qty = None` so the state machine asks for the product first before converting weight to bags.
3. **How do you prevent silent truncation on fractional bag requests like `420 kg DAP`?**  
   `_convert_qty_to_bags` computes `420 / 50 = 8.4`, records `"fractional_bags:8.4"` in `ParsedMessage.notes`, and `chat.py` prompts the user to explicitly pick `8 (400kg)` or `9 (450kg)` instead of booking 8 bags silently.
4. **Why does the system store prices in per-bag integers instead of floats?**  
   Integer rupees per bag avoid floating-point rounding drift in transaction totals (`bags * price_per_bag`) and DB `CHECK (price_per_bag > 0)` constraints, while computing `₹/kg` dynamically for display (`price_per_bag / pack_kg`).
5. **How does `parse_message()` handle typos without false-matching common Hinglish words?**  
   `_match_aliases` runs exact multi-word -> single-word lookup first, then runs `rapidfuzz.fuzz.ratio >= 80` ONLY on tokens of length `>= 4` that are not in stopwords, intent words, units, or price markers—so `"mai"`, `"hai"`, `"mein"` never fuzzy-match districts/products.
6. **How did you solve `"lekin"` / `"lena hai"` colliding with `"hai"` in listing vs buy detection?**  
   `_keyword_hits` masks composite phrases like `"lena hai"`, `"nahi hai"`, `"kya hai"`, and `"sahi hai"` before counting `"hai"` as a `listing` cue, and checks remove/update/buy precedence in `_score_intent`.
7. **Why did your final frozen holdout intent drop from `98.5%` (Dev Set 2) to `66.7%` (`60.0%` exact) on the 60-message Task 3 set?**  
   We froze all NLP rules before creating `fresh_holdout_messages.jsonl` (`UH001–UH060`) aligned with the original assignment schema. Even while Product (`94.7%`), Price (`92.0%`), Qty (`89.1%`), and Location (`98.1%`) remained high, genuinely unseen phrasing idioms (`"खरीदना है"`, `"सख्त जरूरत है"`, `"Revise"`, `"Pause"`, `"Negative, hold off"`, `"deap"`) missed lexical intent triggers—proving honest blind testing without chasing inflated numbers via holdout overfitting.
8. **How is 3+ product parsing handled when prices and quantities sit next to each other?**  
   `split_segments` splits on delimiters (`,`, `;`, `+`, `&`, `aur`, `and`, `और`), pulls trailing location-only chunks into `shared_locs`, parses each product segment independently (so neighbor numbers do not bleed across segments), and `_finalize_items` shares the trailing location.
9. **How is vendor identity resolved—do you parse the vendor's name out of every WhatsApp message?**  
   No. In WhatsApp/chat integrations, vendor identity comes from the authenticated sender (`user_id`), verified against the `users` table via `validate_vendor_identity()`. This prevents spoofing and isolates duplicate display names (`"Ramesh Traders"` under two different `user_id`s).
10. **How do you stop a buyer-role user or rival vendor from altering someone else's stock?**  
    `create_pending_listing`, `apply_update`, and `remove_listing` call `validate_vendor_identity` (`role in ('vendor', 'both')` plus ownership check `listing.vendor_id == actor_id`), raising `UnauthorizedVendorError`. Chat routes `buyer` attempts to `unauthorized_role`.
11. **How does SQLite guarantee no two buyers oversell 100 bags when both request 80 bags concurrently?**  
    Both `reserve()` and `confirm_deal()` commit any ambient read transaction and start `BEGIN IMMEDIATE`, acquiring SQLite's write lock up front. Inside that lock, `_verify_deal_allocations()` checks unreserved stock and `UPDATE listings ... WHERE status = 'active' AND stock_bags >= ?` checks `rowcount == 1`. One thread succeeds (`20` bags left); the second raises `DealRematchError` and triggers rematching.
12. **How do you prevent duplicate deal creation if a confirmation webhook retries?**  
    Two layers: `processed_messages(msg_id)` deduplicates duplicate message deliveries at entry, and `deals.idempotency_key` (`UNIQUE` index) ensures repeated `confirm_deal(..., idempotency_key=...)` calls return the original `deal_id` cleanly without re-deducting inventory.
13. **What happens if a split deal fails on the 2nd vendor leg?**  
    All legs execute inside one `BEGIN IMMEDIATE` transaction in `confirm_deal()`; any exception triggers `conn.rollback()`, leaving the 1st vendor's inventory completely untouched.
14. **How do reservations interact with physical `stock_bags`?**  
    `listings.stock_bags` changes *only* upon `confirm_deal()`. `reserve()` writes an active row in `reservations` with a configurable `10-minute` TTL, reducing `available_bags = stock_bags - active_reserved` until consumed or expired.
15. **How does your schema prevent duplicate live listings per vendor and product?**  
    Partial unique SQLite index `idx_listings_one_live ON listings(vendor_id, product) WHERE status IN ('active', 'pending_confirmation')`, combined with `apply_update()` updating in place while preserving unchanged fields.
16. **Why preserve stock during price updates and price during stock updates?**  
    Vendors naturally text partial updates (`"DAP ab 1340 kar do"` or `"urea stock 300 bag ho gaya"`). `_start_update_flow` merges existing DB fields into the read-back draft so unchanged stock/rate isn't erased.
17. **Walk through your 50/30/20 scoring edge cases (division by zero, single candidate).**  
    When `max_p == min_p` (all candidates cost the same), `price_score` returns `1.0` instead of dividing by zero; when `max_d == 0.0` (all in buyer's district), `dist_score` returns `1.0`. Ties break deterministically by `(-score, created_at, listing_id)`.
18. **What happens when no single vendor can fill a large order?**  
    `match_request()` cascades from `top_matches` to `split_plan()`, which inspects cheapest subsets of up to `max_split_vendors` (configurable, default `3`) and selects minimum total spend (tie-breaking on fewer legs, then lower total distance). Beyond that, it returns `partial_cover` + nearest-cluster suggestion.
19. **Why cap split plans at 3 vendors by default?**  
    Coordinating 4+ separate trucks/godowns increases freight friction and failure probability. Making `max_split_vendors` configurable in `config/settings.json` documents and removes rigidity if bulk buyers want 4+ vendor splits.
20. **How accurate are your geographic distances?**  
    `gramik/geo.py` uses Haversine great-circle distance between 25 UP district centroid coordinates. It is fast and dependency-free for cluster proximity ranking, but represents straight-line air distance—not actual highway kilometers.
21. **How does fake-rate / outlier detection avoid blocking legitimate bulk discounts?**  
    `compute_outlier()` compares against the active peer median (`>= 3` peers in cluster, else nearest cluster) rather than mean (robust to single extreme values). Deviation `> 20%` does **not** hard-reject; it asks the vendor to confirm and sets `flagged = 1` (`⚠️ OUTLIER`) for review—never treating anomaly alone as fraud proof.
22. **Why hide vendor names before deal confirmation?**  
    Showing vendor contacts upfront invites off-platform bypass after free discovery. Showing anonymous district, price, stock, and reason tags keeps matching neutral; vendor identity reveals inside `deal_confirmed_buyer` once stock commits.
23. **How do offline vendor notices and 48h reminders work cleanly in a WhatsApp environment?**  
    Both deal completions and `emit_48h_reminders()` write `outbound_notice` rows to `events`. In production, out-of-window (`>24h`) notifications map to Meta pre-approved utility templates; in the simulator they render when the vendor opens their chat.
24. **How are business rules updated without code changes?**  
    Products, districts, clusters, lexicons, multilingual templates, and operational thresholds (`settings.json`: expiry hours, reminder hours, TTLs, outlier threshold, weights, rate limits, split cap) live in strictly validated JSON files loaded at startup (`load_config()`).
25. **If Gramik scaled to 100k daily messages across India, what would you upgrade first?**  
    Replace SQLite with PostgreSQL (`SELECT ... FOR UPDATE` + connection pooling), move `sessions` to Redis with native TTLs, shard UP district/crop lexicons, replace Haversine with road-matrix distance + freight `delivery_terms`, and connect an ASR/OCR pre-processor to WhatsApp Cloud API webhooks.
