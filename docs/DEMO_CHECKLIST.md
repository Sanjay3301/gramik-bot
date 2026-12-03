# Demo & Manual Verification Checklist

Use this checklist when recording the 3-minute demo in Streamlit (`streamlit run app/streamlit_app.py`) or CLI (`python app/cli.py`):

1. **Reset & Seed State:** Click **Reset demo data** (or `/reset`). Confirm the sidebar rate board shows the 4 brief listings (Ramesh Traders Barabanki DAP ₹1350 200b; Surya Agro Lucknow DAP ₹1330 80b; Kisan Kendra Sitapur Urea ₹270 500b; Awadh Krishi Lucknow Urea ₹265 150b) plus MOP, SSP, and NPK.
2. **New Listing + Read-Back:** Select `Ramesh Traders (vendor_a)`, send `"SSP 450 me 100 bag hai, Barabanki"`, verify read-back, reply `"haan"`, confirm it appears on the board.
3. **Price Update:** As `Ramesh Traders`, send `"DAP ab 1340 kar do"`, verify merged read-back keeps stock `200`, reply `"haan"`, confirm board shows ₹1340.
4. **Split Order & Offline Vendor Notices:** Switch to `Mohan Retailer (buyer_lko)`, send `"DAP 250 bag chahiye Lucknow"`, verify split plan (80 @ ₹1330 + 170 @ ₹1340), reply `"split theek hai"`. Switch to `Ramesh Traders` and `Surya Agro` to confirm both received their queued deal notices and stock reduced (`30` remaining on `vendor_a`, `vendor_b` sold out).
5. **No-Match Nearest Cluster Fallback:** Switch to `Agra Kisan (buyer_agr)`, send `"Need 50 bags DAP in Agra"`, verify message states no stock in Agra cluster and points to Lucknow cluster.
6. **48h Reminder Jump:** Click **+48h** (or `/time +48h`), switch to a vendor with an active listing, confirm reminder notice appears.
7. **73h Expiry Jump:** Click **+24h** / **+73h** past 72h, verify active listings expire from the board.
8. **Duplicate / Reruns / Empty Input:** Submit empty spaces (ignored), inspect **Debug** expander for `ParsedMessage` JSON, and check **Eval** tab displays `eval/results.md`.
