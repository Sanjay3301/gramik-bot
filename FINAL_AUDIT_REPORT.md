# Gramik Bot — Final Technical Audit Report

> **Historical Snapshot Notice:** This document preserves the initial technical audit milestone (`398` passing tests and initial baseline metrics prior to follow-up fixes). For the current **`v1.2`** test counts (`407`), updated benchmarks, and final compliance summary, see [`README.md`](README.md), [`FINAL_ASSIGNMENT_COMPLIANCE.md`](FINAL_ASSIGNMENT_COMPLIANCE.md), and [`PRESENTATION_STATS.md`](PRESENTATION_STATS.md).

**Audit Date:** 2026-12-04  
**Repository:** `gramik-bot` (Backup branch created prior to edits: `backup/pre-audit`)  
**Scope:** Full source audit across NLP (`textnorm`, `parser`, `lang`), configuration (`config/*`), persistence/transactions (`db`, `board`), matching/geo (`matcher`, `geo`), conversation flows (`chat`, `templates`, `suggest`), simulators (`app/cli.py`, `app/streamlit_app.py`), evaluation (`eval/run_eval.py`), and tests (`tests/*`).

---

## 1. Original Issues Identified & Confirmed via Source Inspection

| # | Area | Confirmed Finding in Pre-Audit Code (`ed1b848`) | Resolution Status |
| --- | --- | --- | --- |
| 1 | **Product Pack Weights (Phase 2)** | `config/products.json` set `"pack_kg": 25` uniformly for all 5 products; `gramik/templates.py` hardcoded `/ 25` & `* 25`; `app/cli.py` hardcoded `RATE_CARD_BAG_KG = 25`; `gramik/parser.py:328` invented `50` when `product is None`. | **Fixed:** Restored product-specific `pack_kg` (`DAP=50`, `Urea=45`, `MOP=50`, `SSP=50`, `NPK=50`), added `unknown_pack_size` guard without guessing `50`, and wired dynamic `pack_kg` across chat, templates, rate board, and UI. |
| 2 | **Per-Quintal Price Conversion (Phase 2)** | `gramik/parser.py` handled `/kg` prices and `quintal` quantities, but lacked `/quintal` / `per quintal` / `/qtl` price-to-bag conversion. | **Fixed:** Added `PER_QUINTAL_HINTS` in `parser.py` + tokenization in `textnorm.py` (`DAP 2700/qtl -> ₹1,350`, `Urea 600 per quintal -> ₹270`). |
| 3 | **Silent Fractional Rounding (Phase 2)** | `_convert_qty_to_bags` silently applied `math.floor` on kg/quintal/ton divisions (`420 kg DAP = 8.4 bags -> 8`) without warning; `_fill_missing_value` / `_apply_correction` ignored unit suffixes on follow-ups. | **Fixed:** Added explicit `fractional_bags:<exact>` tracking across all units + explicit whole-bag clarification prompt (`8 (400kg) / 9 (450kg)`) in `chat.py`, plus `disambiguate_numbers` on follow-up replies. |
| 4 | **Unseen NLP Generalization Check (Phase 3)** | `eval/run_eval.py` reported 100% / 97.1% only on the tuned 82 + 34 CSV datasets without an unseen holdout set or Precision/Recall/F1 metrics. | **Fixed:** Froze parser rules, authored 60 new unseen messages (`data/holdout_messages.jsonl`), added P/R/F1 + error category tables, and measured real unseen metrics (`86.7%` Intent, `87.2%` Weighted F1, `73.3%` Exact). |
| 5 | **Vendor Identity & Role Guards (Phase 4)** | Neither `board.py` nor `chat.py` blocked `role='buyer'` accounts from posting/updating/removing listings, nor checked missing/unknown `vendor_id` or `claimed_name` mismatches in `board.py`. | **Fixed:** Added `validate_vendor_identity()` + `UnauthorizedVendorError` enforcing registered `vendor`/`both` roles, unique `user_id` isolation for duplicate names, and cross-vendor listing ownership verification. |
| 6 | **Multi-Product Evaluation Cap (Phase 5)** | `parser.py` extracted 3+ products (`E022`), but `eval/run_eval.py` only scored `*_1` and `*_2` CSV columns. | **Fixed:** Added UTF-8 JSONL loader (`load_jsonl_rows`) supporting variable-length `true_items` (`2`, `3`, `4+` products) while keeping legacy CSVs intact. |
| 7 | **Hardcoded Rules & Deal Idempotency (Phases 6, 7, 8, 10)** | Expiry (`72h`), reminders (`48h`), TTLs (`10m`), outlier threshold (`0.20`), matching weights (`0.50/0.30/0.20`), and `MAX_SPLIT_VENDORS = 3` were hardcoded; `confirm_deal()` had no DB-level `idempotency_key` for direct API retries. | **Fixed:** Externalized settings into `config/settings.json` (`TradingSettings` in `config.py`), added `deals.idempotency_key` unique index + conditional stock update `WHERE stock_bags >= ?`, and added multi-threaded 100-vs-80+80 concurrency test. |
| 8 | **Cluster Neighbor & Doc Mismatches (Phase 9)** | Static `"nearest"` lists in `config/clusters.json` differed from Haversine hub sorting in `gramik/geo.py` (`lucknow`, `varanasi`, `prayagraj`, `kanpur`, `agra`, `ayodhya`, `basti`); `README.md` still contained outdated cluster/user counts and unsupported `"zero latency"` wording. | **Fixed:** Synced `config/clusters.json` `nearest` tuples to exact Haversine order, documented straight-line centroid distance limitation (`8` clusters, `25` districts, `7` seeded clusters with Agra empty), and replaced latency claims with `perf_counter()` measurements. |

---

## 2. Files Modified & Created

### Modified Files
- `config/products.json`, `config/clusters.json`, `config/lexicon.json`, `config/templates.json`
- `data/seed_users.json`, `data/test_messages.csv` (restored to canonical 50kg/45kg `8a23a8e` baseline), `data/edge_messages.csv` (restored to canonical `8a23a8e` baseline)
- `gramik/config.py`, `gramik/textnorm.py`, `gramik/parser.py`, `gramik/db.py`, `gramik/board.py`, `gramik/matcher.py`, `gramik/suggest.py`, `gramik/templates.py`, `gramik/chat.py`
- `app/cli.py`, `app/streamlit_app.py`
- `eval/run_eval.py`, `eval/results.md`
- `tests/test_config.py`, `tests/test_extractors.py`, `tests/test_parser.py`, `tests/test_chat_flows.py`, `tests/test_edge_regression.py`
- `README.md`, `docs/NOTE.md`, `docs/ASSUMPTIONS.md`, `docs/DESIGN.md`

### New Files Created
- `config/settings.json` — Configurable expiry, TTL, outlier, matching weight, split-limit, and rate-limit rules
- `data/holdout_messages.jsonl` — 60 independent unseen labeled messages across Hindi, Hinglish, and English (including 3- and 4-product examples)
- `tests/test_audit_compliance.py` — Unit, multi-threaded concurrency, authorization, settings-override, matching-formula, and cluster-consistency tests
- `scripts/benchmark.py` — Local `perf_counter()` latency benchmark script
- `NOTE.md` — Synced root copy of the one-page production design note
- `FINAL_AUDIT_REPORT.md` — This audit report
- `PRESENTATION_GUIDE.md` — Architecture walkthrough and 25 technical interview Q&As

---

## 3. Verification, Evaluation & Benchmark Results

### Automated Test Suite (`pytest`)
- **Pre-Audit Baseline (`backup/pre-audit`):** `373 passed` (using uniform `25 kg` assumption)
- **Post-Audit Final Run (`.\.venv\Scripts\pytest.exe -q`):** **`398 passed in ~13s`** (`0 failed`, `0 skipped`, isolated `:memory:` and `tmp_path` test databases; `data/gramik.db` untouched)
- **Streamlit UI Smoke (`AppTest`):** `0` exceptions; live Rate Card renders 20 listings, `₹/kg` primary rate, `Pack Size` (`50kg`/`45kg`), `Age`, and `Update Status`.

### Parser & Vendor Evaluation (`python eval/run_eval.py`)

| Dataset | Rows | Intent Acc | Product Acc | Price Acc | Qty Acc | Location Acc | Full Exact |
| --- | ---: | --- | --- | --- | --- | --- | --- |
| Original Main (`test_messages.csv`) | 82 | 100.0% (82/82) | 100.0% (63/63) | 100.0% (30/30) | 100.0% (42/42) | 100.0% (44/44) | 100.0% (82/82) |
| Original Adversarial (`edge_messages.csv`) | 34 | 100.0% (34/34) | 100.0% (29/29) | 100.0% (20/20) | 100.0% (27/27) | 100.0% (26/26) | 97.1% (33/34) |
| **Unseen Holdout (`holdout_messages.jsonl`)** | **60** | **86.7% (52/60)** | **98.1% (53/54)** | **89.7% (26/29)** | **97.6% (40/41)** | **89.1% (41/46)** | **73.3% (44/60)** |

- **Holdout Intent F1:** Macro Avg F1 = **`80.2%`**, Weighted Avg F1 = **`87.2%`** (44 exact matches, 16 failures).
- **Holdout Error Breakdown (16 total):** `intent_mismatch` (8), `location_mismatch` (4), `item_count_mismatch` (2), `price_mismatch` (1), `product_mismatch` (1).
  - *Root causes on unseen holdout:* Out-of-catalog districts (`Sultanpur`, `Bahraich`, `Etawah`, `Aligarh`, `hrd`), comma splitting between price and kg qty inside one item (`"600 per quintal, 450 kg"`), unseen phrasings (`confirm`, `रद्द कर दो`, `What does DAP cost`, `एसएसपी`), negated buy (`"chahiye nahi, sirf bhav batao"`), and `"band"` inside non-listing question (`"Mandi band hai aaj?"`). Because the parser was frozen before holdout evaluation, none of these were patched onto the holdout set.
- **Vendor Identity & Authorization (`evaluate_vendor_identity`):** **`100.0%` (`11/11`)** across valid, missing, unknown, incorrect name, duplicate name (`user_id` isolation), unauthorized buyer updates/removals, and cross-vendor stock tampering.

### Performance Benchmarks (`python scripts/benchmark.py`)
Measured locally on `Windows-11-10.0.26300-SP0`, `Python 3.12.8`, AMD64 (`15` logical cores), `:memory:` SQLite, excluding human response delays:
- **Parser (`n = 1,000`):** avg `1.660 ms`, median `1.203 ms`, P95 `3.175 ms`
- **Matcher (`n = 500`):** avg `0.062 ms`, median `0.058 ms`, P95 `0.086 ms`
- **End-to-End `handle_message` (`n = 300`):** avg `1.402 ms`, median `1.329 ms`, P95 `1.873 ms`

---

## 4. Assignment Requirement Compliance Matrix

| Phase | Requirement | Status | Evidence |
| --- | --- | --- | --- |
| 1 | Audit repo, baseline tests, Git backup branch | **Compliant** | `backup/pre-audit` branch created; baseline 373 tests & gaps recorded |
| 2 | Product-specific bag sizes (DAP 50, Urea 45), quintal/kg conversions, explicit fractions | **Compliant** | `config/products.json`, `parser.py`, `chat.py`, `templates.py`, `cli.py`, `streamlit_app.py`, `test_extractors.py` |
| 3 | Preserve original datasets; >=50 unseen holdout JSONL; freeze parser; report P/R/F1 & errors | **Compliant** | `data/test_messages.csv`, `data/edge_messages.csv`, `data/holdout_messages.jsonl` (60 rows), `eval/results.md` |
| 4 | Resolve & validate vendor identity (`user_id`), roles, ownership, duplicates | **Compliant** | `board.py:validate_vendor_identity`, `chat.py`, `eval/run_eval.py` (11/11), `test_audit_compliance.py` |
| 5 | Variable-length multi-product JSONL support (`3+` items) | **Compliant** | `eval/run_eval.py`, `test_parser.py` (3 & 4 items), `H020`–`H022` |
| 6 | Rate-board integrity, configurable expiry/reminder/stock guards | **Compliant** | `config/settings.json`, `db.py`, `board.py`, `test_board.py`, `test_audit_compliance.py` |
| 7 | Atomic SQLite transactions, rollback, concurrency race (100 vs 80+80), idempotency | **Compliant** | `board.py:confirm_deal(idempotency_key=...)`, `test_audit_compliance.py` ThreadPoolExecutor race test |
| 8 | Weighted 50/30/20 matching validation, split bounds, configurable limit, worked example | **Compliant** | `matcher.py`, `config/settings.json`, `README.md`, `test_audit_compliance.py` |
| 9 | 8 clusters / 25 districts / 7 seeded clusters consistency + Haversine centroid disclosure | **Compliant** | `config/clusters.json` synced to `geo.py`, `README.md`, `test_audit_compliance.py` |
| 10 | Configurable >20% median outlier gate, anomaly != fraud documentation, suggest check | **Compliant** | `config/settings.json`, `board.py`, `suggest.py`, `NOTE.md` |
| 11 | Multilingual chat UX, read-back, missing fields, confirmations, per-user isolation | **Compliant** | `chat.py`, `templates.json`, `test_chat_flows.py` |
| 12 | Real `perf_counter()` local benchmarks + environment disclosure | **Compliant** | `scripts/benchmark.py`, `README.md`, this report |
| 13 | Updated `README.md` and one-page `NOTE.md` (with 7 points & 3 KPIs) | **Compliant** | `README.md`, `NOTE.md`, `docs/NOTE.md` |
| 14 | Full automated test suite on isolated DBs + clean requirements check | **Compliant** | `pytest -q`, `eval/run_eval.py`, `AppTest` |
| 15 | `FINAL_AUDIT_REPORT.md` & `PRESENTATION_GUIDE.md` | **Compliant** | Both generated from verified code/outputs |

---

## 5. Remaining Limitations & Important Decisions

- **Closed-Catalog Lexicon:** Currently covers `5` products and `25` UP districts; scaling statewide requires expanding `config/locations.json` (75 UP districts) and common Hindi phonetic aliases.
- **Unresolved Holdout Gaps (Kept Frozen Intentionally):**Comma-separated price + qty within one item (`H006`) and negated buy hints (`"DAP chahiye nahi, sirf bhav batao"`, `H055`) remain open parser improvements for a future iteration followed by a fresh unseen test set.
- **Single-Node SQLite & Haversine Centroids:** Production concurrency and freight accuracy would swap SQLite for PostgreSQL (`SELECT ... FOR UPDATE`) and add road-distance / `delivery_terms` modeling.
- **Key Technical Decisions:** Kept rule-based parsing + `rapidfuzz` instead of LLMs for auditability, zero token cost, and sub-2ms compute; enforced vendor identity via authenticated `user_id` session context + DB ownership checks rather than trusting free-text vendor names.

> **Post-Audit Follow-Up Addendum:** An independent review (`84/100`, `398` tests) flagged 5 remaining issues (`chat.py` `role='both'` auto-provisioning, fractional `"2.5 bag"` update truncation, multi-product `buy` processing only `items[0]`, `nearest_cluster` single-vendor limit, and dev-set generalization gaps plus `DESIGN.md` `WAL` drift). All 5 issues plus an independent 65-message blind holdout evaluation are resolved and documented in [`FINAL_VERIFICATION_REPORT.md`](FINAL_VERIFICATION_REPORT.md).

## 6. Commands Reference

```powershell
.\.venv\Scripts\pytest.exe -q
python eval/run_eval.py
python scripts/benchmark.py
streamlit run app/streamlit_app.py
python app/cli.py
```
