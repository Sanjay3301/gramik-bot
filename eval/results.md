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
| Edge Overall | 34 | 100.0% (34/34) | 100.0% (29/29) | 100.0% (20/20) | 100.0% (27/27) | 100.0% (26/26) | 97.1% (33/34) |

### Edge Set Failures (1)

| id | message | expected | got |
| --- | --- | --- | --- |
| E022 | DAP 1350 me 100 bag, urea 270 me 200 bag aur MOP 1200 me 50 bag, Kanpur | listing [dap/1350/100/kanpur; urea/270/200/kanpur] | listing [dap/1350/100/kanpur; urea/270/200/kanpur; mop/1200/50/kanpur] |
