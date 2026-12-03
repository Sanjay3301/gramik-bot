# Gramik Agri-Input Trading Bot — Production Design Note

## 1. End-to-End Message & Deal Flow

```text
Vendor Msg ─▶ Normalize & Parse ─▶ Read-Back (+ Outlier >20% Check) ─▶ "Haan" ─▶ Live on Cluster Board (72h TTL)
                                                                                        │
Buyer Msg  ─▶ Normalize & Parse ─▶ Match (50% Price / 30% Dist / 20% Stock) ◀───────────┘
                                         │
                  ┌──────────────────────┼──────────────────────┐
                  ▼                      ▼                      ▼
            Top 3 Single           Split (<=3 Vendors)    Partial / Nearest Cluster
                  └──────────────────────┼──────────────────────┘
                                         ▼  Buyer Pick ("1" / "split theek hai")
                      Atomic Reserve + Confirm Deal (1 DB Transaction)
                                         │
                    ┌────────────────────┴────────────────────┐
                    ▼                                         ▼
        Buyer Receipt (Vendor Name Revealed)     Vendor Deal Notice (Queued Template)
```

## 2. WhatsApp Layer vs. Backend Boundary

- **WhatsApp Business Cloud API (Edge):** Webhook ingestion (`msg_id`, sender phone, text/button payload), delivery/read receipts, 24-hour customer-service session tracking, and approved template dispatch.
- **Backend (`gramik/` + DB):** All state (`sessions`), idempotency (`processed_messages`), deterministic NLP (`textnorm` + `parser`), rate-board storage, outlier checks, matching/splitting, atomic stock locking (`confirm_deal`), and audit logging (`events`).

## 3. WhatsApp Business API Constraints

- **24-Hour Service Window:** Free-form replies (read-backs, clarifying questions, match lists) are allowed only within 24 hours of a user's last inbound message.
- **Approved Templates for Out-of-Window Pushes:** Deal notices to vendors (`deal_notice_vendor`) and 48-hour refresh reminders (`expired_reminder`) often fire outside the 24h window and **must** use pre-approved WhatsApp utility templates. Keeping the outbound template catalog small and generic (2–3 parameterized templates) simplifies Meta review across Hindi, Hinglish, and English.
- **Quick-Reply Buttons:** Confirmations (`Haan` / `Nahi`), field corrections, and option picks (`1` / `2` / `3` / `Confirm Split`) map naturally to interactive reply buttons, cutting typo rates and ambiguous free text.

## 4. Preventing Fake or Stale Rates

1. **Verified Onboarding:** Only KYC-verified distributors/retailers in a cluster can post listings (`users.role`).
2. **Median Outlier Gate (>20%):** Extreme bait prices (`₹135` or `₹13,500`) trigger `"pakka?"` confirmation instead of silently polluting rankings.
3. **Rate Limits & Audit Trail:** Per-user message throttling (`20/min`) and an append-only `events` log expose rapid price-manipulation attempts.
4. **Honouring Confirmed Deals & Reputation:** Auto-expiring listings at 72h (with 48h reminders) prevents stale bait rates; repeated cancellations or stock mismatches after deal confirmation reduce vendor reputation / suspend listing privileges.

## 5. Vendor Anonymity Before Confirmation

- **Policy:** Buyers first see **district, per-bag price, available stock, and reason tag** (`"sabse sasta"`, `"nazdeek"`, `"poora stock"`). The vendor's **name and contact** are revealed **only inside `deal_confirmed_buyer`**.
- **Trade-off:** Hiding identities pre-deal prevents off-platform circumvention (buyers calling the cheapest vendor directly after using the bot for discovery) and preserves platform neutrality, at a small cost in pre-deal buyer trust—mitigated by showing verified cluster badges or aggregate fulfillment scores.

## 6. One Field to Add Next & Three Metrics to Track

- **One Field to Add:** `delivery_terms` (`pickup` vs `delivered_within_km` or `valid_until`) on `listings` — transport cost on 50 kg fertilizer bags often decides whether a slightly cheaper distant vendor actually beats a local pickup.
- **Three Numbers to Track:**
  1. **Cluster Match Rate:** `%` of `buy` requests that find local full or split coverage (measures supply liquidity and cluster boundaries).
  2. **Listing-to-Deal Conversion Rate:** `%` of confirmed listings resulting in at least one completed deal (measures price competitiveness and buyer trust).
  3. **Median Age of Active Listings (hours):** tracks rate-board freshness and whether the 48h reminder / 72h expiry cadence keeps quotes accurate.
