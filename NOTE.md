# Gramik Agri-Input Trading Bot — Production Design Note

## 1. End-to-End Workflow (Vendor Message to Confirmed Deal)

```text
Vendor Msg ─▶ Auth (user_id/role) ─▶ Normalize & Parse ─▶ Read-Back (+ Outlier >20% Gate) ─▶ "Haan" ─▶ Live on Cluster Board (72h TTL)
                                                                                                               │
Buyer Msg  ─▶ Normalize & Parse ─▶ Match (50% Price / 30% Dist / 20% Stock) ◀──────────────────────────────────┘
                                         │
                  ┌──────────────────────┼──────────────────────┐
                  ▼                      ▼                      ▼
            Top 3 Single           Split (<=3 Vendors)    Partial / Nearest Cluster
                  └──────────────────────┼──────────────────────┘
                                         ▼  Buyer Pick ("1" / "split theek hai")
                      Atomic Reserve (10m) + Idempotent Confirm Deal (SQLite Txn)
                                         │
                    ┌────────────────────┴────────────────────┐
                    ▼                                         ▼
        Buyer Receipt (Vendor Revealed)          Vendor Deal Notice (Queued Template)
```

1. **Vendor Posting & Confirmation:** Authenticated vendor/session posts a Hinglish, Hindi, or English rate/stock message (`DAP 50kg`, `Urea 45kg`, etc.). Missing fields prompt sequentially, `>20%` median deviations request explicit confirmation, and `"Haan"` activates the listing (`72h` expiry).
2. **Buyer Matching & Atomic Settlement:** Buyer submits product, qty (or kg/quintal converted to exact bags), and district. Bot ranks active unreserved stock neutrally and executes buyer selection atomically via `BEGIN IMMEDIATE` with `idempotency_key` deduplication, deducting stock and queueing vendor notices.

## 2. WhatsApp Layer vs. Backend Responsibilities

- **WhatsApp Business Cloud API (Edge):** Webhook ingestion (`msg_id`, sender phone mapped to stable `user_id`, text/interactive button payloads), delivery/read receipts, 24-hour customer-service session window tracking, and Meta template dispatch.
- **Backend (`gramik/` + DB):** Identity/role authorization (`validate_vendor_identity`), message idempotency (`processed_messages`), rate limiting (`20/min`), deterministic multilingual NLP (`textnorm` + `parser`), rate-board lifecycle (`72h` expiry / `48h` reminders), outlier checks, matching/splitting, atomic inventory reservation/confirmation (`confirm_deal`), and audit logging (`events`).

## 3. WhatsApp Business 24-Hour Service Window & Approved Templates

- **24-Hour Service Window:** Free-form replies (missing-field prompts, read-backs, top-3 match lists, price checks) are sent freely while a user's customer-service session is open (`<= 24h` since their last inbound message).
- **Approved Utility Templates:** Vendor deal alerts (`deal_notice_vendor`) and `48h` refresh reminders (`expired_reminder`) frequently fire asynchronously after `24h` of inactivity and **must** use pre-approved Meta utility templates with parameterized placeholders (`hi`, `hinglish`, `en`). Interactive Quick-Reply buttons (`Haan`/`Nahi`, `1`/`2`/`3`/`Confirm Split`) reduce typos and ambiguous free text.

## 4. Fake or Suspicious Rate Prevention & Detection

1. **Authenticated Stable IDs & Role Guards:** Listings require explicitly registered `vendor`/`both` accounts mapped to unique `user_id`s; unknown callers are never auto-provisioned with vendor privileges (auto-registration assigns `role='buyer'` only), and cross-vendor or confirmation-stage bypass attempts are blocked.
2. **Median Outlier Gate (`>20%` Configurable):** New/updated prices deviating `>20%` from comparable active cluster peer median (`>=3` peers, else nearest cluster) trigger explicit confirmation and carry `⚠️ OUTLIER` review flags. **Crucially, an outlier flag signals price anomaly for human/buyer review — it is not proof of fraud** (legitimate bulk discounts or acute shortages can deviate `>20%`).
3. **Abuse Rate Limits & Freshness Expiry:** Throttling (`20 msgs/min`), append-only `events` audit trails, `48h` reminders, and `72h` auto-expiry limit rapid bait-price churn and stale quotes.

## 5. Pre-Deal Vendor Anonymity Justification

- **Policy:** Pre-deal options display **district, per-kg/per-bag price, available stock, and reason tags** (`"sabse sasta"`, `"nazdeek"`, `"poora stock"`). Vendor name/identity is disclosed **only inside `deal_confirmed_buyer`**.
- **Trade-off:** Hiding identities pre-deal prevents disintermediation (buyers calling vendors off-platform after bot discovery), preserves unbiased 50/30/20 ranking neutrality, and protects vendor pricing privacy—at a modest cost to buyer brand confidence, which verified cluster badges/fulfillment ratings can offset in production.

## 6. One Additional Field & Three Measurable Business KPIs

- **Additional Listing Field:** `delivery_terms` (`ex_godown` vs `delivered_within_km` + optional freight `/bag`) on `listings` — on 50 kg / 45 kg bulk bags, transport charges often flip which supplier has the lowest landed cost.
- **Three Measurable Business KPIs:**
  1. **Successful Order Fulfilment Rate:** `%` of buyer deal confirmations delivered without vendor stock-out or cancellation (measures real inventory accuracy & trust).
  2. **Median Time to Find a Suitable Vendor:** median seconds from first buyer `buy` message to confirmed vendor match/split selection (measures liquidity & UX friction).
  3. **Percentage of Active Listings with Recently Verified Prices & Stock:** `%` of active listings refreshed/confirmed within `<48h` (measures rate-board freshness and reminder efficacy).
