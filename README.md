# Gramik Agri-Input Trading Bot

A lightweight, rule-based conversational trading prototype for Uttar Pradesh agricultural input markets (`DAP`, `Urea`, `MOP`, `SSP`, `NPK`). Vendors post, update, or remove stock/rates in Hindi (Devanagari), Hinglish, or English, and buyers receive neutral ranked matches, multi-vendor split plans, or nearest-cluster fallbacks with atomic SQLite stock reservation and settlement.

## Business Problem

In rural UP agri-input distribution, daily rates and stock move across WhatsApp chats in informal Hinglish, Hindi, and English with spelling variants, unit mixing (`bag`, `bori`, `katta`, `kg`, `quintal`, `ton`, `/kg`, `/quintal`), and regional number words (`dedh sau`, `1.2k`, `₹१३५०`). Unstructured chat causes stale quotes, manual rate aggregation overhead, vendor circumvention before commitment, and accidental double-selling of limited godown inventory.

## System Architecture

```text
Inbound Message (Streamlit / CLI / Test Harness)
  └─▶ handle_message() [gramik/chat.py]
        ├─ 1. Idempotency Guard (processed_messages.msg_id) + Rate Limit (20/min)
        ├─ 2. Session State Lookup (sessions, 10m pending TTL) + Language Detection (gramik/lang.py)
        ├─ 3. Rule-Based NLP Pipeline:
        │      textnorm.normalize() -> parser.parse_message() -> ParsedMessage
        ├─ 4. Vendor Auth & Listing Lifecycle [gramik/board.py]:
        │      validate_vendor_identity -> outlier check (>20% median) -> read-back -> active (72h TTL)
        └─ 5. Buyer Matching & Settlement [gramik/matcher.py + gramik/board.py]:
               50/30/20 Scoring -> top_matches / split_plan / partial_cover / nearest_cluster
               -> reserve() (10m hold) -> confirm_deal() (BEGIN IMMEDIATE atomic + idempotent key)
```

## Technology Stack

- **Language:** Python 3.12+ (rule-based NLP, zero runtime LLM/ML API calls)
- **Database:** SQLite (`sqlite3` with foreign keys, `busy_timeout = 5000`, `BEGIN IMMEDIATE` write transactions)
- **Fuzzy String Matching:** `rapidfuzz` (`ratio >= 80`, minimum token length `4`, stopword guarded)
- **Simulator UI:** `streamlit` (WhatsApp-style chat simulator, live auto-refreshing `₹/kg` + bag rate board, eval viewer)
- **Evaluation & QA:** `pytest`, `pandas` (confusion matrices and summary tables)

## Folder Structure

```text
gramik-bot/
  README.md
  NOTE.md                     # One-page assignment production design note
  FINAL_AUDIT_REPORT.md          # Initial technical audit baseline & findings
  FINAL_VERIFICATION_REPORT.md   # Post-audit targeted fix verification
  FINAL_ASSIGNMENT_COMPLIANCE.md # Final mandatory vs optional assignment compliance audit
  PROJECT_EXPLANATION.md         # Complete technical, 7-point feature & interview guide
  CONVERSATION_TEST_REPORT.md    # 80-scenario practical E2E conversation test results (v1.2)
  PRESENTATION_DEMO.md           # 5-minute Streamlit live demonstration script
  PRESENTATION_GUIDE.md          # Quick walkthrough & 25 technical Q&As
  PRESENTATION_STATS.md          # Single-sheet verified stats for presentation slides
  requirements.txt
  .gitignore
  pytest.ini
  config/
    products.json             # 5 products with product-specific pack_kg & price ranges
    locations.json            # 25 UP districts with aliases & centroid coordinates
    clusters.json             # 8 UP trading clusters & nearest-hub lists
    lexicon.json              # Multilingual intent keywords, units, price markers, yes/no
    templates.json            # <=3-line replies in hi / hinglish / en
    settings.json             # Configurable TTLs, expiry, outlier threshold, weights, split cap
  data/
    test_messages.csv              # 82 original labeled evaluation messages (preserved)
    edge_messages.csv              # 34 original adversarial evaluation messages (preserved)
    edge_messages_corrected.jsonl  # 34 JSONL rows correcting E022's 3-product label
    dev_generalization.jsonl       # 60 development set messages (Set 1)
    dev_fresh_tune.jsonl           # 65 development set messages (Set 2, reclassified prior holdout)
    fresh_holdout_messages.jsonl   # 60 blind-authored unseen messages (final frozen holdout)
    seed_users.json                # 15 vendors, 3 buyers, 20 listings across 7 seeded clusters (Agra empty)
  gramik/
    config.py db.py models.py lang.py textnorm.py parser.py geo.py
    board.py matcher.py suggest.py templates.py chat.py
  app/
    streamlit_app.py  cli.py
  eval/
    run_eval.py  results.md
  scripts/
    seed_demo.py  benchmark.py
  tests/
    test_config.py test_db.py test_textnorm.py test_extractors.py test_parser.py
    test_board.py test_matcher.py test_chat_flows.py test_edge_regression.py
    test_audit_compliance.py test_conversation_matrix.py
```

## Installation & Execution Commands

### Windows (PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python scripts/seed_demo.py
pytest -q
python eval/run_eval.py
python scripts/benchmark.py
streamlit run app/streamlit_app.py
```

### Linux / macOS

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python3 scripts/seed_demo.py
pytest -q
python3 eval/run_eval.py
python3 scripts/benchmark.py
streamlit run app/streamlit_app.py
```

### Terminal CLI Simulator

```bash
python app/cli.py
# Commands: /as <user_id>, /users, /board [cluster], /time +24h, /reset, /quit
```

## Product-Specific Package Sizes & Conversions

Configured in [products.json](config/products.json) (no universal bag weight fallback):

| Product | Display | Package Size (`pack_kg`) | Plausible Bag Price Range | Example Conversions |
| --- | --- | ---: | --- | --- |
| `dap` | DAP | `50 kg` | `₹900 – ₹2,000` | `₹27/kg` or `₹2,700/qtl` -> `₹1,350/bag`; `400 kg` -> `8 bags` |
| `urea` | Urea | `45 kg` | `₹200 – ₹600` | `₹6/kg` or `₹600/qtl` -> `₹270/bag`; `450 kg` -> `10 bags` |
| `mop` | MOP | `50 kg` | `₹800 – ₹2,000` | `₹24/kg` -> `₹1,200/bag`; `1 quintal` -> `2 bags` |
| `ssp` | SSP | `50 kg` | `₹300 – ₹900` | `₹8.8/kg` -> `₹440/bag`; `2 ton` -> `40 bags` |
| `npk` | NPK | `50 kg` | `₹900 – ₹2,000` | `₹28.4/kg` -> `₹1,420/bag`; `5 quintal` -> `10 bags` |

- **Unknown Package Size:** When product/package weight is unspecified during kg/quintal/ton conversion, the parser sets `pack_size_unknown` instead of guessing `50 kg`.
- **Fractional Bags:** Fractional quantities (`420 kg DAP = 8.4 bags` or `2.5 bag`) record `fractional_bags:<exact>` and prompt the user in chat for whole bags (`8` or `9`) rather than silently rounding.

## Matching Algorithm & Formulas

Implemented neutrally in [matcher.py](gramik/matcher.py) with configurable weights in [settings.json](config/settings.json):

$$\text{score} = w_p \cdot S_{\text{price}} + w_d \cdot S_{\text{dist}} + w_s \cdot S_{\text{stock}}, \quad (w_p=0.50,\; w_d=0.30,\; w_s=0.20)$$

- $S_{\text{price}} = 1.0$ if $p_{\max} = p_{\min}$, else $1 - \frac{p - p_{\min}}{p_{\max} - p_{\min}}$
- $S_{\text{dist}} = 1.0$ if $d_{\max} = 0$, else $1 - \frac{d}{d_{\max}}$
- $S_{\text{stock}} = \frac{\min(\text{available\_bags}, \text{requested\_qty})}{\text{requested\_qty}}$
- **Tie-Break:** `(-score, created_at, listing_id)`.
- **Cascade:** `top_matches` (up to 3 full single-vendor matches) -> `split_plan` (cheapest combination up to `max_split_vendors = 3` vendors) -> `partial_cover` -> `nearest_cluster` (tries full single-vendor cover, then within-cluster multi-vendor split, then partial offer; shows approximate centroid `~km` and waits for buyer confirmation) -> `no_stock`.
- **Multi-Product Buy Orders:** Multi-product `buy` requests (`2`, `3`, `4` products) evaluate each item independently and step buyers through sequential per-product confirmation with atomic stock deduction.

**Worked Numerical Example** (Buyer in Lucknow asks for `50 bags DAP`):
- Candidate A (`Barabanki`, `d = 25.43 km`, `₹1,300`, `100 bags`): $S_p = 1.0$, $S_d = 1 - 25.43/25.43 = 0.0$, $S_s = 1.0$ $\implies 0.50(1.0) + 0.30(0.0) + 0.20(1.0) = \mathbf{0.70}$
- Candidate B (`Lucknow`, `d = 0.0 km`, `₹1,400`, `100 bags`): $S_p = 0.0$, $S_d = 1.0$, $S_s = 1.0$ $\implies 0.50(0.0) + 0.30(1.0) + 0.20(1.0) = \mathbf{0.50}$
- Candidate A ranks `#1` because the 50% price weight outweighs the 30% distance savings here.

## Cluster Configuration & Geographic Model

- **8 UP Trading Clusters across 25 Districts** ([clusters.json](config/clusters.json), [locations.json](config/locations.json)): `lucknow`, `kanpur`, `varanasi`, `agra`, `gorakhpur`, `prayagraj`, `ayodhya`, `basti`.
- **Seed Coverage:** [seed_users.json](data/seed_users.json) seeds `15` vendors, `3` buyers, and `20` active listings across `7` clusters, leaving `agra` empty to demonstrate nearest-cluster fallback (`kanpur` -> `lucknow` -> `ayodhya`).
- **Distance Calculation:** Computed using Haversine great-circle distance (`EARTH_RADIUS_KM = 6371.0`) between district centroid coordinates in [geo.py](gramik/geo.py). **These are straight-line centroid distances, not actual road travel distances.**

## Expiry, Holds & Price Anomaly Policy

All rules are configurable in [settings.json](config/settings.json):
- **Active Listing Expiry:** `72 hours` (`48 hours` reminder threshold); expired listings are excluded from rate board & matching.
- **Pending & Reservation Holds:** `10 minutes` inclusive TTL; atomic `confirm_deal` re-validates unreserved stock inside `BEGIN IMMEDIATE` and enforces `idempotency_key` deduplication.
- **Outlier Anomaly Gate:** Deviation `> 20%` (`outlier_threshold = 0.20`) from median of `>= 3` active peers in the cluster (or nearest cluster fallback) triggers vendor confirmation and marks `flagged = 1` (`⚠️ OUTLIER`). Flagging indicates an unusual quote for review and **is not proof of fraud**.

## Actual Evaluation & Benchmark Results

All metrics below preserve both **`v1.0` (original frozen parser prior to blind holdout evaluation)** and **`v1.2` (conversational intelligence, relative stock, buyer board anonymity, explainability & UI upgrade — `407` passing tests + `80/80` practical conversation scenarios)** run via [run_eval.py](eval/run_eval.py) and [benchmark.py](scripts/benchmark.py) on `2026-12-04`.

### NLP Datasets (Summary)

| Dataset | Ver. | Rows | Intent Acc | Product Acc | Price Acc | Qty Acc | Location Acc | Full Exact |
| --- | --- | ---: | --- | --- | --- | --- | --- | --- |
| Original Main (`test_messages.csv`) | v1.0 / v1.2 | 82 | 100.0% (82/82) | 100.0% (63/63) | 100.0% (30/30) | 100.0% (42/42) | 100.0% (44/44) | 100.0% (82/82) |
| Original Adversarial (`edge_messages.csv`) | v1.0 / v1.2 | 34 | 100.0% (34/34) | 100.0% (29/29) | 100.0% (20/20) | 100.0% (27/27) | 100.0% (26/26) | 97.1% (33/34)* |
| Corrected Adversarial (`edge_messages_corrected.jsonl`) | v1.0 / v1.2 | 34 | 100.0% (34/34) | 100.0% (30/30) | 100.0% (21/21) | 100.0% (28/28) | 100.0% (27/27) | 100.0% (34/34) |
| Dev Set 1 (`dev_generalization.jsonl`) | v1.0 / v1.2 | 60 | 100.0% (60/60) | 100.0% (54/54) | 96.6% (28/29) | 100.0% (41/41) | 89.1% (41/46) | 90.0% (54/60) |
| Dev Set 2 (`dev_fresh_tune.jsonl`) | v1.0 / v1.2 | 65 | 98.5% (64/65) | 100.0% (67/67) | 64.4% (29/45)* | 100.0% (47/47) | 100.0% (56/56) | 84.6% (55/65)* |
| **Blind Holdout (`fresh_holdout_messages.jsonl`)** | **v1.0 Frozen** | **60** | **66.7% (40/60)** | **94.7% (54/57)** | **92.0% (23/25)** | **89.1% (41/46)** | **98.1% (51/52)** | **60.0% (36/60)** |
| Blind Holdout (`fresh_holdout_messages.jsonl`) | v1.2 Re-run | 60 | 68.3% (41/60) | 100.0% (57/57) | 96.0% (24/25) | 95.7% (44/46) | 100.0% (52/52) | 63.3% (38/60) |

*\* `E022` legacy CSV encodes max 2 items (`edge_messages_corrected.jsonl` scores `34/34` exact); in `dev_fresh_tune.jsonl`, the 9 price diffs reflect optional buyer budget ceilings stored in `notes: ["max_price:..."]` per `E018`/`E019`.*
- **Final Holdout Independence Check:** `0` exact duplicates, `59/60` messages `< 75%` `rapidfuzz.fuzz.ratio` similarity against all `241` prior messages (mean `52.1%`, max `75.7%`).
- **Blind Holdout Intent F1:** `v1.0 Frozen` Macro F1 = **`71.2%`** (Weighted `67.7%`); `v1.2 Re-run` Macro F1 = **`72.6%`** (Weighted `69.5%`, `100.0%` Product & Location).
- **Practical E2E Conversation Suite ([CONVERSATION_TEST_REPORT.md](CONVERSATION_TEST_REPORT.md)):** **`80 / 80` PASS (`100.0%`)** across greetings/help, Hinglish updates, relative stock +/-, buyer availability/sorting, controls, and role-gated fallbacks.
- **Vendor Identity Resolution & Authorization:** **`100.0%` (`11/11`)** plus end-to-end `handle_message()` tests blocking unregistered/buyer-role callers, keeping unknown callers as `role='buyer'` only, re-validating ownership at confirmation, and isolating duplicate display names.
- See [results.md](eval/results.md) and [FINAL_VERIFICATION_REPORT.md](FINAL_VERIFICATION_REPORT.md) for full Precision/Recall/F1, confusion matrices, and failure analysis.

### Local Micro-Benchmarks (`scripts/benchmark.py`)

Measured locally on `Windows-11-10.0.26300-SP0`, `Python 3.12.8`, AMD64 (15 logical cores), `:memory:` SQLite, excluding human confirmation latency:
- **Parser (`n=1,000`):** avg `2.762 ms`, median `2.224 ms`, P95 `4.616 ms`
- **Matcher (`n=500`):** avg `0.066 ms`, median `0.061 ms`, P95 `0.093 ms`
- **End-to-End `handle_message` (`n=300`):** avg `2.403 ms`, median `2.299 ms`, P95 `3.041 ms`

*Note: Local `:memory:` benchmarks reflect rule/SQLite compute speed only and do not include WhatsApp Cloud API network roundtrips, webhook queuing, or multi-host database locking latency.*

## Assumptions, Limitations & Future Improvements

- See [ASSUMPTIONS.md](docs/ASSUMPTIONS.md), [PROJECT_EXPLANATION.md](PROJECT_EXPLANATION.md), and [FINAL_ASSIGNMENT_COMPLIANCE.md](FINAL_ASSIGNMENT_COMPLIANCE.md) for all core assumptions, audit fixes, and remaining gaps.
- **Key Limitations:**
  - Closed `25`-district / `5`-product catalog (unsupported UP cities ask for clarification rather than silently matching `profile_dist`).
  - Unseen phrasing idioms on the frozen blind holdout dropped Intent Accuracy (`66.7%`) and Exact Match (`60.0%`) even while entity extraction stayed strong (`94.7%` Product, `92.0%` Price, `89.1%` Qty, `98.1%` Location).
  - Single-node SQLite rather than PostgreSQL, Haversine straight-line distance instead of road distance, `max_split_vendors = 3` cap, and no freight/credit terms.
- **Future Work:** Expand UP district catalog (`75` districts), add `delivery_terms` & freight scoring, integrate WhatsApp Cloud API webhooks with PostgreSQL `SELECT ... FOR UPDATE`, and add voice-note/image OCR ingestion ahead of the rule parser.

## AI Tools Disclosure

An AI coding assistant (Antigravity / Gemini) was used to scaffold modules, author synthetic multilingual fixtures, conduct source-code auditing, and build unit/concurrency tests. All rule logic, evaluation runs (including frozen holdout scoring), and latency measurements were executed directly against the repository codebase via `pytest`, `eval/run_eval.py`, and `scripts/benchmark.py`.
