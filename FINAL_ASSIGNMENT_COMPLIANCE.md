# Gramik Assignment — Final Assignment Compliance Report

**Verification Date:** 2026-12-04 (`v1.2` conversational intelligence & UI upgrade; preserves `v1.0` frozen holdout baseline)  
**Scope:** Full verification of mandatory assignment deliverables and optional enhancements against the frozen codebase (excluding the standalone **Screen Recording** submission requirement).  
**Environment Constraint Check:** Runs 100% locally (`Python 3.12.8`, SQLite, `rapidfuzz`, `streamlit`, `pandas`, `pytest`) with **$0 execution cost** — zero paid APIs, cloud infrastructure, GPUs, LLMs, embeddings, or API keys.

---

## 1. Mandatory Requirements vs. Implementation Matrix

| Mandatory Assignment Requirement | Implementation File(s) | Verification Evidence | Actual Verified Behavior | Status |
| --- | --- | --- | --- | --- |
| Multilingual buyer & vendor WhatsApp chat (`hi`, `hinglish`, `en`) | `gramik/lang.py`, `gramik/textnorm.py`, `gramik/parser.py`, `gramik/templates.py` | `tests/test_parser.py`, `eval/run_eval.py` | Devanagari (`०-९`, scripts), Hinglish, and English inputs parsed and replied in user's detected/saved language (`<=3` lines). | **PASS** |
| Product-specific bag sizes (`DAP=50kg`, `Urea=45kg`, `MOP/SSP/NPK=50kg`) | `config/products.json`, `gramik/parser.py`, `gramik/templates.py`, `app/cli.py` | `tests/test_extractors.py`, `tests/test_edge_regression.py` | `₹27/kg` DAP = `₹1,350/bag`; `₹6/kg` Urea = `₹270/bag`; `400kg` DAP = `8 bags`; `450kg` Urea = `10 bags`; per-quintal supported. | **PASS** |
| Explicit fractional & unknown package-size handling | `gramik/parser.py`, `gramik/chat.py` | `test_chat_fractional_quantity_preserved_until_clarified` | Never guesses `50 kg` when product is missing; never floors `2.5 bag` or `420 kg DAP (8.4)` silently — prompts whole bags cleanly across `listing`, `buy`, and `update`. | **PASS** |
| All 8 conversational intents (`listing`, `buy`, `update`, `remove`, `price_check`, `yes`, `no`, `unknown`) + multi-product parsing | `gramik/parser.py`, `config/lexicon.json`, `eval/run_eval.py` | `test_parser.py`, `test_conversation_matrix.py` (`80/80`), `edge_messages_corrected.jsonl` (`34/34`), `fresh_holdout_messages.jsonl` (`60`) | Handles 1–4 products per message cleanly; `100%` exact on `test_messages.csv` (`82/82`) & `edge_messages_corrected.jsonl` (`34/34`); `v1.0` blind-frozen holdout Intent `66.7%`, Prod `94.7%`, Price `92.0%`, Qty `89.1%`, Loc `98.1%`; `v1.2` re-run Intent `68.3%`, Prod `100.0%`, Price `96.0%`, Qty `95.7%`, Loc `100.0%`. | **PASS** |
| End-to-end multi-product trade execution & state machine | `gramik/chat.py` | `test_chat_flows.py`, `test_chat_multi_product_buy_two_three_four_and_mixed_no_stock` | Missing-field prompts, unsupported-district guard (no silent `profile_dist` fallback), read-back confirms, and sequential settlement for 2/3/4-product `buy` orders. | **PASS** |
| Vendor identity verification & ownership protection | `gramik/board.py`, `gramik/chat.py` | `test_chat_vendor_authorization_cannot_be_bypassed_end_to_end`, `evaluate_vendor_identity` (`11/11`) | Unknown callers never receive `vendor`/`both` privileges (auto-provisioned only as `'buyer'`); confirmation-stage role/ownership re-checks block mid-flow tampering; duplicate vendor names isolate by `user_id`. | **PASS** |
| Rate board lifecycle (`72h` expiry, `48h` reminders, `>20%` peer median outlier gate) | `config/settings.json`, `gramik/board.py` | `test_board.py`, `test_audit_compliance.py` | Expired listings hidden from board/matching; `48h` outbound reminders emitted; `>20%` deviation flags `flagged=1` and requires vendor confirm (anomaly != fraud proof). | **PASS** |
| Neutral weighted matching (`50% price / 30% dist / 20% stock`), cluster fallback & split orders | `gramik/matcher.py`, `gramik/geo.py`, `config/clusters.json` | `test_matcher.py`, `test_nearest_cluster_within_cluster_split_fallback_no_auto_confirm` | Exact linear 50/30/20 scoring, top-3 full options, cheapest `<=3`-vendor split, partial cover, and nearest-cluster single + split fallback across 8 UP clusters (`25` districts). | **PASS** |
| Pre-deal vendor anonymity & atomic inventory settlement | `gramik/db.py`, `gramik/board.py`, `gramik/templates.py` | `test_concurrent_deal_race_and_idempotency` | Vendor name hidden until `deal_confirmed_buyer`; `10m` reservation hold; SQLite `BEGIN IMMEDIATE` + `WHERE stock_bags >= ?` + `idempotency_key` blocks oversell & duplicate webhook deals. | **PASS** |
| Independent evaluation methodology (preserved CSVs, dev/holdout separation, P/R/F1, confusion matrix) | `eval/run_eval.py`, `eval/results.md`, `data/*.csv`, `data/*.jsonl` | `test_edge_regression.py` | Preserves original `82`/`34` CSVs; separates tuned dev sets (`60`/`65`) from frozen blind holdout (`60`, similarity checked, zero post-freeze tuning). | **PASS** |
| One-page production design note (`NOTE.md` / `docs/NOTE.md`) | `NOTE.md`, `docs/NOTE.md` | Verified file inspection (`52` lines) | Covers workflow, WhatsApp API vs backend split, 24h window & Meta utility templates, fake-rate prevention, pre-deal anonymity trade-off, `delivery_terms` field, and 3 KPIs cleanly in 1 page. | **PASS** |

---

## 2. Mandatory Requirements vs. Optional Enhancements

| Capability | Classification | Notes |
| --- | --- | --- |
| **Mandatory `buy` extraction (`product`, `qty`, `location`)** | **Mandatory** | Under the assignment contract (`test_messages.csv`, `edge_messages.csv` `E018`/`E019`), buyer messages require product, quantity, and location; prices on `buy` are **not** required `ParsedItem.price_per_bag` fields (`eval/results.md` shows `Price Acc = n/a` for `buy`). |
| **Buyer target/budget price filter (`max_price:<val>`)** | **Optional Enhancement** | When a buyer includes a budget (`"under Rs 1400/bag"`, `"1350 tak"`), `parser.py` extracts it into `ParsedMessage.notes` (`max_price:1400`) and clears `ParsedItem.price_per_bag` so `matcher.py` filters out costlier listings without breaking the canonical `buy` schema. |
| **Outlier peer price suggestion hint (`gramik/suggest.py`)** | **Optional Enhancement** | Gives vendors a gentle, anonymized cluster-median hint (`>5%` and `<=20%` diff with `>=3` peers) without leaking peer vendor names or prices. |
| **Streamlit interactive UI (`app/streamlit_app.py`)** | **Optional Enhancement** | Complements the required trading engine & CLI (`app/cli.py`) with a visual WhatsApp simulator, live clock controls (`+1h`/`+24h`/`+48h`/`+73h`), and live `₹/kg` + per-bag rate board. |
| **Automated latency micro-benchmark (`scripts/benchmark.py`)** | **Optional Enhancement** | Verifies empirical `perf_counter()` local compute timings rather than relying on unmeasured latency claims. |

---

## 3. Separate Deliverable Note

- **Screen Recording:** Explicitly excluded from code/test compliance evaluation and tracked as a separate manual submission deliverable outside this technical report.
