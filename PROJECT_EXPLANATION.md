# Gramik Bot — Complete Project Explanation Guide

A clear, beginner-friendly yet code-accurate walkthrough of every component in **Gramik Bot**, written so you can easily understand, demonstrate, and defend the entire system in a technical interview.

---

## 1. Problem Statement & Business Objective

### The Real-World Problem
In rural and semi-urban Uttar Pradesh agri-input markets, fertilizer dealers, distributors, and village retailers coordinate daily trades of bulk inputs (`DAP`, `Urea`, `MOP`, `SSP`, `NPK`) over unstructured WhatsApp chats. Messages mix **Hindi (Devanagari)**, **Hinglish**, and **English**, contain spelling variations (`deap`, `yuria`, `potaash`, `lucknw`), mix measurement units (`bag`, `bori`, `katta`, `kg`, `quintal`, `ton`, `/kg`, `/quintal`), and use regional numbers (`dedh sau = 150`, `1.4k = 1400`, `₹१३५० = 1350`).

Unstructured group chats create four business problems:
1. **Stale prices & ghost stock:** Yesterday's price stays unremoved even after godown stock runs out.
2. **Overselling / double-booking:** Two buyers confirm the same remaining 80 bags concurrently.
3. **Price opacity & circumvention:** Buyers call vendors directly after seeing offers upfront, bypassing platform mediation.
4. **Slow multi-vendor aggregation:** Fulfilling a large order across nearby districts requires manual phone calls.

### Business Objective
Build a fast, zero-API-cost conversational trading middleware that:
- Parses noisy multilingual messages deterministically into structured intents and bag-normalized quantities/prices.
- Maintains a fresh, anomaly-checked live cluster rate board (`72h` expiry, `48h` vendor reminders).
- Matches buyers neutrally using a transparent `50% price / 30% distance / 20% stock` score (with multi-vendor split and nearest-cluster fallback).
- Reveals vendor identity **only** upon atomic confirmation inside SQLite (`BEGIN IMMEDIATE`), guaranteeing no double-selling.

---

## 2. Complete End-to-End Workflow & Architecture Diagram

```text
  Inbound Chat Message (Streamlit UI / Terminal CLI / Test Suite)
        │
        ▼
  gramik/chat.py :: handle_message(conn, user_id, text, msg_id, cfg)
        ├── 1. Security & Deduplication:
        │       ├─ Reject empty user_id; check processed_messages(msg_id)
        │       └─ Enforce 20 msgs/min sliding rate limit (events table)
        │
        ├── 2. Language & Session State:
        │       ├─ gramik/lang.py (Devanagari -> 'hi', Hindi cues -> 'hinglish', else 'en')
        │       └─ Load sessions row (10-minute pending TTL check)
        │
        ├── 3. Rule-Based NLP Pipeline ($0 cost, < 2 ms):
        │       ├─ gramik/textnorm.py :: normalize() -> clean NFKC, ₹१३५०->1350, ranges, units
        │       └─ gramik/parser.py :: parse_message() -> intent + [ParsedItem...] + notes
        │
        ├── 4A. Vendor Path (listing / update / remove):
        │       ├─ gramik/board.py :: validate_vendor_identity() -> must be registered 'vendor'/'both'
        │       ├─ Unknown/Buyer caller -> BLOCKED (unknown only auto-created as 'buyer' on buy/price_check)
        │       ├─ Clarification checks -> missing fields, fractional_bags, unknown_pack_size
        │       ├─ Outlier Gate (>20% peer median) -> ⚠️ warning confirmation
        │       └─ Read-back -> "Haan" -> Re-check auth -> Live on Rate Board (72h expiry)
        │
        └── 4B. Buyer Path (buy / price_check):
                ├─ Unsupported district guard -> asks district instead of profile fallback
                ├─ Handles 1, 2, 3, or 4 products cleanly via sequential buy_queue
                ├─ gramik/matcher.py :: match_request() -> top_matches -> split_plan -> partial -> nearest_cluster
                ├─ Option pick -> board.reserve() (10m hold) -> board.confirm_deal() (BEGIN IMMEDIATE)
                └─ Atomic stock decrement + deal_confirmed_buyer (reveals vendor) + deal_notice_vendor
```

---

## 3. Folder Structure & Key Files

```text
gramik-bot/
├── config/
│   ├── products.json      # 5 products with product-specific pack_kg & bag price bounds
│   ├── locations.json     # 25 UP districts, aliases, lat/lon centroids, cluster keys
│   ├── clusters.json      # 8 regional hubs & Haversine nearest-cluster fallback order
│   ├── lexicon.json       # Intent keywords, number words, units, price markers, yes/no
│   ├── templates.json     # <=3-line multilingual response templates (hi/hinglish/en)
│   └── settings.json      # Configurable TTLs, expiry, outlier %, weights, split limit
├── gramik/
│   ├── config.py          # Loads & strictly validates JSON configs at startup
│   ├── db.py              # SQLite schema, foreign keys, busy_timeout=5000, events log
│   ├── models.py          # ParsedMessage & ParsedItem dataclasses
│   ├── textnorm.py        # Text cleaning, Devanagari digits, multipliers, unit pairing
│   ├── lang.py            # Majority-rule reply language detector (hi / hinglish / en)
│   ├── parser.py          # Extractors, RapidFuzz matching, unit conversion, intent scoring
│   ├── geo.py             # Haversine great-circle distance & nearest cluster lookup
│   ├── board.py           # Vendor auth, expiry, outlier check, reservations, atomic deals
│   ├── matcher.py         # 50/30/20 ranking, split subset solver, partial & cluster fallback
│   ├── suggest.py         # Anonymous cluster median pricing hint (5%–20% range)
│   ├── templates.py       # Dynamic ₹/kg + per-bag formatter & anonymous option builder
│   └── chat.py            # Conversational state machine & multi-product checkout orchestrator
├── app/
│   ├── cli.py             # Terminal chat simulator & board formatter (/as, /board, /time)
│   └── streamlit_app.py   # Web simulator UI with live ₹/kg rate card & age tracking
├── eval/
│   ├── run_eval.py        # Evaluates CSV/JSONL sets, similarity leak checks, P/R/F1, vendor auth
│   └── results.md         # Generated full evaluation metrics & confusion matrices
├── data/
│   ├── test_messages.csv              # 82 original regression messages
│   ├── edge_messages.csv              # 34 original adversarial messages (legacy 2-item CSV)
│   ├── edge_messages_corrected.jsonl  # 34 JSONL correcting E022's 3-product label
│   ├── dev_generalization.jsonl       # 60 development generalization messages
│   ├── dev_fresh_tune.jsonl           # 65 development messages reclassified after audit
│   ├── fresh_holdout_messages.jsonl   # 60 blind-authored unseen evaluation messages
│   └── seed_users.json                # 15 vendors, 3 buyers, 20 initial active listings
├── scripts/
│   ├── seed_demo.py       # Seeds SQLite database deterministically
│   └── benchmark.py       # Local perf_counter() micro-benchmarks
└── tests/                 # 407 automated unit, concurrency, auth, privacy, eval & UI tests
```

---

## 4. Technology Selection & Justification

| Technology | Why Chosen Here | Why NOT Alternatives (for v1) |
| --- | --- | --- |
| **Python 3.12 + Regex + Lexicon** | Deterministic, inspectable rules (`< 2 ms` per turn), `$0` API cost, offline execution, zero hallucinated bag prices/stocks. | LLMs / Embeddings / RAG add API fees, latency (`500–2000 ms`), internet dependency, and stochastic number errors. |
| **RapidFuzz (`fuzz.ratio`)** | C++-accelerated Levenshtein similarity in pure local RAM (`ratio >= 80`) handles real rural typing errors (`lucknw`, `yuria`, `potaash`). | Embedding models require heavyweight ML runtimes (`torch`, GPUs) for 5 products and 25 districts. |
| **SQLite (`sqlite3`)** | Single-file zero-ops relational ACID database supporting `FOREIGN KEY`s, partial unique indexes, and `BEGIN IMMEDIATE` write locks. | Cloud PostgreSQL / Redis adds deployment setup unnecessary for an interview prototype (cleanly swappable later). |
| **Streamlit** | Rapidly renders a dual-pane WhatsApp chat simulator + live auto-refreshing `₹/kg` rate board in pure Python. | React + FastAPI requires two toolchains and build pipelines unrelated to core NLP/trading logic. |

---

## 5. NLP Pipeline Deep Dive (`textnorm.py` & `parser.py`)

### Step A: Normalization (`gramik/textnorm.py`)
1. **Unicode & Script Cleanup (`_clean_surface`):** Applies `NFKC`, translates Devanagari numerals `०१२३४५६७८९` to ASCII `0123456789`, collapses Indian thousand commas (`1,350` -> `1350`), strips `/-` suffixes (`1350/-` -> `1350`), separates colliding Latin/Devanagari/digits, collapses triple letters (`daaaap` -> `dap` while keeping `ssp`/`haan`), and isolates punctuation (`₹`, `,`, `;`, `?`).
2. **Range & Approximate Handling (`_normalize_ranges_and_approx`):** Turns ranges like `200-250` or `1350 ya 1400` into the conservative lower bound (`200`, `1350`) while appending `"approximate"` to `notes`. Strips words like `lagbhag`, `approx`, `करीब`.
3. **Number Words & Verb Guard (`_normalize_multipliers_and_words`):**
   - Converts `1.2k` -> `1200`, `13.5 sau` -> `1350`, `dedh sau` -> `150`, `dhai sau` -> `250`, `sawa sau` -> `125`.
   - Protects Hindi `"do"` (`give/do` verb in `"hata do"`, `"kar do"`, `"bhejwa do"` via `DO_VERB_PREFIXES`) so it does **not** become the integer `2`.
4. **Unit Pairing (`tokenize_with_units`):** Keeps numbers fused with their unit tokens (`"400 kg"`, `"27 /kg"`, `"600 per quintal"`).

### Step B: Regex & RapidFuzz Entity Extraction (`gramik/parser.py`)
- **Regex Token Boundaries:** Uses `_WB_L = r"(?<![a-z0-9\u0900-\u097f])"` and `_WB_R = r"(?![a-z0-9\u0900-\u097f])"` because Python's standard `\b` fails cleanly around Hindi Devanagari vowel matras (`ा`, `ि`, `ो`, `े`).
- **Two-Stage Matching + Safe RapidFuzz Example:**
  1. Exact multi-word alias lookup (size `3`, then `2`, e.g. `"kanpur dehat"`).
  2. Exact single-word alias lookup (e.g. `"lko"` -> `"lucknow"`).
  3. **Fuzzy fallback ONLY if** `len(word) >= MIN_FUZZY_LEN (4)`, the word is **not** in `_non_entity_vocab` (`mai`, `hai`, `mein`, `stock`, etc.), and `fuzz.ratio(word, alias) >= 80` (with alias length `>= 4`):
     - `"yuria"` vs `"uriya"` -> `fuzz.ratio = 80.0 >= 80` -> matches **`urea`**!
     - `"lucknw"` vs `"lucknow"` -> `fuzz.ratio = 92.3 >= 80` -> matches **`lucknow`**!
     - `"hai"` (`len 3`) or `"mein"` (in stopword/non-entity set) -> skipped immediately -> **zero false fuzzy matches**!
     - Note honest boundary: `"deap"` vs `"dap"` skips fuzzy matching because canonical `"dap"` has length `3 < MIN_FUZZY_LEN (4)`.

### Step C: Product-Specific Unit Conversion
Pack weights come strictly from `config/products.json` (`dap: 50`, `urea: 45`, `mop: 50`, `ssp: 50`, `npk: 50`):
- **Price Conversion:**
  - `₹27/kg` DAP (`50kg`) -> `27 × 50 = ₹1,350 / bag`.
  - `₹6/kg` Urea (`45kg`) -> `6 × 45 = ₹270 / bag`.
  - `₹2,720/quintal` DAP (`50kg / 100kg`) -> `2720 × (50 / 100) = ₹1,360 / bag`.
  - `₹600/quintal` Urea (`45kg / 100kg`) -> `600 × (45 / 100) = ₹270 / bag`.
- **Quantity Conversion (`_convert_qty_to_bags`):**
  - `bags = raw_kg / pack_kg` (with `quintal = × 100 kg`, `ton = × 1000 kg`).
  - `400 kg` DAP -> `400 / 50 = 8 bags`.
  - `450 kg` Urea -> `450 / 45 = 10 bags`.
  - **Unknown Pack Size:** If `pack_kg is None` (product unknown during `kg`/`qtl`/`ton` parse), sets `unknown_pack_size` and asks for product instead of guessing `50 kg`.
  - **Fractional Bags:** If `abs(bags - round(bags)) > 1e-6` (e.g., `420 kg DAP = 8.4 bags` or `2.5 bag`), records `fractional_bags:8.4` in `notes` and returns floor integer only as diagnostic metadata while **`chat.py` intercepts ALL fractional listings, buys, AND updates to ask `"8 (400kg) / 9 (450kg)"` without altering DB stock!**

### Step D: Intent Detection (`_score_intent`)
Eight intents: `listing`, `buy`, `update`, `remove`, `price_check`, `yes`, `no`, `unknown`.
Intent priority & contextual safeguards in `_score_intent`:
1. Mask negated/composite phrases (`"lena hai"`, `"chahiye nahi"`, `"nahi chahiye"`, `"jisko chahiye"`, `"band nahi hai"`, `"available quantity"`) so substrings like `"hai"` or `"chahiye"` don't misroute turns.
2. Check contextual `yes` / `no` when no product/price/location is present and closure isn't negated.
3. Evaluate `remove` (requiring product/stock/listing context for ambiguous `"nahi hai"`/`"band"` so `"बंद नहीं है"` never cancels a listing).
4. Evaluate `update` (`"ab"`, `"badal"`, `"naya rate"`, `"update"`, `"revised"`, `"अपडेट"`) ahead of `listing` so `"DAP stock 200 ho gaya"` updates in place instead of creating a duplicate listing.
5. Evaluate `price_check` (`"bhav"`, `"rate kya"`, `"what does ... cost"`, `"?"`).
6. Detect explicit contradictions (`"bechna hai aur chahiye bhi"`) -> `"unknown"`.
7. Route `buy` -> `listing` -> implicit product+price fallback -> `"unknown"`.
8. Move optional buyer max-price budgets (`"1350 tak"`) out of `ParsedItem.price_per_bag` into `notes: ["max_price:1350"]`.

---

## 6. Vendor Authorization, Geo Clustering & Trading Mechanics

### Vendor Authorization (`gramik/board.py` & `gramik/chat.py`)
- Identity binds strictly to authenticated channel `user_id`, never free-text display names (`validate_vendor_identity()`).
- Unknown callers trying `listing`, `update`, or `remove` are rejected (`unknown_vendor`); unknown callers are only auto-provisioned with `role='buyer'` when making buyer/price/general queries.
- Buyers (`role='buyer'`) are blocked from posting/editing/removing (`unauthorized_role`).
- Cross-vendor mutations (`listing.vendor_id != actor_id`) return `unauthorized_owner`.
- Two vendors sharing `"Ramesh Traders"` stay isolated via distinct `user_id`s (`v1` vs `v1_dup`).
- `chat.py` re-runs `validate_vendor_identity()` at confirmation stages (`"haan"`) so mid-flow role demotion cannot slip through.

### Geographic Clustering & Haversine Distance (`config/clusters.json`, `gramik/geo.py`)
- **8 UP Clusters** (`lucknow`, `kanpur`, `varanasi`, `agra`, `gorakhpur`, `prayagraj`, `ayodhya`, `basti`) covering **25 districts** (`7` seeded in `seed_users.json`, `agra` intentionally empty to showcase cross-cluster fallback).
- Straight-line distance (`EARTH_RADIUS_KM = 6371.0`):

$$d = 2 R \cdot \operatorname{atan2}\left(\sqrt{a},\; \sqrt{1 - a}\right), \quad a = \sin^2\left(\frac{\Delta\phi}{2}\right) + \cos\phi_1 \cos\phi_2 \sin^2\left(\frac{\Delta\lambda}{2}\right)$$

### Rate Board Lifecycle & Anomaly Gate (`config/settings.json`, `gramik/board.py`)
All thresholds live in `config/settings.json`:
- **Active Expiry:** `expires_at = updated_at + 72 hours` (`active_listings` checks `expires_at > now` and `available_bags > 0`).
- **Vendor Reminder:** `updated_at <= now - 48 hours` queues a refresh reminder.
- **Reservation Hold & Pending TTL:** `10 minutes` inclusive (`now >= deadline`).
- **Price Anomaly Detection (`compute_outlier`):**
  Let $M = \operatorname{median}(\text{peer\_prices})$ over `>= 3` active peer listings in the cluster (or immediate nearest cluster if peers `< 3`, excluding the vendor's own listing):
  $$\text{is\_outlier} = \left( \frac{|\text{price\_per\_bag} - M|}{M} > 0.20 \right)$$
  Outliers set `flagged = 1` (`⚠️`) and require explicit vendor confirmation (`awaiting_outlier_confirm`) rather than silently rejecting legitimate bulk discounts (anomaly $\ne$ fraud proof).
- **Pre-Deal Anonymity (`gramik/templates.py`):** Pre-confirmation quotes show district, `₹/kg`, bag rate, stock, and reason tags (`"sabse sasta"`, `"nazdeek"`, `"poora stock"`). Vendor identities reveal **only** inside `deal_confirmed_buyer`.

---

## 7. Matching Formula, Numerical Ranking & Split Example

Configured weights in `config/settings.json`: $w_p = 0.50$, $w_d = 0.30$, $w_s = 0.20$:

$$\text{score} = 0.50 \cdot S_{\text{price}} + 0.30 \cdot S_{\text{dist}} + 0.20 \cdot S_{\text{stock}}$$

where:
- $S_{\text{price}} = 1.0$ if $p_{\max} = p_{\min}$, else $1 - \frac{p - p_{\min}}{p_{\max} - p_{\min}}$
- $S_{\text{dist}} = 1.0$ if $d_{\max} = 0$, else $1 - \frac{d}{d_{\max}}$
- $S_{\text{stock}} = \frac{\min(\text{available\_bags},\; \text{requested\_qty})}{\text{requested\_qty}}$
- Deterministic tie-break: `(-score, created_at, listing_id)`.

### Worked Numerical Ranking Example (`test_audit_compliance.py`)
Buyer in `lucknow` asks for `50 bags DAP`:
- **Vendor 1 (`v1`, Barabanki):** `₹1,300/bag`, `100 bags`, `d = 25.43 km`  
  $S_p = 1.0$, $S_d = 1 - \frac{25.43}{25.43} = 0.0$, $S_s = \frac{\min(100, 50)}{50} = 1.0$  
  $\text{score}_1 = 0.50(1.0) + 0.30(0.0) + 0.20(1.0) = \mathbf{0.70}$
- **Vendor 2 (`v2`, Lucknow):** `₹1,400/bag`, `100 bags`, `d = 0.0 km`  
  $S_p = \frac{1400 - 1400}{1400 - 1300} = 0.0$, $S_d = 1.0$, $S_s = 1.0$  
  $\text{score}_2 = 0.50(0.0) + 0.30(1.0) + 0.20(1.0) = \mathbf{0.50}$
- **Result:** Vendor 1 ranks `#1` (`0.70 > 0.50`) because ₹100/bag savings outweighs local distance under 50/30/20 weighting.

### Worked Split-Order Example (`matcher.py :: _find_best_split`)
Buyer in `agra` asks for `150 bags DAP`:
1. `top_matches` checks Agra cluster (`0` listings) -> empty.
2. `split_plan` in Agra cluster -> empty.
3. `nearest_cluster` searches `agra.nearest` (`kanpur` hub first):
   - Kanpur has two vendors: `kv1` (`₹1,320/bag`, `80 bags`) and `kv2` (`₹1,350/bag`, `80 bags`).
   - Neither alone has `150` bags, so `_find_best_split` pairs `80 bags @ ₹1,320` + `70 bags @ ₹1,350`.
   - Total cost = `80 × 1320 + 70 × 1350 = ₹1,05,600 + ₹94,500 = ₹2,00,100` (blended `₹1,334.00/bag`).
   - Bot displays centroid distance (`~km`) and waits for `"split theek hai"` before committing stock atomically across both `deal_items`.

---

## 8. Database Schema, Atomic Transactions & Chat State

### SQLite Schema (`gramik/db.py`)
1. `users(user_id PK, name, role CHECK('vendor'|'buyer'|'both'), district, cluster, lang, created_at)`
2. `listings(listing_id PK, vendor_id FK, product, price_per_bag > 0, stock_bags >= 0, district, cluster, status, flagged, created_at, updated_at, expires_at)` + partial unique index `idx_listings_one_live(vendor_id, product) WHERE status IN ('active', 'pending_confirmation')`
3. `reservations(res_id PK, listing_id FK, buyer_id FK, bags > 0, expires_at, status CHECK('active'|'consumed'|'released'|'expired'))`
4. `deals(deal_id PK, buyer_id FK, product, total_bags > 0, total_amount > 0, created_at, idempotency_key UNIQUE)` + `deal_items(deal_id FK, listing_id FK, vendor_id FK, bags, price_per_bag)`
5. `sessions(user_id PK, state, pending_json, updated_at)`
6. `events(event_id PK, ts, user_id, type, details_json)` + `processed_messages(msg_id PK)`

### Atomic Transactions (`confirm_deal`)
1. Commits any prior implicit read state and issues **`BEGIN IMMEDIATE`** (acquiring SQLite's write lock upfront).
2. Checks `deals(idempotency_key)` to guarantee duplicate retry calls never create duplicate deals.
3. Verifies active listing expiry (`expires_at > now`) and unreserved availability (`stock_bags - other_active_res >= bags`).
4. Runs `UPDATE listings SET stock_bags = ?, status = ? WHERE listing_id = ? AND status = 'active' AND stock_bags >= ?` checking `rowcount == 1`.
5. Consumes buyer reservation, writes `deals` + `deal_items`, commits — or rolls back entirely if any leg fails (`test_concurrent_deal_race_and_idempotency` verifies `100 bags vs 80+80 threads` allows strictly 1 deal and leaves `20 bags`).

### Chat State Machine (`gramik/chat.py`)
Per-user isolated states stored in `sessions`: `idle`, `awaiting_listing_confirm`, `awaiting_outlier_confirm`, `awaiting_missing_field`, `awaiting_correction`, `awaiting_which_product`, `awaiting_buy_pick`. Multi-product `buy` orders evaluate all products via `_dispatch_buy_items` and step sequentially through `buy_queue` without dropping items `>= 2`.

---

## 9. Testing, Evaluation Metrics & Final Statistics

### Methodology
- **Regression & Practical Conversation Suites:** **`407` automated tests** (`pytest -q`) using isolated `:memory:` and `tmp_path` SQLite DBs (`data/gramik.db` untouched), including the **80-scenario practical E2E conversation matrix** (`CONVERSATION_TEST_REPORT.md`: `80 PASS / 0 FAIL`).
- **Precision, Recall & F1 Formulas:**
  $$\text{Precision}_c = \frac{TP_c}{TP_c + FP_c}, \quad \text{Recall}_c = \frac{TP_c}{TP_c + FN_c}, \quad F_{1,c} = \frac{2 \cdot \text{Precision}_c \cdot \text{Recall}_c}{\text{Precision}_c + \text{Recall}_c}$$
  - **Macro Avg F1** = unweighted mean across all 8 intents; **Weighted Avg F1** = support-weighted mean.
- **Anti-Leakage Separation & Versioning:** Original `test_messages.csv` (`82`) and `edge_messages.csv` (`34`) stayed preserved; corrected JSONL (`34`) fixed `E022`; prior dev sets (`60` and `65`) stayed separated. **`v1.0`** (`fresh_holdout_messages.jsonl` `60` msgs, `0` duplicates, `59/60 < 75%` RapidFuzz similarity) preserves the baseline prior to post-freeze conversational NLP upgrades (**`v1.2`**).

### Actual Verified Final Results (`2026-12-04`)

| Evaluation Set | Build | Rows | Intent Acc | Product Acc | Price Acc | Qty Acc | Location Acc | Full Exact |
| --- | --- | ---: | --- | --- | --- | --- | --- | --- |
| Original Main (`test_messages.csv`) | v1.0 / v1.2 | 82 | 100.0% (82/82) | 100.0% (63/63) | 100.0% (30/30) | 100.0% (42/42) | 100.0% (44/44) | 100.0% (82/82) |
| Original Edge CSV (`edge_messages.csv`) | v1.0 / v1.2 | 34 | 100.0% (34/34) | 100.0% (29/29) | 100.0% (20/20) | 100.0% (27/27) | 100.0% (26/26) | 97.1% (33/34) |
| Corrected Edge (`edge_messages_corrected.jsonl`) | v1.0 / v1.2 | 34 | 100.0% (34/34) | 100.0% (30/30) | 100.0% (21/21) | 100.0% (28/28) | 100.0% (27/27) | 100.0% (34/34) |
| Dev Set 1 (`dev_generalization.jsonl`) | v1.0 / v1.2 | 60 | 100.0% (60/60) | 100.0% (54/54) | 96.6% (28/29) | 100.0% (41/41) | 89.1% (41/46) | 90.0% (54/60) |
| Dev Set 2 (`dev_fresh_tune.jsonl`) | v1.0 / v1.2 | 65 | 98.5% (64/65) | 100.0% (67/67) | 64.4% (29/45)* | 100.0% (47/47) | 100.0% (56/56) | 84.6% (55/65)* |
| Blind Holdout (`fresh_holdout_messages.jsonl`) | **v1.0 Frozen** | **60** | **66.7% (40/60)** | **94.7% (54/57)** | **92.0% (23/25)** | **89.1% (41/46)** | **98.1% (51/52)** | **60.0% (36/60)** |
| Blind Holdout (`fresh_holdout_messages.jsonl`) | **v1.2 Upgraded** | **60** | **68.3% (41/60)** | **100.0% (57/57)** | **96.0% (24/25)** | **95.7% (44/46)** | **100.0% (52/52)** | **63.3% (38/60)** |

*\* In `dev_fresh_tune.jsonl`, the 9 price mismatches are optional buyer max-price budgets extracted into `notes: ["max_price:..."]` while cleared from `ParsedItem.price_per_bag` per `E018`/`E019` contract.*

- **Blind Holdout F1 (`UH001–UH060`):** `v1.0` Frozen Macro F1 = **`71.2%`** (Weighted `67.7%`); `v1.2` Upgraded Macro F1 = **`72.6%`** (Weighted `69.5%`, `100.0%` Product & Location).
- **Practical Conversation Matrix ([CONVERSATION_TEST_REPORT.md](CONVERSATION_TEST_REPORT.md)):** **`80 / 80` PASS (`100%`)** across greetings/help, multi-turn Hinglish price updates, relative vs absolute stock updates, listings/removals, buyer matching/availability, typos/Devanagari, controls (`"Sorry, 1400 nahi 1450"`, `"Rehne do"`, `"Start again"`), and ambiguity/role fallbacks.
- **Vendor Auth Eval:** **`100.0% (11/11)`** + full E2E `handle_message()` tests.
- **Automated Tests / Checks (`v1.2`):** **`407 passed` in `13.05s`**, `pip check` clean, Streamlit `AppTest` `0` exceptions (`0` leaked buyer-board vendor names).
- **Local Micro-Benchmarks (`v1.2`, `Windows-11, Python 3.12.8, 15 cores`):** Parser avg `2.762 ms` (P95 `4.616 ms`), Matcher avg `0.066 ms` (P95 `0.093 ms`), E2E `handle_message` avg `2.403 ms` (P95 `3.041 ms`).

---

## 9B. Feature-by-Feature Engineering & Recovery Matrix (7-Point Reference)

| Feature | Tech Used | How Implemented | Why Selected | Source File & Function | Known Limitations | Why It Can Fail | Recovery Behaviour |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **Multilingual Text Cleaning & Unit Pairing** | Python Regex + `unicodedata` NFKC | Maps `०-९` -> ASCII, expands `1.4k`/`dedh sau`, pairs numbers + units, protects `"do"` verbs | Fast (`<1ms`), `$0` cost, handles mixed Hindi/English mobile noise | `gramik/textnorm.py :: normalize`, `_normalize_multipliers_and_words` | Fixed Hindi number vocabulary (`dedh/dhai/sawa`) | Unfamiliar slang number words | Leaves text intact; `chat.py` asks numeric value |
| **Entity & Short Typo Extraction** | Dictionary lookup + Safe Transposition + `rapidfuzz` | Longest multi-word -> single-word -> adjacent swap (`DPA`->`dap`) -> `ratio >= 80` (`len >= 4`) | Blocks false positives on short words while catching real spelling typos | `gramik/parser.py :: find_products`, `find_location`, `_match_safe_transposition` | Closed 5-product / 25-district catalog | Out-of-catalog crop/city or 2+ edits (`len < 4`) | Distinguishes `unknown_product` / `unknown_location` from missing field and prompts cleanly |
| **Unit & Pack-Size Normalization** | Configurable JSON `pack_kg` + Exact Math | Converts `/kg`, `/qtl`, `kg`, `qtl`, `ton` using DAP=`50kg`, Urea=`45kg` | Zero floating-point currency drift; exact retail bag weights | `gramik/parser.py :: disambiguate_numbers`, `_convert_qty_to_bags` | Integer whole-bag inventory in SQLite | Fractional bags (`2.5`, `420 kg`) or omitted product | Never truncates silently; asks whole bag choice (`8 / 9`) or `unknown_pack_size` |
| **Contextual Intent & Stock Delta Engine** | Regex boundary masking + Rule Priority + Semantic `notes` | Masks negations/questions, checks `update`/`remove`/`price_check`/`buy`/`listing`, tags `stock_delta:add/sub` & `chat_act:*` | 100% deterministic, zero LLM hallucination, explainable rules | `gramik/parser.py :: _score_intent`, `_keyword_hits`, `_annotate_conversational_notes` | Bounded to authored Hindi/Hinglish/English patterns | Novel unseen idioms (`68.3%` blind holdout intent) | Role-gated entity fallback (`awaiting_intent_choice`: "what would you like to do with DAP?") |
| **Multi-Turn Conversation & Explainability** | SQLite `sessions` FSM (`10m` TTL) + `perf_counter()` trace | Tracks missing fields, `1400 nahi 1450` self-corrections, single-listing update proposal, & diagnostics trace | Retains user context across turns without database leaks or server RAM bloat | `gramik/chat.py :: handle_message_with_trace`, `_start_update_flow`, `_handle_pending_vendor_states` | Pending drafts expire after `10m` | Conflicting or stale input | Clears expired draft (`confirm_expired`), allows `"Haan"`/`"Nahi"`/`"Rehne do"`/`"Start again"` |
| **Vendor Identity & Ownership Auth** | SQLite `users` + `validate_vendor_identity()` | Verifies authenticated `user_id`, restricts `buyer` accounts, re-checks ownership at confirmation | Prevents caller spoofing & isolates duplicate names (`Ramesh Traders`) | `gramik/board.py :: validate_vendor_identity`, `gramik/chat.py :: _ensure_buyer_profile` | Trust relies on channel `user_id` binding | Buyer/guest trying vendor actions | Rejects immediately (`unauthorized_role`); unknown callers only get `buyer` on buyer turns |
| **Neutral Ranking, Split & Nearest Cluster** | Linear `50/30/20` scorer + Subset Combo + Haversine | Ranks full single options, cheapest `<=3` split combo, partial cover, & nearest cluster split | Transparent, fair ranking without external maps API fees | `gramik/matcher.py :: match_request`, `gramik/geo.py :: haversine_km` | Straight-line km; max 3 split legs default | Local cluster empty or too dear (`max_price`) | Explains shortfall/constraint and cascades cleanly to nearest UP hub |
| **Atomic Settlement & Live Board** | SQLite `BEGIN IMMEDIATE` + Idempotency Key + Streamlit | Conditional `stock_bags >= ?` check, `10m` reservations, `72h` expiry, `>20%` peer median alert, UI trace panel | Zero overselling under concurrency, `$0` hosting footprint | `gramik/board.py :: confirm_deal`, `app/streamlit_app.py` | Single-host SQLite write lock concurrency | Concurrent buyers racing last bags | Rolls back failing race thread (`DealRematchError`) and immediately rematches fresh stock |

---

## 10. Execution Cost, Business Benefits & Known Limitations

- **Execution Cost:** **`$0.00` runtime compute / API cost.** Runs completely offline on CPU/RAM with zero paid LLM keys, GPUs, or external SaaS dependencies.
- **Business Benefits:** Instant multilingual WhatsApp onboarding, accurate `₹/kg` + per-bag normalization across `45kg`/`50kg` SKUs, zero double-selling, anomaly review without blocking legitimate bulk discounts, and platform protection via pre-deal anonymity.
- **Known Limitations (Honest Disclosure):**
  1. **Unseen Phrasing Drop on Frozen Holdout (`66.7%` intent / `60.0%` exact in `v1.0`):** Pure rule/lexicon intent detection degrades when genuinely unseen traders write novel Hindi/English idioms (`"खरीदना है"`, `"उठानी है"`, `"सख्त जरूरत है"`, `"Revise"`, `"Pause"`, `"Negative, hold off"`, `"Any update on prices"`), or `<4`-char typos (`"deap"` vs `"dap"` blocked in `v1.0` before `v1.2` added explicit alias + safe adjacent transposition matching). Notably, entity extraction stayed very strong (`98.1%` location, `94.7%` product, `92.0%` price, `89.1%` qty in `v1.0`; `100.0%` product & location in `v1.2`).
  2. **Closed 25-District / 5-Product Catalog:** Out-of-catalog districts (`Azamgarh`, `Banda`, `Moradabad`, `Etah`) trigger district clarification (`location=None`) until added to `config/locations.json`.
  3. **Haversine vs Road Distance:** Measures air-line centroid km without highway topology or delivery freight terms (`delivery_terms` proposed in `NOTE.md`).
  4. **Single-Node SQLite & Sequential Multi-Product Confirm:** Production traffic across workers requires PostgreSQL row locks (`SELECT ... FOR UPDATE`), Redis sessions, and Meta WhatsApp webhook integration.

---

## 11. 30 Technical Interview Questions & Simple Answers

1. **What problem does Gramik Bot solve?** It turns messy Hindi/Hinglish/English fertilizer WhatsApp messages into a live structured rate board with atomic deal matching.
2. **Why choose rules + RapidFuzz instead of GPT/LLMs?** Zero API cost, `<2 ms` deterministic execution, offline capability, and zero hallucinated stock numbers or rupee prices.
3. **Why does DAP use `50 kg/bag` while Urea uses `45 kg/bag`?** That reflects real Indian fertilizer packaging; hardcoding one bag size corrupts `/kg` and `/quintal` conversions (`₹27/kg` vs `₹6/kg`).
4. **What happens if a user sends `400 kg` without naming a product?** `parser.py` sets `unknown_pack_size` and asks for the product instead of inventing `50 kg`.
5. **How do you handle `2.5 bag` or `420 kg DAP` (`8.4 bags`)?** Instead of truncating to `2` or `8`, `chat.py` keeps the DB untouched and asks the user to choose `8 (400kg)` or `9 (450kg)`.
6. **Why store integer `price_per_bag` instead of floats in SQLite?** Integers eliminate floating-point rounding bugs during `bags * price_per_bag` billing while `₹/kg` is computed dynamically for display.
7. **Why use custom Devanagari word boundaries `_WB_L`/`_WB_R` instead of `\b`?** Standard regex `\b` misfires on Hindi vowel signs (matras), causing partial word matches.
8. **How do you stop RapidFuzz from matching `"hai"` or `"mein"`?** Fuzzy matching only runs on tokens with length `>= 4`, excluded from stopwords/lexicon words, requiring `fuzz.ratio >= 80`.
9. **Why did `"do"` in `"bhejwa do"` once turn into `2`?** `"do"` is both Hindi for `2` and the verb `"give/do"`; `DO_VERB_PREFIXES` blocks conversion after verb stems (`kar`, `hata`, `bhejwa`).
10. **Why did `"Nahi sir ji"` collide with `"yes"` earlier?** Bare `"ji"` is polite (`"sir"`), not always `"yes"`; changing `lexicon.json` to `"ji haan"` / `"haan ji"` eliminated the collision.
11. **Why do `"DAP 1350 tak chahiye"` (`buy`) messages clear `ParsedItem.price_per_bag`?** Under Gramik's contract, `buy` items need product, qty, and location; any budget ceiling goes cleanly into `notes: ["max_price:1350"]`.
12. **Why did your frozen Task 3 holdout intent drop to `66.7%`?** We froze all rules *before* evaluating blind unseen idioms (`"खरीदना है"`, `"Revise"`, `"Pause"`, `"Negative"`) to measure real generalization honestly without overfitting.
13. **Yet why were Product (`94.7%`) and Location (`98.1%`) still so high on that holdout?** Aliases in `products.json` / `locations.json` plus length-guarded RapidFuzz generalize cleanly even when surrounding verb phrasings vary.
14. **How do you prevent an unregistered caller from posting fake listings?** `chat.py` separates language detection from registration, only auto-creating `'buyer'` accounts on non-vendor turns (`buy`/`price_check`/`unknown`).
15. **How do you handle two vendors both named `"Ramesh Traders"`?** Authentication and ownership checks use stable unique `user_id`s (`v1` vs `v1_dup`), never display names.
16. **What stops a demoted vendor from replying `"Haan"` to commit an earlier pending draft?** `chat.py` re-runs `validate_vendor_identity()` at confirmation time before writing active listings.
17. **Explain the 50/30/20 matching score.** `0.50 × price_score + 0.30 × distance_score + 0.20 × stock_score` ranks lower price highest while rewarding closer UP districts and full coverage.
18. **How do you avoid division by zero when all vendors quote the exact same price?** When `p_max == p_min`, `price_score` defaults cleanly to `1.0` (`dist_score = 1.0` when `d_max == 0`).
19. **What happens if no single vendor has enough stock?** `matcher.py` searches cheapest combinations of up to `max_split_vendors = 3` vendors, then `partial_cover`, then `nearest_cluster` (including within-cluster splits).
20. **Why cap splits at `3` vendors?** Coordinating 4+ separate trucks raises freight failure risk; it's configurable in `config/settings.json`.
21. **Why compute cluster proximity with Haversine instead of Google Maps API?** Haversine uses local lat/lon math (`< 0.1 ms`, `$0` cost), keeping the prototype offline and dependency-free.
22. **Why compare prices against peer median instead of mean for outliers?** Median ignores one extreme erroneous quote when deciding if a vendor deviates `> 20%`.
23. **Does an outlier flag mean a vendor is fraudulent?** No—anomaly is not fraud proof; bulk clearance discounts or shortages legitimately deviate, so the bot asks confirmation rather than blocking.
24. **Why hide vendor identity until `deal_confirmed_buyer`?** Showing phone numbers/names upfront causes buyers and sellers to trade off-platform after free discovery.
25. **How does `confirm_deal` guarantee no double-selling in a race condition?** It opens `BEGIN IMMEDIATE`, checks unreserved stock, executes `UPDATE listings ... WHERE stock_bags >= ?` checking `rowcount == 1`, and rolls back if any leg fails.
26. **How do duplicate webhook retries behave?** `processed_messages(msg_id)` blocks replay at chat entry, and `deals.idempotency_key` deduplicates direct `confirm_deal()` retries.
27. **How does `chat.py` handle a 4-product `buy` message like DAP + Urea + MOP + SSP?** `_dispatch_buy_items` evaluates all 4 independently, reports any out-of-stock item, and steps buyers sequentially through confirming available ones.
28. **What changes on the rate board when a deal confirms or a vendor updates rates?** `stock_bags` decreases atomically, `updated_at` resets (`Age` resets to `0s`), and `app/cli.py` displays the `Updated (-X bag)` badge.
29. **What extra database field & KPIs did `NOTE.md` recommend for production?** `delivery_terms` (`ex_godown` vs `delivered` + freight) on `listings`, tracked via Fulfilment Rate, Median Match Time, and `%` Fresh `<48h` Listings.
30. **What are the top two upgrades to scale from prototype to 100k daily UP messages?** Move persistence to PostgreSQL (`SELECT ... FOR UPDATE`) + Redis sessions, and add an optional lightweight intent classifier / Meta Quick-Reply buttons to cut unseen-idiom misses.
