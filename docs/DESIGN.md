# Architecture & System Design

## End-to-End Flow (Vendor Listing to Confirmed Deal)

```text
  [Vendor WhatsApp / UI]
           |
           v
  textnorm.normalize()  ---> Devanagari digits, number words, k/sau, unit-pairs
           |
           v
  parser.parse_message() --> ParsedMessage (intent, items, confidence, missing)
           |
           v
  chat.handle_message()  --> idempotency -> rate limit -> session state machine
      |            |
      | (vendor)   +--> Read-back / Outlier check (>20% median) / Missing-field loop
      |                 |
      |                 v  ("haan")
      |            board.confirm_listing()  ---> SQLite (active, 72h TTL, events row)
      |
      +--> (buyer) matcher.match_request()  ---> 50/30/20 score -> top 3 / split / fallback
                        |
                        v  ("1" / "split theek hai")
                   board.reserve() + board.confirm_deal() (BEGIN IMMEDIATE atomic txn)
                        |
                        +--> Buyer confirmation (reveals vendor name & district)
                        +--> Queued outbound notices to each vendor + stock reduced
```

## Module Responsibilities (`gramik/`)

| Module | Responsibility |
| --- | --- |
| `config.py` | Load and strictly validate the JSON files in `config/` (`products`, `locations`, `clusters`, `lexicon`, `templates`, and optional `settings.json`); fail loudly on collisions or invalid settings. |
| `db.py` | SQLite connection setup (busy timeout/FKs), schema initialization, user CRUD, and `events` audit logging. |
| `models.py` | Canonical `ParsedMessage` and `ParsedItem` dataclasses shared between parser, chat, board, and matcher. |
| `textnorm.py` | Unicode NFKC cleanup, Devanagari digits, Hindi number words (`dedh sau`, `1.2k`, `13.5 sau`), range lower-bounding, and unit-paired tokenization. |
| `lang.py` | Majority-rule reply language detection (`hi`, `hinglish`, `en`). |
| `parser.py` | Field extractors (`find_products`, `find_location`, `find_quantity`, `find_price`, `disambiguate_numbers`), segment splitting, and intent tie-breaking. |
| `geo.py` | Great-circle `haversine_km`, district-to-cluster mapping, and hub-to-hub `nearest_clusters`. |
| `board.py` | Rate-board lifecycle: vendor identity/ownership validation, configurable pending TTL (10m), active expiry (72h), 48h reminders, >20% median outlier flagging, 10m reservation holds, and idempotent atomic `confirm_deal`. |
| `matcher.py` | Neutral configurable 50/30/20 scoring, deterministic tie-breaks, top-3 single options, cheapest `<=3`-vendor split plan (configurable), partial cover, and nearest-cluster fallback. |
| `templates.py` | Multilingual template rendering (`hi`, `hinglish`, `en`) capped at 3 lines and anonymous option formatting. |
| `suggest.py` | Optional non-binding cluster median hint (>5% and <=20% diff, `>=3` peers, never leaks peer names or prices). |
| `chat.py` | Conversational state machine stored in `sessions` (`10m` TTL), idempotency (`processed_messages`), rate limiting, `handle_message_with_trace()` safe diagnostics, and offline vendor notice queueing. |

## SQLite Schema Summary

- `users`: profile (`user_id`, `name`, `role`, `district`, `cluster`, `lang`).
- `listings`: vendor offers with `CHECK (price_per_bag > 0)`, `CHECK (stock_bags >= 0)`, and a partial `UNIQUE` index enforcing at most one `active` or `pending_confirmation` row per `(vendor_id, product)`.
- `reservations`: 10-minute stock holds deducted from visible availability (`available_bags`).
- `deals` & `deal_items`: atomic order header and per-vendor line items.
- `sessions`: per-user state machine (`state`, `pending_json`, `updated_at`).
- `events`: append-only audit log for state changes, rate limiting, reminders, and queued outbound notices.
- `processed_messages`: primary-key `msg_id` table guaranteeing idempotent message handling.
