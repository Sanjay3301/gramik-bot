# Parser Evaluation Results

### Main Test Set Overall

| Group | Rows | Intent Acc | Product Acc | Price Acc | Qty Acc | Location Acc | Full Exact |
| --- | ---: | --- | --- | --- | --- | --- | --- |
| Overall | 82 | 100.0% (82/82) | 100.0% (63/63) | 100.0% (30/30) | 100.0% (42/42) | 100.0% (44/44) | 100.0% (82/82) |

### By Language (Main)

| Group | Rows | Intent Acc | Product Acc | Price Acc | Qty Acc | Location Acc | Full Exact |
| --- | ---: | --- | --- | --- | --- | --- | --- |
| hinglish | 41 | 100.0% (41/41) | 100.0% (30/30) | 100.0% (15/15) | 100.0% (21/21) | 100.0% (21/21) | 100.0% (41/41) |
| hi | 16 | 100.0% (16/16) | 100.0% (13/13) | 100.0% (7/7) | 100.0% (7/7) | 100.0% (8/8) | 100.0% (16/16) |
| en | 25 | 100.0% (25/25) | 100.0% (20/20) | 100.0% (8/8) | 100.0% (14/14) | 100.0% (15/15) | 100.0% (25/25) |

### By Intent (Main)

| Group | Rows | Intent Acc | Product Acc | Price Acc | Qty Acc | Location Acc | Full Exact |
| --- | ---: | --- | --- | --- | --- | --- | --- |
| listing | 20 | 100.0% (20/20) | 100.0% (24/24) | 100.0% (24/24) | 100.0% (24/24) | 100.0% (24/24) | 100.0% (20/20) |
| buy | 14 | 100.0% (14/14) | 100.0% (16/16) | n/a | 100.0% (16/16) | 100.0% (16/16) | 100.0% (14/14) |
| update | 8 | 100.0% (8/8) | 100.0% (8/8) | 100.0% (6/6) | 100.0% (2/2) | n/a | 100.0% (8/8) |
| remove | 8 | 100.0% (8/8) | 100.0% (7/7) | n/a | n/a | n/a | 100.0% (8/8) |
| price_check | 8 | 100.0% (8/8) | 100.0% (8/8) | n/a | n/a | 100.0% (4/4) | 100.0% (8/8) |
| yes | 8 | 100.0% (8/8) | n/a | n/a | n/a | n/a | 100.0% (8/8) |
| no | 8 | 100.0% (8/8) | n/a | n/a | n/a | n/a | 100.0% (8/8) |
| unknown | 8 | 100.0% (8/8) | n/a | n/a | n/a | n/a | 100.0% (8/8) |

### Intent Precision, Recall & F1-Score

| Intent | Support | TP | FP | FN | Precision | Recall | F1-Score |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| listing | 20 | 20 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| buy | 14 | 14 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| update | 8 | 8 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| remove | 8 | 8 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| price_check | 8 | 8 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| yes | 8 | 8 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| no | 8 | 8 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| unknown | 8 | 8 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| **Macro Avg F1** | 82 | | | | | | **100.0%** |
| **Weighted Avg F1** | 82 | | | | | | **100.0%** |

### Intent Confusion Matrix

| true \ pred | listing | buy | update | remove | price_check | yes | no | unknown |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| listing | 20 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| buy | 0 | 14 | 0 | 0 | 0 | 0 | 0 | 0 |
| update | 0 | 0 | 8 | 0 | 0 | 0 | 0 | 0 |
| remove | 0 | 0 | 0 | 8 | 0 | 0 | 0 | 0 |
| price_check | 0 | 0 | 0 | 0 | 8 | 0 | 0 | 0 |
| yes | 0 | 0 | 0 | 0 | 0 | 8 | 0 | 0 |
| no | 0 | 0 | 0 | 0 | 0 | 0 | 8 | 0 |
| unknown | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 8 |

### Main Set Failures (0)

_No failures._

### Adversarial Edge Set Overall

| Group | Rows | Intent Acc | Product Acc | Price Acc | Qty Acc | Location Acc | Full Exact |
| --- | ---: | --- | --- | --- | --- | --- | --- |
| Edge Overall (CSV Legacy) | 34 | 100.0% (34/34) | 100.0% (29/29) | 100.0% (20/20) | 100.0% (27/27) | 100.0% (26/26) | 97.1% (33/34) |

### Edge Set Failures (CSV Legacy) (1)

| id | message | expected | got |
| --- | --- | --- | --- |
| E022 | DAP 1350 me 100 bag, urea 270 me 200 bag aur MOP 1200 me 50 bag, Kanpur | listing [dap/1350/100/kanpur; urea/270/200/kanpur] | listing [dap/1350/100/kanpur; urea/270/200/kanpur; mop/1200/50/kanpur] |

### Corrected Adversarial Edge Set (JSONL)

| Group | Rows | Intent Acc | Product Acc | Price Acc | Qty Acc | Location Acc | Full Exact |
| --- | ---: | --- | --- | --- | --- | --- | --- |
| Edge Corrected JSONL | 34 | 100.0% (34/34) | 100.0% (30/30) | 100.0% (21/21) | 100.0% (28/28) | 100.0% (27/27) | 100.0% (34/34) |

### Edge Corrected JSONL Failures (0)

_No failures._

### Previously Evaluated Dev Set (dev_generalization.jsonl)

| Group | Rows | Intent Acc | Product Acc | Price Acc | Qty Acc | Location Acc | Full Exact |
| --- | ---: | --- | --- | --- | --- | --- | --- |
| Dev Set 1 (60) | 60 | 100.0% (60/60) | 100.0% (54/54) | 96.6% (28/29) | 100.0% (41/41) | 89.1% (41/46) | 90.0% (54/60) |

### Dev Set 1 Failures (6)

| id | message | expected | got |
| --- | --- | --- | --- |
| H003 | Offering 90 bags MOP at Rs 1230 in Sultanpur | listing [mop/1230/90/sultanpur] | listing [mop/1230/90/-] |
| H004 | SSP 21000/ton? No, SSP 430 me 250 bag rakha hai Unao | listing [ssp/430/250/unnao] | listing [ssp/-/-/unnao; ssp/-/250/unnao] |
| H013 | Please arrange 0.9 quintal Urea in Bahraich | buy [urea/-/2/bahraich] | buy [urea/-/2/-] |
| H017 | DAP 1320 tak 150 bag kharidna hai Etawah | buy [dap/-/150/etawah] | buy [dap/-/150/-] |
| H019 | MOP 110 katta chahiye Aligarh | buy [mop/-/110/aligarh] | buy [mop/-/110/-] |
| H059 | hrd me Urea 270 ka 200 bag pada hai | listing [urea/270/200/hardoi] | listing [urea/270/200/-] |

### Reclassified Dev Set 2 (dev_fresh_tune.jsonl)

| Group | Rows | Intent Acc | Product Acc | Price Acc | Qty Acc | Location Acc | Full Exact |
| --- | ---: | --- | --- | --- | --- | --- | --- |
| Dev Set 2 (65) | 65 | 98.5% (64/65) | 100.0% (67/67) | 64.4% (29/45) | 100.0% (47/47) | 100.0% (56/56) | 84.6% (55/65) |

### Dev Set 2 Failures (10)

| id | message | expected | got |
| --- | --- | --- | --- |
| FH002 | Urgent requirement in Varanasi: need 900 kg Urea at max Rs 6/kg, please confirm if ready. | buy [urea/270/20/varanasi] | buy [urea/-/20/varanasi] |
| FH012 | जौनपुर में ४.५ क्विंटल यूरिया चाहिए, ६०० रुपये प्रति क्विंटल के हिसाब से दिलवा दो। | buy [urea/270/10/jaunpur] | buy [urea/-/10/jaunpur] |
| FH019 | Bhaiya Unnao mandi ke liye urgent order: DAP 40 bag @ 1350, Urea 60 bag @ 266, MOP 25 bag @ 1620, NPK 35 bag @ 1450 bhejwa do. | buy [dap/1350/40/unnao; urea/266/60/unnao; mop/1620/25/unnao; npk/1450/35/unnao] | buy [dap/-/40/unnao; urea/-/60/unnao; mop/-/25/unnao; npk/-/35/unnao] |
| FH033 | बस्ती के लिए ३० बोरी एनपीके १४५० रुपये के भाव से भिजवा दो। | buy [npk/1450/30/basti] | buy [npk/-/30/basti] |
| FH035 | Require for Pratapgarh depot: 50 bags DAP @ 1345, 70 bags Urea @ 265, and 40 bags SSP @ 385. | buy [dap/1345/50/pratapgarh; urea/265/70/pratapgarh; ssp/385/40/pratapgarh] | buy [dap/-/50/pratapgarh; urea/-/70/pratapgarh; ssp/-/40/pratapgarh] |
| FH047 | Need 1.5 ton SSP in Jhansi at Rs 8/kg max, urgent delivery. | buy [ssp/400/30/-] | buy [ssp/-/30/-] |
| FH048 | सीतापुर में ५० पैकेट जिंक सल्फेट चाहिए, क्या भाव मिलेगा? | unknown [no-items] | buy [-/-/-/sitapur] |
| FH052 | Bhaiya Barabanki me 1.8 ton Urea @ 268 aur 25 bag DAP @ 1355 chahiye, aaj hi bhejwa do. | buy [urea/268/40/barabanki; dap/1355/25/barabanki] | buy [urea/-/40/barabanki; dap/-/25/barabanki] |
| FH059 | Looking to buy DAP at Rs 1340/bag in Varanasi, let me know available quantity. | buy [dap/1340/-/varanasi] | buy [dap/-/-/varanasi] |
| FH063 | Sultanpur ke liye 9 quintal Urea @ 600/qtl aur 15 quintal SSP @ 760/qtl chahiye. | buy [urea/270/20/-; ssp/380/30/-] | buy [urea/-/20/-; ssp/-/30/-] |

### Independent Unseen Holdout Set Overall

| Group | Rows | Intent Acc | Product Acc | Price Acc | Qty Acc | Location Acc | Full Exact |
| --- | ---: | --- | --- | --- | --- | --- | --- |
| Fresh Holdout Overall | 60 | 68.3% (41/60) | 100.0% (57/57) | 96.0% (24/25) | 95.7% (44/46) | 100.0% (52/52) | 63.3% (38/60) |

### By Language (Fresh Holdout)

| Group | Rows | Intent Acc | Product Acc | Price Acc | Qty Acc | Location Acc | Full Exact |
| --- | ---: | --- | --- | --- | --- | --- | --- |
| hinglish | 22 | 81.8% (18/22) | 100.0% (17/17) | 87.5% (7/8) | 81.8% (9/11) | 100.0% (14/14) | 68.2% (15/22) |
| hi | 19 | 63.2% (12/19) | 100.0% (17/17) | 100.0% (7/7) | 100.0% (15/15) | 100.0% (17/17) | 63.2% (12/19) |
| en | 19 | 57.9% (11/19) | 100.0% (23/23) | 100.0% (10/10) | 100.0% (20/20) | 100.0% (21/21) | 57.9% (11/19) |

### By Intent (Fresh Holdout)

| Group | Rows | Intent Acc | Product Acc | Price Acc | Qty Acc | Location Acc | Full Exact |
| --- | ---: | --- | --- | --- | --- | --- | --- |
| listing | 12 | 83.3% (10/12) | 100.0% (22/22) | 95.0% (19/20) | 95.2% (20/21) | 100.0% (21/21) | 75.0% (9/12) |
| buy | 12 | 33.3% (4/12) | 100.0% (20/20) | n/a | 100.0% (19/19) | 100.0% (17/17) | 33.3% (4/12) |
| price_check | 6 | 66.7% (4/6) | 100.0% (4/4) | n/a | n/a | 100.0% (4/4) | 66.7% (4/6) |
| update | 8 | 75.0% (6/8) | 100.0% (7/7) | 100.0% (5/5) | 83.3% (5/6) | 100.0% (6/6) | 62.5% (5/8) |
| yes | 5 | 100.0% (5/5) | n/a | n/a | n/a | n/a | 100.0% (5/5) |
| remove | 6 | 66.7% (4/6) | 100.0% (4/4) | n/a | n/a | 100.0% (4/4) | 50.0% (3/6) |
| unknown | 6 | 66.7% (4/6) | n/a | n/a | n/a | n/a | 66.7% (4/6) |
| no | 5 | 80.0% (4/5) | n/a | n/a | n/a | n/a | 80.0% (4/5) |

### Intent Precision, Recall & F1-Score

| Intent | Support | TP | FP | FN | Precision | Recall | F1-Score |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| listing | 12 | 10 | 7 | 2 | 58.8% | 83.3% | 69.0% |
| buy | 12 | 4 | 0 | 8 | 100.0% | 33.3% | 50.0% |
| update | 8 | 6 | 1 | 2 | 85.7% | 75.0% | 80.0% |
| remove | 6 | 4 | 0 | 2 | 100.0% | 66.7% | 80.0% |
| price_check | 6 | 4 | 1 | 2 | 80.0% | 66.7% | 72.7% |
| yes | 5 | 5 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| no | 5 | 4 | 0 | 1 | 100.0% | 80.0% | 88.9% |
| unknown | 6 | 4 | 10 | 2 | 28.6% | 66.7% | 40.0% |
| **Macro Avg F1** | 60 | | | | | | **72.6%** |
| **Weighted Avg F1** | 60 | | | | | | **69.5%** |

### Intent Confusion Matrix

| true \ pred | listing | buy | update | remove | price_check | yes | no | unknown |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| listing | 10 | 0 | 0 | 0 | 1 | 0 | 0 | 1 |
| buy | 2 | 4 | 0 | 0 | 0 | 0 | 0 | 6 |
| update | 2 | 0 | 6 | 0 | 0 | 0 | 0 | 0 |
| remove | 1 | 0 | 0 | 4 | 0 | 0 | 0 | 1 |
| price_check | 0 | 0 | 1 | 0 | 4 | 0 | 0 | 1 |
| yes | 0 | 0 | 0 | 0 | 0 | 5 | 0 | 0 |
| no | 0 | 0 | 0 | 0 | 0 | 0 | 4 | 1 |
| unknown | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 4 |

### Holdout Error Categories

| Category | Count |
| --- | ---: |
| intent_mismatch | 19 |
| item_count_mismatch | 1 |
| price_mismatch | 1 |
| qty_mismatch | 1 |

### Holdout Failures (22)

| id | message | expected | got |
| --- | --- | --- | --- |
| UH007 | बस्ती के लिए ३६ क्विंटल यूरिया की सख्त जरूरत है, गाड़ी आज लोड करवानी है। | buy [urea/-/80/basti] | listing [urea/-/80/basti] |
| UH012 | Urgent requirement in Agra: 2 ton DAP, 2.25 ton Urea, and 15 quintal MOP for immediate pickup. | buy [dap/-/40/agra; urea/-/50/agra; mop/-/30/agra] | unknown [dap/-/40/agra; urea/-/50/agra; mop/-/30/agra] |
| UH014 | Vanarasi godam me stock utra h: dedh sau bory deap 1.4k pe, dhai sau katte yuria 275 aur 60 bag potaash 1690 me | listing [dap/1400/150/varanasi; urea/275/250/varanasi; mop/1690/60/varanasi] | listing [dap/1400/150/varanasi; urea/250/275/varanasi; mop/1690/60/varanasi] |
| UH017 | Azamgarh bhejne ke liye dhai sau bag potaash chahiye, kisi ke paas stock ho to call kare | buy [mop/-/250/-] | unknown [mop/-/250/-] |
| UH018 | मुझे ५० बोरी डीएपी बेचनी भी है और उतनी ही ५० बोरी खरीदनी भी है एक साथ। | unknown [no-items] | listing [dap/-/50/-] |
| UH021 | Revise Kushinagar MOP listing to 65 bags at Rs 3460 per quintal. | update [mop/1730/65/kushinagar] | listing [mop/1730/65/kushinagar] |
| UH022 | देवरिया में ७५ बोरी एसएसपी और ४५ बोरी एनपीके खरीदना है, डिलीवरी मंडी गेट पर। | buy [ssp/-/75/deoria; npk/-/45/deoria] | unknown [ssp/-/75/deoria; npk/-/45/deoria] |
| UH025 | Don't book anything right now—just checking the current wholesale quote for Urea in Kanpur. | price_check [urea/-/-/kanpur] | unknown [urea/-/-/kanpur] |
| UH027 | Please pause my SSP listing for now, holding stock till next week. | remove [ssp/-/-/-] | listing [ssp/-/-/-] |
| UH031 | Hardoi ke liye SSP lena hai, abhi sirf gadi ka hisab lagana hai kitna maal milega | buy [ssp/-/-/hardoi] | unknown [ssp/-/-/hardoi] |
| UH033 | गाजीपुर में ४.५ टन यूरिया बेचने के लिए तैयार है, सही खरीदार भाव पूछ लें। | listing [urea/-/100/ghazipur] | price_check [urea/-/100/ghazipur] |
| UH035 | मिर्जापुर का एसएसपी रेट ४५५ रुपये और माल ३०० बोरी कर दीजिए। | update [ssp/455/300/mirzapur] | listing [ssp/455/300/mirzapur] |
| UH037 | १३५० किलो यूरिया खरीदनी है, बिल पक्का चाहिए। | buy [urea/-/30/-] | unknown [urea/-/30/-] |
| UH038 | Aaj ke sabhi maal ke add band karo, gadi kharab ho gayi | remove [-/-/-/-] | remove [no-items] |
| UH044 | Jaunpur me NPK 1460 per bag me nikalna hai, jitni bori chahiye le lo | listing [npk/1460/-/jaunpur] | unknown [npk/1460/-/jaunpur] |
| UH046 | Firozabad side pachas qtls DAP uthani hai aaj sham, rate whatsapp karo | buy [dap/-/100/firozabad] | listing [dap/-/100/firozabad] |
| UH047 | रायबरेली का पोटाश लॉट कैंसिल कर दीजिए, पार्टी ने लोकल उठा लिया। | remove [mop/-/-/raebareli] | unknown [mop/-/-/raebareli] |
| UH053 | Any update on today's fertilizer prices across Ayodhya dealers? | price_check [-/-/-/ayodhya] | update [-/-/-/ayodhya] |
| UH057 | Yuria ka bacha hua maal ab sirf 45 katte hai, wahi dikhao | update [urea/-/45/-] | update [urea/-/-/-] |
| UH058 | Procuring 3000 kg NPK for a cooperative society in Banda. | buy [npk/-/60/-] | unknown [npk/-/60/-] |
| UH059 | Negative, hold off on this request for now. | no [no-items] | unknown [no-items] |
| UH060 | I am selling 80 bags of Urea and buying the exact same 80 bags of Urea at the same time in Unnao. | unknown [no-items] | listing [urea/-/80/unnao; urea/-/80/unnao] |

### Fresh Holdout Similarity Check vs. Prior Datasets

- **Messages Checked:** 60
- **Exact Duplicates:** 0 (none)
- **Similarity < 75%:** 59/60
- **Similarity 75%–79.9%:** 1 ([('UH011', 75.7)])
- **Similarity >= 80%:** 0 (none)
- **Mean / Max Nearest-Neighbor Ratio:** 52.1% / 75.7%

### Vendor Identity Resolution & Authorization Evaluation

- **Accuracy:** 100.0% (11/11)

| ID | Case | Actor ID | Action | Expected | Got | Result |
| --- | --- | --- | --- | --- | --- | --- |
| V01 | valid_vendor | `v_a` | listing | valid_duplicate_name | valid_duplicate_name | PASS |
| V02 | valid_both_role | `v_both` | listing | valid | valid | PASS |
| V03 | missing_vendor_id | `(empty)` | listing | missing_vendor | missing_vendor | PASS |
| V04 | unknown_vendor_id | `v_ghost` | listing | unknown_vendor | unknown_vendor | PASS |
| V05 | incorrect_claimed_name | `v_a` | listing | incorrect_vendor | incorrect_vendor | PASS |
| V06 | duplicate_display_name_isolated_by_id | `v_a_dup` | listing | valid_duplicate_name | valid_duplicate_name | PASS |
| V07 | unauthorized_buyer_update | `b_only` | update | unauthorized_role | unauthorized_role | PASS |
| V08 | unauthorized_buyer_remove | `b_only` | remove | unauthorized_role | unauthorized_role | PASS |
| V09 | cross_vendor_stock_tamper | `v_a_dup` | update | unauthorized_owner | unauthorized_owner | PASS |
| V10 | cross_vendor_remove_tamper | `v_both` | remove | unauthorized_owner | unauthorized_owner | PASS |
| V11 | valid_owner_update | `v_a` | update | valid_duplicate_name | valid_duplicate_name | PASS |
