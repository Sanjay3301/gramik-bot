"""Unit tests for segment splitting, intent scoring, language detection, and parse_message (Phase 3)."""

from __future__ import annotations

import pytest

from gramik.config import load_config
from gramik.lang import detect_language
from gramik.parser import parse_message

CFG = load_config()


@pytest.mark.parametrize(
    ("msg", "expected_lang"),
    [
        ("यूरिया 250 बैग चाहिए लखनऊ", "hi"),
        ("डीएपी 1350 में 200 बोरी है बाराबंकी", "hi"),
        ("DAP 1350 me 200 bag hai, Barabanki", "hinglish"),
        ("urea 250 bag chahiye Lucknow", "hinglish"),
        ("Need 250 bags Urea in Lucknow", "en"),
        ("Selling 200 bags DAP at 1350 in Barabanki", "en"),
        ("what is DAP price in Lucknow", "en"),
        ("DAP 1350 में 200 bag है, Barabanki", "hi"),
        ("DAP 1350 me 200 bag hai और Barabanki", "hinglish"),
        ("Need 200 bags DAP in लखनऊ", "en"),
        ("DAP 200 bags need in Lucknow", "en"),
    ],
)
def test_language_detection_hi_hinglish_en_and_mixed(msg: str, expected_lang: str) -> None:
    """E3.13: Language detection distinguishes Devanagari Hindi, Hinglish, English, and majority mixed."""
    assert detect_language(msg) == expected_lang


@pytest.mark.parametrize(
    "msg",
    [
        "DAP 1350 me 200 bag hai, Barabanki",
        "यूरिया 270 में 500 बोरी उपलब्ध है सीतापुर",
        "Selling 100 bags MOP at 1200 in Kanpur",
        "SSP 440 me 80 bori rakha hai Unnao",
        "NPK 1420 available 60 bags in Varanasi",
    ],
)
def test_listing_intent_across_languages(msg: str) -> None:
    """Listing intent parses accurately across Hindi, Hinglish, and English."""
    res = parse_message(msg, CFG)
    assert res.intent == "listing"
    assert len(res.items) == 1
    assert res.items[0].product is not None
    assert res.items[0].price_per_bag is not None
    assert res.items[0].qty_bags is not None


@pytest.mark.parametrize(
    "msg",
    [
        "urea 250 bag chahiye Lucknow",
        "200 bag DAP chiye",
        "यूरिया 250 बैग चाहिए लखनऊ",
        "Need 100 bags DAP in Barabanki",
        "MOP 50 bori lena hai Kanpur",
        "Want to buy 80 bags SSP in Agra",
    ],
)
def test_buy_intent_across_languages(msg: str) -> None:
    """Buy intent parses accurately across Hindi, Hinglish, and English."""
    res = parse_message(msg, CFG)
    assert res.intent == "buy"
    assert len(res.items) == 1
    assert res.items[0].product is not None
    assert res.items[0].qty_bags is not None


@pytest.mark.parametrize(
    ("msg", "expected_prod", "expected_price", "expected_qty"),
    [
        ("ab 1340 kar do", None, 1340, None),
        ("DAP ab 1340", "dap", 1340, None),
        ("stock 150 ho gaya", None, None, 150),
        ("naya rate DAP 1340", "dap", 1340, None),
        ("update Urea price to 275", "urea", 275, None),
        ("यूरिया अब 280 कर दो", "urea", 280, None),
    ],
)
def test_update_intent_forms(
    msg: str, expected_prod: str | None, expected_price: int | None, expected_qty: int | None
) -> None:
    """E3.9: Update forms resolve to update intent across languages and partial fields."""
    res = parse_message(msg, CFG)
    assert res.intent == "update"
    if expected_prod is not None:
        assert res.items[0].product == expected_prod
    else:
        assert "product" in res.missing
    if expected_price is not None:
        assert res.items[0].price_per_bag == expected_price
    if expected_qty is not None:
        assert res.items[0].qty_bags == expected_qty


@pytest.mark.parametrize(
    "msg",
    [
        "DAP hata do",
        "sab hata do",
        "urea band",
        "stock khatam",
        "sold out",
        "DAP nahi hai",
        "यूरिया हटा दो",
        "remove MOP",
    ],
)
def test_remove_intent_forms(msg: str) -> None:
    """E3.7 & E3.8: Remove forms across languages resolve to remove intent."""
    res = parse_message(msg, CFG)
    assert res.intent == "remove"
    if "sab" in msg:
        assert "remove_all" in res.notes
        assert res.missing == []


@pytest.mark.parametrize(
    "msg",
    [
        "DAP rate kya hai?",
        "urea bhav?",
        "what is DAP price in Lucknow",
        "यूरिया का भाव क्या है?",
        "MOP price?",
        "kitne ka hai SSP",
    ],
)
def test_price_check_intent_forms(msg: str) -> None:
    """E3.6: Price check questions across languages resolve to price_check."""
    res = parse_message(msg, CFG)
    assert res.intent == "price_check"
    assert res.items[0].product is not None


def test_two_products_with_shared_trailing_location() -> None:
    """E3.1 & E3.4: Two products split cleanly and share trailing location without extra segment."""
    res = parse_message("DAP 1350 me 200 bag aur urea 265 me 150 bag, Lucknow", CFG)
    assert res.intent == "listing"
    assert len(res.items) == 2
    assert res.items[0].product == "dap"
    assert res.items[0].price_per_bag == 1350
    assert res.items[0].qty_bags == 200
    assert res.items[0].location == "lucknow"
    assert res.items[1].product == "urea"
    assert res.items[1].price_per_bag == 265
    assert res.items[1].qty_bags == 150
    assert res.items[1].location == "lucknow"
    assert res.confidence == "high"


def test_two_products_sharing_one_qty_marked_ambiguous() -> None:
    """E3.2: 'DAP aur urea dono 100 bag' goes to missing price with low confidence."""
    res = parse_message("DAP aur urea dono 100 bag", CFG)
    assert len(res.items) == 2
    assert "price" in res.missing
    assert res.confidence == "low"
    assert "ambiguous_shared_fields" in res.notes


def test_three_products_in_one_message() -> None:
    """E3.3: Three products in one message produce three parsed items sharing location."""
    res = parse_message(
        "DAP 1350 me 200 bag, urea 270 me 100 bag aur NPK 1450 me 50 bag hai Lucknow.",
        CFG,
    )
    assert res.intent == "listing"
    assert [it.product for it in res.items] == ["dap", "urea", "npk"]
    assert [it.price_per_bag for it in res.items] == [1350, 270, 1450]
    assert [it.qty_bags for it in res.items] == [200, 100, 50]
    assert all(it.location == "lucknow" for it in res.items)


def test_four_products_in_one_message() -> None:
    """Phase 5: Four products in one message keep separate prices, quantities, and shared district."""
    res = parse_message(
        "DAP 1350 me 100 bag, urea 270 me 200 bag, MOP 1200 me 60 bag aur SSP 440 me 80 bag, Kanpur",
        CFG,
    )
    assert res.intent == "listing"
    assert [it.product for it in res.items] == ["dap", "urea", "mop", "ssp"]
    assert [it.price_per_bag for it in res.items] == [1350, 270, 1200, 440]
    assert [it.qty_bags for it in res.items] == [100, 200, 60, 80]
    assert all(it.location == "kanpur" for it in res.items)


def test_trailing_location_not_separate_segment() -> None:
    """E3.4: Trailing location after a comma stays part of the item, not a second item."""
    res = parse_message("DAP 1350 me 200 bag hai, Barabanki", CFG)
    assert len(res.items) == 1
    assert res.items[0].location == "barabanki"


def test_listing_vs_buy_tie_breaks_and_conflict() -> None:
    """E3.5: Tie-breaks distinguish listing vs buy and flag true conflicts as low confidence."""
    buy_res = parse_message("DAP 1350 mein chahiye", CFG)
    assert buy_res.intent == "buy"

    list_res = parse_message("DAP 1350 mein hai", CFG)
    assert list_res.intent == "listing"

    conflict_res = parse_message("DAP chahiye aur hai bhi", CFG)
    assert conflict_res.intent == "unknown"
    assert conflict_res.confidence == "low"
    assert "ambiguous_intent" in conflict_res.notes


def test_nahi_vs_nahi_hai() -> None:
    """E3.8: Bare 'nahi' is 'no', while 'DAP nahi hai' is 'remove'."""
    assert parse_message("nahi", CFG).intent == "no"
    rem = parse_message("DAP nahi hai", CFG)
    assert rem.intent == "remove"
    assert rem.items[0].product == "dap"


@pytest.mark.parametrize(
    ("msg", "expected"),
    [
        ("haan", "yes"),
        ("ha", "yes"),
        ("ji sahi hai", "yes"),
        ("ok", "yes"),
        ("नहीं", "no"),
        ("galat hai", "no"),
    ],
)
def test_yes_no_variants(msg: str, expected: str) -> None:
    """E3.10: Yes/no confirmations in Hindi, Hinglish, and English resolve accurately."""
    res = parse_message(msg, CFG)
    assert res.intent == expected


@pytest.mark.parametrize(
    "msg",
    ["hello", "namaste", "kya haal", "thanks", "👍", "", "   ", "asdf qwer zxcv!@#"],
)
def test_greetings_noise_and_irrelevant_no_crash(msg: str) -> None:
    """E3.11 & E3.12: Greetings, emoji, empty, and irrelevant text safely return unknown."""
    res = parse_message(msg, CFG)
    assert res.intent == "unknown"
    assert res.confidence == "low"


def test_very_short_messages() -> None:
    """E3.14: Single-token messages stay low confidence without crashing."""
    dap_only = parse_message("DAP", CFG)
    assert dap_only.intent in ("unknown", "price_check")
    assert dap_only.confidence == "low"

    num_only = parse_message("250", CFG)
    assert num_only.intent == "unknown"
    assert num_only.confidence == "low"


def test_all_caps_and_noisy_listing() -> None:
    """E3.15: All-caps shouting and emoji still parse into a complete listing."""
    res = parse_message("DAAAP 1350!!! 200 BAG HAI 🔥 BARABANKI", CFG)
    assert res.intent == "listing"
    assert res.items[0].product == "dap"
    assert res.items[0].price_per_bag == 1350
    assert res.items[0].qty_bags == 200
    assert res.items[0].location == "barabanki"


def test_buy_with_max_price_limit() -> None:
    """E3.16: Buy message with '1350 tak' records max_price note instead of listing price."""
    res = parse_message("DAP 1350 tak 100 bag chahiye", CFG)
    assert res.intent == "buy"
    assert res.items[0].product == "dap"
    assert res.items[0].qty_bags == 100
    assert res.items[0].price_per_bag is None
    assert "max_price:1350" in res.notes


def test_confidence_levels_and_missing() -> None:
    """Confidence is high for full listing, low when missing price, medium when unit assumed."""
    full = parse_message("DAP 1350 me 200 bag hai, Barabanki", CFG)
    assert full.confidence == "high"
    assert full.missing == []

    no_price = parse_message("DAP 200 bag hai, Barabanki", CFG)
    assert no_price.confidence == "low"
    assert no_price.missing == ["price"]

    inferred = parse_message("urea 250 chahiye Lucknow", CFG)
    assert inferred.confidence == "medium"
    assert inferred.missing == []
