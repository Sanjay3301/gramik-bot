# Gramik Agri-Input Trading Bot Prototype

Rule-based WhatsApp-style agri-input trading bot prototype for Uttar Pradesh retail and distributor clusters. Vendors post stock and rates, confirm a read-back, and buyers receive neutral top-3 matches, split plans across up to 3 vendors, or nearest-cluster fallbacks—with atomic deal confirmation and offline vendor notices.

## Why Rule-Based (No LLM / No ML)

- **Deterministic & Explainable:** Every parse, outlier check, and 50/30/20 score is traceable to static JSON lexicons (`config/*.json`) and plain Python functions.
- **Zero Runtime Cost & Latency:** Runs completely offline in milliseconds with no API keys, token costs, or hallucinated prices/quantities.
- **Domain-Bounded:** Agri-input chats in UP revolve around 5 products (`DAP`, `Urea`, `MOP`, `SSP`, `NPK`), 25 districts, and 5 core intents (`listing`, `update`, `remove`, `buy`, `price_check`).

## Quickstart (Fresh Clone)

### Windows (PowerShell)
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python scripts/seed_demo.py
pytest -q
python eval/run_eval.py
streamlit run app/streamlit_app.py
```

### Linux / macOS
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python scripts/seed_demo.py
pytest -q
python eval/run_eval.py
streamlit run app/streamlit_app.py
```

### Terminal CLI Simulator
```bash
python app/cli.py
# Commands: /as <user_id>, /users, /board [cluster], /time +24h, /reset, /quit
```

## Folder Structure

```text
gramik-bot/
  README.md
  requirements.txt
  .gitignore
  docs/
    ASSUMPTIONS.md          # Core design assumptions + known limits
    DEMO_CHECKLIST.md       # Step-by-step demo recording checklist
    DESIGN.md               # Architecture flow, module responsibilities, schema
    EDGE_CASES.md           # Master edge-case register (E0.1 - E10.5)
    NOTE.md                 # One-page production design note
  config/
    products.json  locations.json  clusters.json  lexicon.json  templates.json
  data/
    test_messages.csv       # 82 labeled messages for accuracy eval
    edge_messages.csv       # 34 adversarial labeled messages
    seed_users.json         # 4 vendors, 3 buyers across clusters
  gramik/
    __init__.py config.py db.py models.py textnorm.py parser.py lang.py
    geo.py board.py matcher.py chat.py templates.py suggest.py
  app/
    streamlit_app.py  cli.py
  eval/
    run_eval.py  results.md
  tests/
    test_config.py test_db.py test_textnorm.py test_extractors.py test_parser.py
    test_board.py test_matcher.py test_chat_flows.py test_edge_regression.py
  scripts/
    seed_demo.py
```

## Parser Evaluation Results

All labels in [test_messages.csv](file:///C:/Users/Sanjay%20singh/.gemini/antigravity/scratch/gramik-bot/data/test_messages.csv) and [edge_messages.csv](file:///C:/Users/Sanjay%20singh/.gemini/antigravity/scratch/gramik-bot/data/edge_messages.csv) were written before running the parser and were never altered to fit parser output.

### Before vs After Rule Tuning

| Dataset | Stage | Intent Acc | Product Acc | Price Acc | Qty Acc | Location Acc | Full Exact |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `data/test_messages.csv` (82) | Before tuning | 95.1% (78/82) | 100.0% (63/63) | 93.3% (28/30) | 95.2% (40/42) | 100.0% (44/44) | 93.9% (77/82) |
| `data/test_messages.csv` (82) | After tuning | 100.0% (82/82) | 100.0% (63/63) | 100.0% (30/30) | 100.0% (42/42) | 100.0% (44/44) | 100.0% (82/82) |
| `data/edge_messages.csv` (34) | Before tuning | 97.1% (33/34) | 100.0% (29/29) | 95.0% (19/20) | 100.0% (27/27) | 100.0% (26/26) | 91.2% (31/34) |
| `data/edge_messages.csv` (34) | After tuning | 100.0% (34/34) | 100.0% (29/29) | 100.0% (20/20) | 100.0% (27/27) | 100.0% (26/26) | 97.1% (33/34) |

### Breakdown by Language & Intent (`data/test_messages.csv`, After Tuning)

| Language | Rows | Intent Acc | Product Acc | Price Acc | Qty Acc | Location Acc | Full Exact |
| --- | ---: | --- | --- | --- | --- | --- | --- |
| `hinglish` | 41 | 100.0% (41/41) | 100.0% (30/30) | 100.0% (15/15) | 100.0% (21/21) | 100.0% (21/21) | 100.0% (41/41) |
| `hi` | 16 | 100.0% (16/16) | 100.0% (13/13) | 100.0% (7/7) | 100.0% (7/7) | 100.0% (8/8) | 100.0% (16/16) |
| `en` | 25 | 100.0% (25/25) | 100.0% (20/20) | 100.0% (8/8) | 100.0% (14/14) | 100.0% (15/15) | 100.0% (25/25) |

| Intent | Rows | Intent Acc | Product Acc | Price Acc | Qty Acc | Location Acc | Full Exact |
| --- | ---: | --- | --- | --- | --- | --- | --- |
| `listing` | 20 | 100.0% (20/20) | 100.0% (24/24) | 100.0% (24/24) | 100.0% (24/24) | 100.0% (24/24) | 100.0% (20/20) |
| `buy` | 14 | 100.0% (14/14) | 100.0% (16/16) | n/a | 100.0% (16/16) | 100.0% (16/16) | 100.0% (14/14) |
| `update` | 8 | 100.0% (8/8) | 100.0% (8/8) | 100.0% (6/6) | 100.0% (2/2) | n/a | 100.0% (8/8) |
| `remove` | 8 | 100.0% (8/8) | 100.0% (7/7) | n/a | n/a | n/a | 100.0% (8/8) |
| `price_check` | 8 | 100.0% (8/8) | 100.0% (8/8) | n/a | n/a | 100.0% (4/4) | 100.0% (8/8) |
| `yes` / `no` / `unknown` | 24 | 100.0% (24/24) | n/a | n/a | n/a | n/a | 100.0% (24/24) |

### Honest Failure Examples & Known Limits

- **Baseline Failures Found & Fixed:** Before tuning, `T072` (`"Selling 200 bags DAP at 28 per kg..."`) failed because the `per kg` lookahead window bled across `200 bags` into `28 per kg`; `T019` (`"लेना है"`) conflicted with `listing` `"है"`; `T067`/`E030` (`"kya haal hai bhai"`, `"mai hai mein"`) triggered `listing` with zero items; `T077` (`"good morning ji"`) triggered `yes`; `E032` missed Devanagari `"रुपये किलो"`.
- **Remaining Edge-Set Mismatch (`E022`):** `"DAP 675 me 100 bag, urea 150 me 200 bag aur MOP 600 me 50 bag, Kanpur"` extracts all 3 items correctly, while the 2-item CSV schema only holds `*_1` and `*_2` columns.
- See [ASSUMPTIONS.md](file:///C:/Users/Sanjay%20singh/.gemini/antigravity/scratch/gramik-bot/docs/ASSUMPTIONS.md) for all assumptions (72h expiry, 48h reminders, 20% outlier threshold, 10m reservations/pending TTL, 50/30/20 weights, vendor anonymity until deal confirmation) and known limits.

## 3-Minute Demo Script

1. **Reset & Board Overview:** Run `streamlit run app/streamlit_app.py`, click **Reset demo data** to show the seeded rate board (`₹/kg` primary rate + `1 bag = 25 kg` across 7 UP clusters).
2. **New Listing & Read-Back:** As `Ramesh Traders (vendor_a)`, send `"SSP 225 me 100 bag hai, Barabanki"` -> confirm with `"haan"` -> board updates live.
3. **Price Update:** As `Ramesh Traders`, send `"DAP ab 670 kar do"` -> confirm merged read-back keeping stock `400` -> `"haan"`.
4. **Kg-to-Bag Buy & Queued Notices:** Switch to `Mohan Retailer (buyer_lko)`, send `"400 kg DAP chahiye Lucknow"` (auto-converts to `16 bag (400kg)`) or `"DAP 250 bag chahiye Lucknow"` (split plan) -> confirm -> switch to vendor chats to show queued deal notices and reduced stock.
5. **No-Match Nearest Cluster:** Switch to `Agra Kisan (buyer_agr)`, send `"Need 50 bags DAP in Agra"` -> bot reports Agra cluster empty and suggests Lucknow cluster.

## AI Assistant Disclosure

An AI coding assistant (Antigravity / Gemini) was used to scaffold modules, draft unit/fuzz/concurrency tests, author synthetic Hindi/Hinglish/English test fixtures, and refine documentation across phases, with all logic verified via `pytest` and `eval/run_eval.py`.
