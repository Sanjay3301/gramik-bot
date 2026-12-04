# Assumptions and Known Limits

## Core Product & System Assumptions

1. **Listing Expiry (72 hours):** Active listings expire automatically 72 hours after `updated_at` (`expires_at = updated_at + 72h`). This keeps stale stock/prices off the rate board.
2. **48-Hour Reminder:** Vendors with active listings that are at least 48 hours old (and not yet expired) are flagged as reminder candidates so they can refresh or confirm stock.
3. **Outlier Threshold (20%):** A new or updated listing price that deviates by more than 20% from the cluster median (excluding the vendor's own listing) is flagged as an outlier and asks the vendor for confirmation rather than being silently blocked.
4. **Reservation Hold (10 minutes):** When a buyer selects an option, stock is reserved for 10 minutes before final confirmation or expiry release, preventing double-selling during multi-step confirmation.
5. **Deal Auto-Confirmation on Buyer Pick:** Once a buyer explicitly picks a valid option (or split plan) from the displayed choices, the deal confirms immediately in a single transaction, reducing stock and notifying both buyer and vendor(s).
6. **Static Hub Clusters:** Districts are grouped into 8 hand-made UP trading clusters with static hub-to-hub fallback order (`config/clusters.json`). Neighbouring districts trade together; a static map is simple, deterministic, and explainable without external routing APIs.
7. **Canonical Units (Per-Bag Price & Whole-Bag Stock):** All prices are stored as integer rupees per product-specific bag (`pack_kg`: DAP 50 kg, Urea 45 kg, MOP/SSP/NPK 50 kg in `config/products.json`) and quantities as integer whole bags, converted at parse time from `kg`, `quintal`, `ton`, `/kg`, and `/quintal` inputs while displaying `₹/kg` as the primary rate alongside bag conversions. Unknown product package weights never invent a default bag size and instead trigger a clarification request. Fractional bag requests are flagged explicitly rather than silently rounded in chat.
8. **Matching Score Weights (50 / 30 / 20):** Candidate ranking weights price at `0.50`, distance at `0.30`, and stock coverage at `0.20`. Price matters most to buyers, distance lowers transport friction, and full-stock coverage reduces split overhead.
9. **Pending State Expiry (10 minutes):** Conversational pending states (`awaiting_listing_confirm`, `awaiting_buy_pick`, etc.) expire after 10 minutes so stale prompts cannot accidentally confirm old prices or quantities.
10. **Strict Rule-Based Pipeline:** No LLMs, no ML models, and no runtime network requests are used anywhere; all parsing, normalization, and matching rely on `config/*.json` and deterministic Python rules.
11. **UTF-8 & UTC Timestamps:** All files and CSVs use UTF-8 encoding for Devanagari support, and all timestamps are stored as UTC ISO-8601 strings.
12. **Fuzzy Matching Guardrails:** RapidFuzz ratio matching uses a threshold of `80` and only runs on tokens of length `>= 4` outside the domain lexicon/stopwords, preventing short words (`mai`, `hai`, `mein`) from false-matching districts or products.
13. **Out-of-Range Prices (`price_out_of_range`):** Numbers outside a product's `price_range_per_bag` (and not valid per-kg prices) are left as `price_per_bag = None` (so `"price"` goes to `missing` in the parser), while recording `price_out_of_range:<val>` in `notes` so the chat layer can trigger an outlier confirmation when appropriate.
14. **Inclusive Time & Outlier Boundaries:** Expiry (`>= 72h`), reminders (`>= 48h`), pending confirmation (`>= 10m`), and reservation holds (`>= 10m`) are inclusive at the boundary (`now >= deadline`), while outlier flagging is strictly greater than 20% (`|price - median| / median > 0.20`).
15. **Physical vs Reserved Stock:** `listings.stock_bags` stores committed physical inventory (decremented only inside `confirm_deal`). Active reservations temporarily reduce `available_bags` shown to others until consumed or expired at 10 minutes.
16. **Vendor Anonymity Until Deal Confirmation:** Option lists (`top_matches`, `split_plan`) show district, price, available stock, and reason tags only; vendor name and details are revealed only inside `deal_confirmed_buyer` to prevent off-platform circumvention before confirmation.
17. **Unknown User Auto-Provisioning:** An unrecognized `user_id` receives a `role='buyer'` profile ONLY when sending non-vendor turns (`buy`, `price_check`, `yes`, `no`, `unknown`) and is blocked from vendor operations (`listing`, `update`, `remove`) until explicitly registered as `vendor` or `both`.
18. **Outbound Notice Queueing:** Vendor deal notices and 48-hour reminders are both returned by `handle_message` / `emit_48h_reminders` and persisted as `outbound_notice` rows in `events` so offline vendors see them upon opening their chat.

## Known Limits

- **Two-Product Eval CSV Schema:** `data/test_messages.csv` and `data/edge_messages.csv` have columns for up to two items (`*_1`, `*_2`). The parser supports 3+ products in one message (e.g. `E022`), so 3-product messages score as an item-count mismatch against the 2-item CSV schema without altering labels.
- **Maximum 3 Vendors Per Split:** `matcher.split_plan` intentionally caps splits at 3 vendors (`MAX_SPLIT_VENDORS = 3`) because coordinating 4+ trucks for one order is operationally impractical; requests needing 4+ vendors fall back to `partial_cover`.
- **Static District Coordinates & Clusters:** Distances use district centroids (`haversine_km`) and 8 static UP clusters (`config/clusters.json`) rather than live road routing.
- **No Delivery/Credit Terms in v1:** Listings carry the 5 required fields (`vendor`, `location`, `product`, `price`, `stock`) and assume ex-godown/standard cash terms.
- **Single-Node SQLite Concurrency:** `BEGIN IMMEDIATE` and `busy_timeout = 5000` serialize multi-threaded writes cleanly on a single host; multi-host production deployment would swap SQLite for PostgreSQL row locking (`SELECT ... FOR UPDATE`).
