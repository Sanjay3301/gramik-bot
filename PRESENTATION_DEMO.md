# Gramik Bot — 5-Minute Live Demonstration Script (`v1.2`)

A crisp, zero-error 5-minute walkthrough using `streamlit run app/streamlit_app.py`. All commands execute against the real backend and SQLite database — nothing is mocked or hardcoded.

---

### Setup (0:00 – 0:20)
1. Click **"Reset demo data"** in the sidebar to guarantee a fresh database at `2026-06-01 08:00:00 UTC`.
2. Highlight the green header badge (`Vendor` / `Buyer`), quick-action buttons, sidebar live clock, and compact rate board.

---

### Step 1: Conversational Greeting & Assistant Role Intro (0:20 – 0:45)
- **Switch user:** `Surya Agro (vendor • lucknow)`
- **Send:** `Namaste, tum kaun ho?`
- **Expected Result:** Introduces itself as Gramik's agricultural trading assistant in Hinglish, lists supported products (`DAP`, `Urea`, `MOP`, `SSP`, `NPK`), and leaves DB untouched.

---

### Step 2: Check Vendor Live Inventory (0:45 – 1:10)
- **Click quick action or type:** `Mera stock dikhao`
- **Expected Result:** Reads Surya Agro's active stock (`DAP 50kg`, `₹/kg`, `₹1,330/bag`, `75 bag`, `Lucknow`, expiry countdown) directly from SQLite.

---

### Step 3: Natural Multi-Turn Price Update & Self-Correction (1:10 – 1:50)
1. **Type:** `mujhe mere bag ka price change krna hai`
   - *Highlight:* Bot detects Hinglish `update`, identifies Surya Agro's single active `DAP` listing (`₹1,330`), and asks for the new rate without confirming an unchanged price.
2. **Type:** `DPA bag ka` -> preserves context via safe transposition matching (`DPA` -> `DAP`).
3. **Type:** `1400 krdo` -> shows **Old vs New Price Card** (`1330 → ₹1,400`, `75 bag`, `Lucknow`).
4. **Type:** `Sorry, 1400 nahi 1450` -> self-corrects cleanly to `₹1,450`.
5. **Type:** `Haan` -> commits `₹1,450`, preserving `75 bags`, and resets listing age on the live Rate Board.

*(Optional extreme-rate demo: `DAP ka price 3000 krdo` -> triggers **`⚠️ Anomaly Alert (>20% Cluster Median)`**, then `Nahi` -> cancels/changes safely.)*

---

### Step 4: New Listing Creation in Hindi/Hinglish (1:50 – 2:15)
- **Type:** `SSP 440 me 100 bag hai, Barabanki`
- **Reply:** `Haan`
- **Expected Result:** SSP (`50kg`, `₹8.8/kg`, `₹440/bag`, `100 bags`, `5,000 kg`) goes live immediately in the sidebar & Rate Board tab.

---

### Step 5: Buyer Rate Check, Recommendation Scores & Single Deal (2:15 – 3:10)
- **Switch user:** `Mohan Retailer (buyer • lucknow)`
- **Type:** `DAP ka kya rate hai?` -> shows cluster `min` / `median` / `max` rates anonymously.
- **Type:** `400 kg DAP chahiye` -> converts `400 kg / 50 kg = 8 bags`, displays up to 3 **anonymous** options + **Matching Explanation Table** (`Price Score 50%`, `Distance Score 30%`, `Stock Score 20%`, `Total Score` — vendor names hidden).
- **Type:** `Option 1 select karo`
- **Expected Result:** Green **Deal Confirmation Card** reveals vendor identity, atomically deducts `8 bags` (`400 kg`) from that listing in SQLite, updates the Rate Board `Updated (-8 bag / -400kg)` status, and queues a 🔔 vendor notification.

---

### Step 6: Split-Order & Nearest-Cluster Fallback (3:10 – 4:10)
1. **As `Mohan Retailer (lucknow)`, type:** `250 bag DAP chahiye Lucknow`
   - No single Lucknow vendor holds 250 bags -> displays **Split-Order Allocation Breakdown** across top cheapest vendors + asks confirmation.
   - **Type:** `Deal confirm karo` (or `split theek hai`) -> atomically settles both legs in one SQLite `BEGIN IMMEDIATE` transaction.
2. **Switch user to `Agra Retailer (buyer • agra)` and type:** `Need 50 bags DAP in Agra`
   - Agra cluster is intentionally seeded empty -> falls back automatically to nearest hub (`Kanpur`), displays centroid `~km`, rate, and waits for confirmation.

---

### Step 7: Live Inventory Verification & Explainability Panel (4:10 – 5:00)
1. **Open the expandable panel `"How Gramik Bot Understood This Message"`** right under the chat box:
   - Show original vs normalized text, detected language, intent, extracted entities (`pack_kg` math), vendor role resolution, state transition, validation status, matching scores, and measured sub-3ms processing latency.
2. **Switch to the `📊 Rate Board` tab:**
   - Show live updated stock counts, `Updated (-X bag)` badges, `₹/kg` primary rate, `Status` (`active`), `Expires In` (`72h`), and test `+48h` / `+73h` sidebar clock jump to verify live expiry & reminder generation.
