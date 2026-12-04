"""Unit tests for rule-based field extractors and number disambiguation (Phase 2)."""

from __future__ import annotations

import pytest

from gramik.config import load_config
from gramik.parser import (
    disambiguate_numbers,
    find_location,
    find_price,
    find_products,
    find_quantity,
)

CFG = load_config()


def test_brief_example_listing() -> None:
    """Listing extraction with 50kg bag price: 'DAP 1350 me 200 bag hai, Barabanki'."""
    msg = "DAP 1350 me 200 bag hai, Barabanki"
    prods, _ = find_products(msg, CFG)
    loc, _ = find_location(msg, CFG)
    price, qty, _ = disambiguate_numbers(msg, prods[0], CFG)
    assert prods == ["dap"]
    assert loc == "barabanki"
    assert price == 1350
    assert qty == 200


def test_brief_example_buy() -> None:
    """Buy extraction: 'urea 250 bag chahiye Lucknow'."""
    msg = "urea 250 bag chahiye Lucknow"
    prods, _ = find_products(msg, CFG)
    loc, _ = find_location(msg, CFG)
    price, qty, _ = disambiguate_numbers(msg, prods[0], CFG, is_buy=True)
    assert prods == ["urea"]
    assert loc == "lucknow"
    assert price is None
    assert qty == 250


@pytest.mark.parametrize(
    ("msg", "product", "expected_price"),
    [
        ("DAP 27 kg ke hisab se", "dap", 1350),
        ("DAP 27/kg 200 bag", "dap", 1350),
        ("urea 6/kg", "urea", 270),
        ("urea 6 rupay kilo", "urea", 270),
        ("DAP 27 per kg", "dap", 1350),
        ("DAP 2700 per quintal", "dap", 1350),
        ("DAP 2700/qtl", "dap", 1350),
        ("urea 600 per quintal", "urea", 270),
    ],
)
def test_per_kg_prices_converted_to_per_bag(msg: str, product: str, expected_price: int) -> None:
    """E2.1: Per-kg and per-quintal rates convert using product pack_kg (DAP 50kg, Urea 45kg)."""
    price, _ = find_price(msg, product, CFG)
    assert price == expected_price


def test_per_bag_explicit_stays_unchanged() -> None:
    """E2.2: Explicit 'per bag' price is never multiplied."""
    price, _ = find_price("DAP 1350 per bag 100 bag", "dap", CFG)
    assert price == 1350


@pytest.mark.parametrize("msg", ["DAP 1350 200", "DAP 200 1350"])
def test_unmarked_numbers_order_independent(msg: str) -> None:
    """E2.3: Unmarked price and quantity disambiguate identically regardless of order."""
    price, qty, _ = disambiguate_numbers(msg, "dap", CFG)
    assert price == 1350
    assert qty == 200


@pytest.mark.parametrize(
    "msg",
    ["DAP 135", "DAP 13500", "DAP 135 me 200 bag", "DAP 13500 me 200 bag"],
)
def test_out_of_range_price_marked_unclear_not_accepted(msg: str) -> None:
    """E2.4: Prices outside plausible product range return None and add an out-of-range note."""
    price, _, notes = disambiguate_numbers(msg, "dap", CFG)
    assert price is None
    assert any(n.startswith("price_out_of_range:") for n in notes)


@pytest.mark.parametrize(
    ("msg", "product", "expected_qty"),
    [
        ("400 kg DAP", "dap", 8),
        ("450 kg urea", "urea", 10),
        ("50 kg DAP", "dap", 1),
        ("5 quintal DAP", "dap", 10),
        ("0.9 quintal urea", "urea", 2),
        ("1 quintal urea", "urea", 2),
        ("2 ton urea", "urea", 44),
        ("1 ton DAP", "dap", 20),
        ("2000 kg urea", "urea", 44),
        ("200 bori DAP", "dap", 200),
        ("150 katta urea", "urea", 150),
        ("100 बोरी यूरिया", "urea", 100),
    ],
)
def test_quantity_unit_conversions(msg: str, product: str, expected_qty: int) -> None:
    """E2.5: kg, quintal, ton, bori, and katta convert accurately using product pack_kg."""
    qty, _ = find_quantity(msg, product, CFG)
    assert qty == expected_qty


def test_quantity_without_unit_near_buy_word() -> None:
    """E2.6: Unmarked number near a buy keyword assumes bags and logs a note."""
    price, qty, notes = disambiguate_numbers("urea 250 chahiye", "urea", CFG)
    assert price is None
    assert qty == 250
    assert "unit assumed bags" in notes


@pytest.mark.parametrize(
    ("msg", "expected_prod"),
    [
        ("yuria 150", "urea"),
        ("diap 675", "dap"),
        ("potas 600", "mop"),
        ("dap khaad 675", "dap"),
        ("यूरिया 150", "urea"),
        ("डीएपी 675", "dap"),
        ("पोटाश 600", "mop"),
    ],
)
def test_product_typos_and_devanagari(msg: str, expected_prod: str) -> None:
    """E2.7 & E2.8: Product typos (fuzzy) and Devanagari names resolve accurately."""
    prods, _ = find_products(msg, CFG)
    assert prods == [expected_prod]


@pytest.mark.parametrize(
    ("msg", "expected_loc"),
    [
        ("Brabanki", "barabanki"),
        ("Lucnow", "lucknow"),
        ("lko", "lucknow"),
        ("knp", "kanpur"),
        ("bnr", "varanasi"),
        ("बाराबंकी", "barabanki"),
        ("लखनऊ", "lucknow"),
    ],
)
def test_location_typos_abbreviations_and_devanagari(msg: str, expected_loc: str) -> None:
    """E2.7 & E2.8: District typos, abbreviations, and Devanagari names resolve accurately."""
    loc, _ = find_location(msg, CFG)
    assert loc == expected_loc


@pytest.mark.parametrize("msg", ["bhusa 300 me 50 bag", "zinc 50 bag"])
def test_unknown_product_flagged(msg: str) -> None:
    """E2.9: Unsupported product names return empty product list with unknown_product note."""
    prods, notes = find_products(msg, CFG)
    assert prods == []
    assert "unknown_product" in notes


@pytest.mark.parametrize("msg", ["Mumbai", "Dilli", "Pune", "Bengaluru"])
def test_unknown_district_rejected(msg: str) -> None:
    """E2.10: Non-UP / unknown cities return None rather than a random fuzzy match."""
    loc, _ = find_location(msg, CFG)
    assert loc is None


def test_ordinary_words_do_not_false_fuzzy_match() -> None:
    """E2.11: Common Hinglish words like 'mai', 'hai', 'mein' never match products or districts."""
    prods, _ = find_products("mai hai mein", CFG)
    loc, _ = find_location("mai hai mein", CFG)
    assert prods == []
    assert loc is None


def test_two_districts_keeps_first_and_notes() -> None:
    """E2.12: Two districts in one message keep the first and record multiple_locations."""
    loc, notes = find_location("Lucknow se Barabanki bhej do", CFG)
    assert loc == "lucknow"
    assert "multiple_locations" in notes


@pytest.mark.parametrize("msg", ["0 bag DAP 1350", "-50 bag DAP 1350", "99999999 bag DAP 1350"])
def test_zero_negative_and_absurd_qty_invalid(msg: str) -> None:
    """E2.13 & E2.16: Zero, negative, and absurdly large quantities are rejected."""
    price, qty, notes = disambiguate_numbers(msg, "dap", CFG)
    assert qty is None
    assert price == 1350
    assert "invalid_qty" in notes


def test_fractional_bags_rounded_down_with_note() -> None:
    """E2.14: Fractional bag quantities flag exact fraction explicitly without silent rounding."""
    price, qty, notes = disambiguate_numbers("2.5 bag DAP 1350", "dap", CFG)
    assert qty == 2
    assert price == 1350
    assert "fractional_rounded_down" in notes
    assert "fractional_bags:2.5" in notes

    _, kqty, knotes = disambiguate_numbers("420 kg DAP", "dap", CFG, is_buy=True)
    assert kqty == 8
    assert "fractional_bags:8.4" in knotes


def test_unknown_product_does_not_invent_pack_weight() -> None:
    """Unknown package weight flags pack_size_unknown instead of assuming 50kg."""
    price, qty, notes = disambiguate_numbers("27/kg 400 kg", None, CFG)
    assert price is None
    assert qty is None
    assert "pack_size_unknown" in notes


@pytest.mark.parametrize("msg", ["DAP 1350x200", "DAP 1350*200"])
def test_price_and_qty_joined_by_multiplier_symbol(msg: str) -> None:
    """E2.15: Price and quantity separated by x or * split cleanly."""
    price, qty, _ = disambiguate_numbers(msg, "dap", CFG)
    assert price == 1350
    assert qty == 200
