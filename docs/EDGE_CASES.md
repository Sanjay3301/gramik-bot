# Master Edge-Case Register

| id | phase | description | test name | status |
| --- | --- | --- | --- | --- |
| E0.1 | 0 | Malformed JSON or missing required key raises error naming file and key | `tests/test_config.py::test_malformed_json_raises_with_filename`, `tests/test_config.py::test_missing_required_key_raises_with_file_and_key` | DONE |
| E0.2 | 0 | Two products or districts share an alias -> validation error at load | `tests/test_config.py::test_duplicate_alias_within_products_raises`, `tests/test_config.py::test_duplicate_alias_between_product_and_location_raises` | DONE |
| E0.3 | 0 | Alias with uppercase or stray spaces is normalized at load | `tests/test_config.py::test_aliases_normalized_at_load` | DONE |
| E0.4 | 0 | District referencing nonexistent cluster raises validation error | `tests/test_config.py::test_district_unknown_cluster_raises` | DONE |
| E0.5 | 0 | DB schema created twice is a safe no-op with no data loss | `tests/test_db.py::test_init_db_idempotent_preserves_data` | DONE |
| E0.6 | 0 | Inserting two active listings for same vendor+product is rejected by DB | `tests/test_db.py::test_duplicate_active_listing_rejected_but_relist_after_remove_allowed` | DONE |
| E0.7 | 0 | Price <= 0 or negative stock is rejected by DB | `tests/test_db.py::test_price_zero_and_negative_stock_rejected` | DONE |
| E1.1 | 1 | Thousand separators and currency symbols ("1,350", "₹1350", "Rs.1350", "1350/-") -> 1350 | `tests/test_textnorm.py::test_thousand_separators_and_currency_symbols` | DONE |
| E1.2 | 1 | Devanagari digits ("१३५०") and mixed scripts normalize to ASCII digits | `tests/test_textnorm.py::test_devanagari_digits_standalone`, `tests/test_textnorm.py::test_devanagari_mixed_with_latin` | DONE |
| E1.3 | 1 | Hindi number words ("dedh sau", "dhai sau", "sawa sau", etc.) convert to digits | `tests/test_textnorm.py::test_hindi_number_words` | DONE |
| E1.4 | 1 | k-suffix and sau/hazaar decimals ("1.2k", "13.5 sau", "1.5 hazaar") expand cleanly | `tests/test_textnorm.py::test_k_suffix_and_sau_hazaar_decimals`, `tests/test_textnorm.py::test_k_suffix_does_not_corrupt_kg` | DONE |
| E1.5 | 1 | Ranges ("200-250") and approximations ("lagbhag 200", "around 200") take lower bound + "approximate" note | `tests/test_textnorm.py::test_range_takes_lower_bound_and_adds_approximate_note`, `tests/test_textnorm.py::test_approximation_words_add_approximate_note` | DONE |
| E1.6 | 1 | Repeated characters and shouting ("DAAAP 1350!!!", "URIYA") collapse safely | `tests/test_textnorm.py::test_shouting_and_repeated_chars`, `tests/test_textnorm.py::test_double_letters_preserved` | DONE |
| E1.7 | 1 | Emoji, punctuation, and line breaks around numbers are cleaned cleanly | `tests/test_textnorm.py::test_emoji_punctuation_and_line_breaks` | DONE |
| E1.8 | 1 | Empty, whitespace-only, or emoji-only input returns empty neutral result without crashing | `tests/test_textnorm.py::test_empty_whitespace_and_emoji_only_no_crash` | DONE |
| E1.9 | 1 | Very long message (>1000 chars) is processed without crashing | `tests/test_textnorm.py::test_very_long_message_no_crash` | DONE |
| E1.10 | 1 | Number words inside other words ("dosa", "sauda") or verb auxiliaries ("hata do") remain unchanged | `tests/test_textnorm.py::test_number_words_inside_other_words_or_verbs_unchanged` | DONE |
| E1.11 | 1 | Mixed scripts in one word separate at script boundaries | `tests/test_textnorm.py::test_mixed_scripts_in_one_word` | DONE |
| E2.1 | 2 | Per-kg price ("27 kg ke hisab se", "6/kg") multiplies by pack_kg | `tests/test_extractors.py::test_per_kg_prices_converted_to_per_bag` | DONE |
| E2.2 | 2 | Explicit per-bag price ("1350 per bag") stays 1350 | `tests/test_extractors.py::test_per_bag_explicit_stays_unchanged` | DONE |
| E2.3 | 2 | Unmarked price and qty ("DAP 1350 200" / "DAP 200 1350") disambiguated order-independently | `tests/test_extractors.py::test_unmarked_numbers_order_independent` | DONE |
| E2.4 | 2 | Out-of-range price ("DAP 135", "DAP 13500") marked unclear (None), not silently accepted | `tests/test_extractors.py::test_out_of_range_price_marked_unclear_not_accepted` | DONE |
| E2.5 | 2 | Quantity units (quintal, ton, kg, bori, katta) convert to whole bags | `tests/test_extractors.py::test_quantity_unit_conversions` | DONE |
| E2.6 | 2 | Unmarked quantity near buy word ("urea 250 chahiye") assumes bags with note | `tests/test_extractors.py::test_quantity_without_unit_near_buy_word` | DONE |
| E2.7 | 2 | Typos ("Brabanki", "Lucnow", "yuria", "diap", "potas", "dap khaad") match cleanly | `tests/test_extractors.py::test_product_typos_and_devanagari`, `tests/test_extractors.py::test_location_typos_abbreviations_and_devanagari` | DONE |
| E2.8 | 2 | Devanagari product and place names ("यूरिया", "बाराबंकी") match cleanly | `tests/test_extractors.py::test_product_typos_and_devanagari`, `tests/test_extractors.py::test_location_typos_abbreviations_and_devanagari` | DONE |
| E2.9 | 2 | Unknown product ("bhusa", "zinc") returns no product and flags unknown_product | `tests/test_extractors.py::test_unknown_product_flagged` | DONE |
| E2.10 | 2 | Unknown district ("Mumbai", "Dilli") rejected, not mapped to random district | `tests/test_extractors.py::test_unknown_district_rejected` | DONE |
| E2.11 | 2 | Ordinary words ("mai", "hai", "mein") do not false fuzzy-match | `tests/test_extractors.py::test_ordinary_words_do_not_false_fuzzy_match` | DONE |
| E2.12 | 2 | Two districts in one message keep first and record note | `tests/test_extractors.py::test_two_districts_keeps_first_and_notes` | DONE |
| E2.13 | 2 | Quantity zero or negative ("0 bag", "-50 bag") rejected as invalid | `tests/test_extractors.py::test_zero_negative_and_absurd_qty_invalid` | DONE |
| E2.14 | 2 | Fractional bags ("2.5 bag") rounded down with note | `tests/test_extractors.py::test_fractional_bags_rounded_down_with_note` | DONE |
| E2.15 | 2 | Price and qty written together ("1350x200", "1350*200") split cleanly | `tests/test_extractors.py::test_price_and_qty_joined_by_multiplier_symbol` | DONE |
| E2.16 | 2 | Absurdly large quantity ("99999999 bag") rejected as invalid | `tests/test_extractors.py::test_zero_negative_and_absurd_qty_invalid` | DONE |
| E3.1 | 3 | Two products with different numbers share trailing location | `tests/test_parser.py::test_two_products_with_shared_trailing_location` | DONE |
| E3.2 | 3 | Two products sharing one qty/price ("dono 100 bag") marked ambiguous with missing price | `tests/test_parser.py::test_two_products_sharing_one_qty_marked_ambiguous` | DONE |
| E3.3 | 3 | Three products in one message parse into three items | `tests/test_parser.py::test_three_products_in_one_message` | DONE |
| E3.4 | 3 | Trailing location after comma does not become its own segment | `tests/test_parser.py::test_trailing_location_not_separate_segment` | DONE |
| E3.5 | 3 | Listing vs buy tie-breaks and conflicting cues ("chahiye aur hai bhi") | `tests/test_parser.py::test_listing_vs_buy_tie_breaks_and_conflict` | DONE |
| E3.6 | 3 | Price check forms across Hindi, Hinglish, and English | `tests/test_parser.py::test_price_check_intent_forms` | DONE |
| E3.7 | 3 | Remove forms ("hata do", "sab hata do", "band", "khatam", "sold out") | `tests/test_parser.py::test_remove_intent_forms` | DONE |
| E3.8 | 3 | Bare "nahi" -> no vs "DAP nahi hai" -> remove | `tests/test_parser.py::test_nahi_vs_nahi_hai` | DONE |
| E3.9 | 3 | Update forms ("ab 1340 kar do", "stock 150 ho gaya", "naya rate DAP 1340") | `tests/test_parser.py::test_update_intent_forms` | DONE |
| E3.10 | 3 | Yes/no variants ("haan", "ha", "ji sahi hai", "ok", "नहीं", "galat hai") | `tests/test_parser.py::test_yes_no_variants` | DONE |
| E3.11 | 3 | Greetings, noise, emoji, and empty strings return unknown safely | `tests/test_parser.py::test_greetings_noise_and_irrelevant_no_crash` | DONE |
| E3.12 | 3 | Irrelevant or abusive text returns unknown without crashing | `tests/test_parser.py::test_greetings_noise_and_irrelevant_no_crash` | DONE |
| E3.13 | 3 | Language detection (hi / hinglish / en / mixed majority) | `tests/test_parser.py::test_language_detection_hi_hinglish_en_and_mixed` | DONE |
| E3.14 | 3 | Very short messages ("DAP", "250") return low confidence | `tests/test_parser.py::test_very_short_messages` | DONE |
| E3.15 | 3 | All-caps and noisy listing messages parse accurately | `tests/test_parser.py::test_all_caps_and_noisy_listing` | DONE |
| E3.16 | 3 | Buy message with price limit ("1350 tak") records max_price note | `tests/test_parser.py::test_buy_with_max_price_limit` | DONE |
| E4.1 | 4 | Labels written before running parser and never edited to match parser | Process verified (`test_messages.csv` & `edge_messages.csv` unchanged after baseline eval; rules fixed instead) | DONE |
| E4.2 | 4 | Two-product rows scored per item, order-independent | `tests/test_edge_regression.py::test_order_independent_two_product_scoring` | DONE |
| E4.3 | 4 | Fields not applicable to an intent are excluded from denominator | `tests/test_edge_regression.py::test_eval_self_test_five_row_fixture` | DONE |
| E4.4 | 4 | UTF-8 CSV with quotes, commas, and Devanagari loads cleanly | `tests/test_edge_regression.py::test_csv_loader_handles_quotes_commas_and_devanagari` | DONE |
| E4.5 | 4 | Division by zero when a field has no labeled rows reports "n/a" | `tests/test_edge_regression.py::test_eval_handles_zero_denominator_as_na` | DONE |
| E4.6 | 4 | Duplicate message IDs fail loudly | `tests/test_edge_regression.py::test_eval_fails_loudly_on_duplicate_ids` | DONE |
| E5.1 | 5 | Second post for same vendor+product updates in place, keeping created_at | `tests/test_board.py::test_create_confirm_and_second_post_updates_in_place` | DONE |
| E5.2 | 5 | Partial update of price only or stock only preserves the other field | `tests/test_board.py::test_partial_updates_preserve_other_field` | DONE |
| E5.3 | 5 | Update with no existing listing treated as a new listing (or errors if incomplete) | `tests/test_board.py::test_update_without_existing_listing_creates_new_listing`, `tests/test_board.py::test_update_partial_without_existing_listing_fails_clearly` | DONE |
| E5.4 | 5 | Remove with 2 active products asks which; remove_all removes both | `tests/test_board.py::test_remove_with_multiple_products_and_remove_all` | DONE |
| E5.5 | 5 | Remove nonexistent listing is a safe no-op | `tests/test_board.py::test_remove_single_or_nonexistent_listing` | DONE |
| E5.6 | 5 | Unconfirmed pending expires after 10 minutes and never appears on board | `tests/test_board.py::test_pending_expires_after_10_minutes_and_rejects_confirm` | DONE |
| E5.7 | 5 | Confirm after pending expiry is rejected clearly | `tests/test_board.py::test_pending_expires_after_10_minutes_and_rejects_confirm` | DONE |
| E5.8 | 5 | Active listing expires at 72h (inclusive); reminder at 48h (inclusive) | `tests/test_board.py::test_expiry_72h_and_reminder_48h_boundaries` | DONE |
| E5.9 | 5 | Stock reaching 0 becomes sold_out; only explicit vendor update reactivates | `tests/test_board.py::test_exact_stock_buy_sets_sold_out_and_only_vendor_update_reactivates` | DONE |
| E5.10 | 5 | Buyer order equal to full stock succeeds and leaves 0 | `tests/test_board.py::test_exact_stock_buy_sets_sold_out_and_only_vendor_update_reactivates` | DONE |
| E5.11 | 5 | Two buyers racing for last bags -> one succeeds, one fails, stock non-negative | `tests/test_board.py::test_two_buyers_race_for_last_bags` | DONE |
| E5.12 | 5 | Reservation expires after 10 minutes and releases stock | `tests/test_board.py::test_reservation_hold_hides_stock_and_releases_after_10m` | DONE |
| E5.13 | 5 | Reserved bags excluded from available stock shown to others | `tests/test_board.py::test_reservation_hold_hides_stock_and_releases_after_10m` | DONE |
| E5.14 | 5 | Deal on removed/expired listing fails safely and signals rematch | `tests/test_board.py::test_listing_removed_between_reserve_and_confirm_fails_safely` | DONE |
| E5.15 | 5 | Outlier detection (>20% median, boundary, <3 peers + nearest cluster) | `tests/test_board.py::test_outlier_detection_against_cluster_median`, `tests/test_board.py::test_outlier_with_fewer_than_3_peers_and_nearest_cluster` | DONE |
| E5.16 | 5 | Vendor's own listing excluded from outlier median | `tests/test_board.py::test_outlier_excludes_vendors_own_listing` | DONE |
| E5.17 | 5 | Vendor district not in any cluster rejected clearly | `tests/test_board.py::test_unknown_district_rejected` | DONE |
| E5.18 | 5 | Price <= 0 or huge / negative stock rejected before DB | `tests/test_board.py::test_invalid_price_or_stock_rejected_before_db` | DONE |
| E5.19 | 5 | Dual vendor/buyer excludes own listings and blocks self-purchase | `tests/test_board.py::test_buyer_own_listing_excluded_and_self_deal_blocked` | DONE |
| E5.20 | 5 | All time logic accepts explicit `now` parameter for deterministic tests | `tests/test_board.py::test_expiry_72h_and_reminder_48h_boundaries` | DONE |
| E5.21 | 5 | Duplicate confirm_listing call is idempotent | `tests/test_board.py::test_confirm_listing_idempotent` | DONE |
| E5.22 | 5 | Every state change writes an events row | `tests/test_board.py::test_events_table_records_every_state_change` | DONE |
| E6.1 | 6 | Only one vendor has product -> 1 option, no padding | `tests/test_matcher.py::test_only_one_vendor_no_padding` | DONE |
| E6.2 | 6 | 3+ candidates capped at top 3 only | `tests/test_matcher.py::test_exactly_3_and_more_than_3_capped_at_top_3` | DONE |
| E6.3 | 6 | No single vendor covers qty, combined stock does -> split plan | `tests/test_matcher.py::test_brief_table_dap_250_split_plan` | DONE |
| E6.4 | 6 | Split uses up to 3 vendors and never exceeds 3 | `tests/test_matcher.py::test_split_uses_three_vendors_and_never_exceeds_three` | DONE |
| E6.5 | 6 | Combined cluster stock still short -> partial cover with shortfall + nearest cluster | `tests/test_matcher.py::test_brief_table_dap_300_partial_cover` | DONE |
| E6.6 | 6 | Empty cluster points to best option from nearest cluster | `tests/test_matcher.py::test_empty_cluster_falls_back_to_nearest_then_next_nearest` | DONE |
| E6.7 | 6 | Nearest cluster empty -> tries next nearest; all empty -> no_stock | `tests/test_matcher.py::test_empty_cluster_falls_back_to_nearest_then_next_nearest`, `tests/test_matcher.py::test_all_clusters_empty_returns_no_stock` | DONE |
| E6.8 | 6 | Requested quantity <= 0 rejected before matching | `tests/test_matcher.py::test_zero_or_negative_qty_rejected_before_matching` | DONE |
| E6.9 | 6 | Equal price and distance break deterministically (earliest listing first) | `tests/test_matcher.py::test_deterministic_tie_breaking_earliest_first` | DONE |
| E6.10 | 6 | Cheaper distant vs dearer local decided by 50/30/20 weights with matching reason | `tests/test_matcher.py::test_price_vs_distance_tradeoff_and_reason_tags` | DONE |
| E6.11 | 6 | Low-stock cheapest vendor excluded from top_matches, used in split_plan | `tests/test_matcher.py::test_brief_table_urea_250_single_vendor_beats_insufficient_cheaper` | DONE |
| E6.12 | 6 | Unknown buyer location falls back to profile district or returns need_location | `tests/test_matcher.py::test_unknown_buyer_location_uses_profile_or_asks` | DONE |
| E6.13 | 6 | Buyer's own listing excluded from results | `tests/test_matcher.py::test_buyer_own_listing_excluded_from_matches` | DONE |
| E6.14 | 6 | Reserved stock excluded from availability | `tests/test_matcher.py::test_reserved_pending_removed_expired_sold_out_excluded` | DONE |
| E6.15 | 6 | Unconfirmed pending/outlier listings never appear in matches | `tests/test_matcher.py::test_reserved_pending_removed_expired_sold_out_excluded` | DONE |
| E6.16 | 6 | Expired, removed, or sold_out listings never appear in matches | `tests/test_matcher.py::test_reserved_pending_removed_expired_sold_out_excluded` | DONE |
| E6.17 | 6 | Max price filter drops dearer options and notes when all dropped | `tests/test_matcher.py::test_max_price_filter_drops_dearer_options_and_notes_when_all_dropped` | DONE |
| E6.18 | 6 | Sold-out picked option triggers rematch returning remaining options | `tests/test_matcher.py::test_sold_out_rematch_returns_next_available_option` | DONE |
| E7.1 | 7 | Bare haan/nahi with nothing pending -> nothing_pending reply | `tests/test_chat_flows.py::test_bare_haan_nothing_pending_and_expired_confirm` | DONE |
| E7.2 | 7 | haan after 10-minute pending expiry -> confirm_expired reply | `tests/test_chat_flows.py::test_bare_haan_nothing_pending_and_expired_confirm` | DONE |
| E7.3 | 7 | User ignores read-back with new listing -> replaces draft with note | `tests/test_chat_flows.py::test_ignore_readback_with_new_listing_replaces_draft` | DONE |
| E7.4 | 7 | Nahi -> asks what to fix, accepts 'price 1340', re-reads back | `tests/test_chat_flows.py::test_listing_nahi_correction_flow` | DONE |
| E7.5 | 7 | Missing field asks once; retries once on non-numeric then cancels | `tests/test_chat_flows.py::test_missing_price_and_two_missing_fields_asked_one_at_a_time`, `tests/test_chat_flows.py::test_missing_field_cancels_after_second_non_numeric` | DONE |
| E7.6 | 7 | Two missing fields asked one at a time, never together | `tests/test_chat_flows.py::test_missing_price_and_two_missing_fields_asked_one_at_a_time` | DONE |
| E7.7 | 7 | Two-product message with one unknown product proceeds with known + asks | `tests/test_chat_flows.py::test_two_product_with_one_unknown_product_proceeds_with_known` | DONE |
| E7.8 | 7 | Outlier asks pakka?; Haan keeps it, Nahi asks for new price | `tests/test_chat_flows.py::test_outlier_listing_rejected_then_corrected_and_accepted`, `tests/test_chat_flows.py::test_outlier_haan_keeps_flagged_listing` | DONE |
| E7.9 | 7 | Update with no product applies to sole listing or asks which | `tests/test_chat_flows.py::test_update_price_only_merges_and_preserves_stock` | DONE |
| E7.10 | 7 | Remove with no active listing returns friendly reply | `tests/test_chat_flows.py::test_remove_with_no_active_listing_friendly` | DONE |
| E7.11 | 7 | Invalid buy pick ('5') repeats options | `tests/test_chat_flows.py::test_invalid_pick_repeats_and_stale_pick_rematches` | DONE |
| E7.12 | 7 | Pick after >10 minutes re-runs match | `tests/test_chat_flows.py::test_invalid_pick_repeats_and_stale_pick_rematches` | DONE |
| E7.13 | 7 | Pick when stock changed triggers sold_out_rematch | `tests/test_chat_flows.py::test_pick_after_stock_changed_rematches` | DONE |
| E7.14 | 7 | New buy request replaces pending pick | `tests/test_chat_flows.py::test_ignore_readback_with_new_listing_replaces_draft` | DONE |
| E7.15 | 7 | Dual vendor/buyer role decided by message intent | `tests/test_chat_flows.py::test_language_switching_unknown_user_and_price_check` | DONE |
| E7.16 | 7 | Duplicate msg_id ignored with no double deal/reply | `tests/test_chat_flows.py::test_duplicate_msg_id_ignored_and_no_double_deal` | DONE |
| E7.17 | 7 | Language switches mid-chat on explicit Devanagari/English cues | `tests/test_chat_flows.py::test_language_switching_unknown_user_and_price_check` | DONE |
| E7.18 | 7 | Unknown user auto-creates minimal profile and handles flow | `tests/test_chat_flows.py::test_language_switching_unknown_user_and_price_check` | DONE |
| E7.19 | 7 | Rate limit (>20 msgs/min) returns rate_limited reply | `tests/test_chat_flows.py::test_rate_limiting_25_messages_in_one_minute` | DONE |
| E7.20 | 7 | Unrecognized message returns short help with example | `tests/test_chat_flows.py::test_language_switching_unknown_user_and_price_check` | DONE |
| E7.21 | 7 | Unsupported product returns unknown_product listing supported ones | `tests/test_chat_flows.py::test_language_switching_unknown_user_and_price_check` | DONE |
| E7.22 | 7 | Nearest-cluster fallback excludes buyer's own listing | `tests/test_chat_flows.py::test_buy_in_empty_cluster_names_nearest_cluster` | DONE |
| E7.23 | 7 | Every template in every language renders in <= 3 lines | `tests/test_chat_flows.py::test_every_template_renders_within_3_lines` | DONE |
| E7.24 | 7 | Outbound deal notices and reminders queue for offline vendors | `tests/test_chat_flows.py::test_buy_single_option_pick_confirms_deal_and_notifies_vendor`, `tests/test_chat_flows.py::test_48h_reminder_queued_for_offline_vendor` | DONE |
| E8.1 | 8 | Switching users keeps each user's history separate | `tests/test_edge_regression.py::test_phase8_demo_smoke_script_and_cli_flows` | DONE |
| E8.2 | 8 | Reruns/duplicate submissions guarded by unique message IDs | `tests/test_edge_regression.py::test_phase8_demo_smoke_script_and_cli_flows` | DONE |
| E8.3 | 8 | Empty input is ignored | `tests/test_edge_regression.py::test_phase8_demo_smoke_script_and_cli_flows` | DONE |
| E8.4 | 8 | Simulated-time jump triggers expiry and 48h reminders | `tests/test_edge_regression.py::test_phase8_demo_smoke_script_and_cli_flows` | DONE |
| E8.5 | 8 | Reset restores seed data, sessions, and processed_messages cleanly | `tests/test_edge_regression.py::test_phase8_demo_smoke_script_and_cli_flows` | DONE |
| E8.6 | 8 | Board updates after every message and shows flagged listings visibly | `tests/test_edge_regression.py::test_phase8_demo_smoke_script_and_cli_flows` | DONE |
| E8.7 | 8 | Locked or missing DB handled gracefully without crashing UI/CLI | `tests/test_edge_regression.py::test_phase8_demo_smoke_script_and_cli_flows` | DONE |
| E8.8 | 8 | CLI handles Ctrl-C, unknown commands, and Devanagari UTF-8 input | `tests/test_edge_regression.py::test_phase8_demo_smoke_script_and_cli_flows` | DONE |
| E8.9 | 8 | Queued notice for offline user is stored and shown when selected | `tests/test_edge_regression.py::test_phase8_demo_smoke_script_and_cli_flows` | DONE |
| E9.1 | 9 | Fewer than 3 peer listings -> no price suggestion | `tests/test_chat_flows.py::test_price_suggestion_rules_and_privacy` | DONE |
| E9.2 | 9 | Vendor's own old listing is excluded from suggestion median | `tests/test_chat_flows.py::test_price_suggestion_rules_and_privacy` | DONE |
| E9.3 | 9 | Suggestion leaks no vendor names or exact peer prices (median only) | `tests/test_chat_flows.py::test_price_suggestion_rules_and_privacy` | DONE |
| E9.4 | 9 | Suggestion never overrides an outlier flag | `tests/test_chat_flows.py::test_price_suggestion_rules_and_privacy` | DONE |
| E10.1 | 10 | Fresh clone setup steps in README work end-to-end | Verified via clean `.venv` install, `seed_demo.py`, `run_eval.py`, and `pytest -q` | DONE |
| E10.2 | 10 | Missing DB file and parent directories created automatically at first run | `tests/test_edge_regression.py::test_auto_create_missing_db_and_utf8_devanagari` | DONE |
| E10.3 | 10 | Cross-platform Path handling and UTF-8 Devanagari input/output | `tests/test_edge_regression.py::test_auto_create_missing_db_and_utf8_devanagari` | DONE |
| E10.4 | 10 | Full test suite runs in under 60 seconds with zero network calls | `pytest -q` (< 6s offline) | DONE |
| E10.5 | 10 | Fuzz test uses a fixed, printed random seed (20260601) for reproducibility | `tests/test_edge_regression.py::test_fuzz_200_random_messages_safe_invariants` | DONE |
