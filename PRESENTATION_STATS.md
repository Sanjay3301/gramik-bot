# Gramik Bot — Verified Presentation Stats Sheet (`v1.2`)

Single-source reference of exact verified codebase, evaluation, security, and benchmark numbers (**`v1.2` Conversational Intelligence + UI build**, `2026-12-04`; preserves `v1.0` frozen holdout baseline separately).

- **Execution Cost & Footprint:** **`$0.00` API / cloud / GPU cost** — 100% local deterministic CPU execution (`Python 3.12.8`, SQLite, `rapidfuzz`, `streamlit`).
- **Domain Coverage:** `5` inputs (`DAP 50kg`, `Urea 45kg`, `MOP 50kg`, `SSP 50kg`, `NPK 50kg`) · `25` UP districts · `8` trading clusters (`7` seeded, `agra` empty for fallback demonstration) · `15` demo vendors · `3` buyers · `20` initial listings.
- **Automated Verification (`pytest -q`, `pip check`, `AppTest`):**
  - Baseline -> Audit -> v1.0 -> v1.1 -> **v1.2 Final**: `373` -> `398` -> `404` -> `405` -> **`407` passing tests** (`0` failed, `0` skipped, isolated DBs; `data/gramik.db` untouched).
  - Practical Multi-Turn Conversation Suite ([CONVERSATION_TEST_REPORT.md](CONVERSATION_TEST_REPORT.md)): **`80 / 80` PASS (`100.0%`)** across greetings/help, Hinglish price updates, relative (+/-) & absolute stock updates, listings/removals, buyer matching/availability, typos/Devanagari, confirmation/correction/cancel controls, and role-gated fallbacks.
  - Dependency check (`pip check`): `No broken requirements found.`
  - Streamlit UI (`AppTest` + `"How Gramik Bot Understood This Message"` explainability panel): `0` exceptions.
- **Security & State Guards:**
  - Vendor identity eval: **`100.0%` (`11/11`)** + E2E `handle_message()` tests verifying unknown callers only receive `role='buyer'` on non-vendor turns, confirm-stage vendor role/ownership re-checks block mid-flow demotion, and duplicate names isolate by `user_id`.
  - Fractional & relative protection: `2.5 bag` and `420 kg DAP` require whole-bag confirmation; `50 bag aur aa gaye` / `20 bag kam kar do` adjust existing inventory explicitly while rejecting negative stock or ambiguous conflicting cues.
- **NLP Evaluation (`eval/run_eval.py`, Historical Preserved + Versioned):**
  - `test_messages.csv` (`82`): **100.0%** Intent (`82/82`), **100.0%** Exact (`82/82`)
  - `edge_messages.csv` (`34`): **100.0%** Intent (`34/34`), **97.1%** Exact (`33/34`, legacy 2-item CSV cap on `E022`)
  - `edge_messages_corrected.jsonl` (`34`): **100.0%** Intent (`34/34`), **100.0%** Exact (`34/34`)
  - `dev_generalization.jsonl` (`60`, Dev Set 1): **100.0%** Intent (`60/60`), **90.0%** Exact (`54/60`)
  - `dev_fresh_tune.jsonl` (`65`, Dev Set 2): **98.5%** Intent (`64/65`), **100.0%** Product/Qty/Location, **84.6%** Exact (`55/65`; 9 `buy` optional `max_price` ceilings stored in `notes`)
  - **`fresh_holdout_messages.jsonl` (`60` msgs `UH001–UH060`):**
    - **`v1.0` Frozen Baseline:** Intent **`66.7%` (`40/60`)** | Product **`94.7%`** | Price **`92.0%`** | Qty **`89.1%`** | Location **`98.1%`** | Macro F1 **`71.2%`** | Exact **`60.0%` (`36/60`)**
    - **`v1.2` Conversational Upgrade Re-run:** Intent **`68.3%` (`41/60`)** | Product **`100.0%` (`57/57`)** | Price **`96.0%` (`24/25`)** | Qty **`95.7%` (`44/46`)** | Location **`100.0%` (`52/52`)** | Macro F1 **`72.6%`** | Weighted F1 **`69.5%`** | Exact **`63.3%` (`38/60`)**
- **Local Micro-Benchmarks (`v1.2`, `scripts/benchmark.py`):**
  `Windows-11-10.0.26300-SP0 | Python 3.12.8 | AMD64 | 15 logical cores` (`:memory:` SQLite):
  - Parser (`n=1,000`): avg **`2.762 ms`**, median **`2.224 ms`**, P95 **`4.616 ms`**
  - Matcher (`n=500`): avg **`0.066 ms`**, median **`0.061 ms`**, P95 **`0.093 ms`**
  - End-to-End `handle_message` (`n=300`): avg **`2.403 ms`**, median **`2.299 ms`**, P95 **`3.041 ms`**
- **See Also:** [`PROJECT_EXPLANATION.md`](PROJECT_EXPLANATION.md) · [`PRESENTATION_DEMO.md`](PRESENTATION_DEMO.md) · [`CONVERSATION_TEST_REPORT.md`](CONVERSATION_TEST_REPORT.md) · [`FINAL_ASSIGNMENT_COMPLIANCE.md`](FINAL_ASSIGNMENT_COMPLIANCE.md).
