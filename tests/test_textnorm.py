"""Unit tests for text normalization and Hindi/Devanagari number parsing (Phase 1)."""

from __future__ import annotations

import pytest

from gramik.textnorm import extract_numbers, normalize, tokenize_with_units


@pytest.mark.parametrize(
    ("raw", "expected_num"),
    [
        ("1,350", 1350),
        ("₹1350", 1350),
        ("₹ 1350/-", 1350),
        ("Rs.1350", 1350),
        ("Rs. 1,350/-", 1350),
        ("1350/-", 1350),
        ("1,25,000", 125000),
    ],
)
def test_thousand_separators_and_currency_symbols(raw: str, expected_num: int) -> None:
    """E1.1: Thousand separators, currency symbols, and /- normalize cleanly."""
    nums = extract_numbers(raw)
    assert expected_num in nums


def test_devanagari_digits_standalone() -> None:
    """E1.2: Devanagari digits convert to ASCII integers."""
    assert extract_numbers("१३५०") == [1350]
    assert normalize("१३५०").text == "1350"


def test_devanagari_mixed_with_latin() -> None:
    """E1.2: Mixed Devanagari digits and Hinglish text normalize together."""
    res = normalize("₹१३५० me 200 bag")
    assert res.text == "₹ 1350 me 200 bag"
    assert res.tokens == ["₹", "1350", "me", "200 bag"]


@pytest.mark.parametrize(
    ("phrase", "expected"),
    [
        ("dedh sau", "150"),
        ("dedh sau bag", "150 bag"),
        ("dhai sau", "250"),
        ("do sau", "200"),
        ("teen sau", "300"),
        ("paanch sau", "500"),
        ("ek hazaar", "1000"),
        ("sawa sau", "125"),
        ("डेढ़ सौ", "150"),
        ("ढाई सौ", "250"),
    ],
)
def test_hindi_number_words(phrase: str, expected: str) -> None:
    """E1.3: Hindi and Devanagari number words convert to digits."""
    res = normalize(phrase)
    assert res.text == expected


@pytest.mark.parametrize(
    ("phrase", "expected"),
    [
        ("1.2k", "1200"),
        ("2k", "2000"),
        ("13.5 sau", "1350"),
        ("1.5 hazaar", "1500"),
        ("13.5 सौ", "1350"),
    ],
)
def test_k_suffix_and_sau_hazaar_decimals(phrase: str, expected: str) -> None:
    """E1.4: k-suffix and decimal sau/hazaar phrases expand accurately."""
    assert normalize(phrase).text == expected


def test_k_suffix_does_not_corrupt_kg() -> None:
    """E1.4: '50kg' must split as '50 kg', never treated as 50k."""
    res = normalize("50kg")
    assert res.text == "50 kg"
    assert res.tokens == ["50 kg"]


def test_range_takes_lower_bound_and_adds_approximate_note() -> None:
    """E1.5: Numeric range keeps lower bound and records an approximate note."""
    res = normalize("200-250 bag")
    assert res.text == "200 bag"
    assert res.tokens == ["200 bag"]
    assert "approximate" in res.notes


@pytest.mark.parametrize("phrase", ["lagbhag 200 bag", "around 200 bag", "~200 bag", "लगभग 200 बैग"])
def test_approximation_words_add_approximate_note(phrase: str) -> None:
    """E1.5: Approximation words preserve the number and record an approximate note."""
    res = normalize(phrase)
    assert extract_numbers(phrase) == [200]
    assert "approximate" in res.notes


def test_npk_grade_not_treated_as_range() -> None:
    """E1.5: Three-part NPK grade '12-32-16' is preserved without an approximate note."""
    res = normalize("NPK 12-32-16 1350 me 100 bag")
    assert "12 32 16" in res.text
    assert "approximate" not in res.notes


def test_shouting_and_repeated_chars() -> None:
    """E1.6: Uppercase shouting and 3+ repeated letters collapse cleanly."""
    res = normalize("DAAAP 1350!!! URIYA")
    assert "dap" in res.tokens
    assert "1350" in res.tokens
    assert "uriya" in res.tokens


def test_double_letters_preserved() -> None:
    """E1.6: Legitimate double letters like ssp, bbk, haan are not collapsed."""
    res = normalize("SSP haan bbk")
    assert res.tokens == ["ssp", "haan", "bbk"]


def test_emoji_punctuation_and_line_breaks() -> None:
    """E1.7: Emoji, punctuation, and newlines around numbers are cleaned cleanly."""
    res = normalize("DAP 🔥 1350 ✅\n200 bag!!")
    assert res.text == "dap 1350 200 bag"
    assert res.tokens == ["dap", "1350", "200 bag"]


@pytest.mark.parametrize("text", ["", "   \n\t  ", "🔥🔥✅👍"])
def test_empty_whitespace_and_emoji_only_no_crash(text: str) -> None:
    """E1.8: Empty, whitespace-only, or emoji-only messages return neutral empty result."""
    res = normalize(text)
    assert res.text == ""
    assert res.tokens == []
    assert res.notes == []


def test_very_long_message_no_crash() -> None:
    """E1.9: Messages >1000 chars process cleanly without crashing."""
    long_msg = ("DAP 1350 me 200 bag Barabanki, " * 80).strip()
    assert len(long_msg) > 2000
    res = normalize(long_msg)
    assert res.text.startswith("dap 1350 me 200 bag barabanki")
    assert len(res.tokens) > 100


@pytest.mark.parametrize("word", ["dosa", "sauda", "ekta", "charcha", "hata do", "ab 1340 kar do"])
def test_number_words_inside_other_words_or_verbs_unchanged(word: str) -> None:
    """E1.10: Whole-word boundaries and verb guards avoid corrupting 'dosa', 'sauda', 'hata do'."""
    res = normalize(word)
    assert res.text == word


def test_mixed_scripts_in_one_word() -> None:
    """E1.11: Mixed Latin/Devanagari/digit tokens separate at script boundaries."""
    res = normalize("१३५०रुपये 200बैग ureaयूरिया")
    assert res.text == "1350 रुपये 200 बैग urea यूरिया"
    assert "200 बैग" in res.tokens


def test_tokenize_keeps_number_unit_pairs_together() -> None:
    """Tokenization preserves number+unit pairs including 'per kg' and '/kg'."""
    assert tokenize_with_units("dap 27 /kg 200 bag 5 quintal") == [
        "dap",
        "27 /kg",
        "200 bag",
        "5 quintal",
    ]
    assert tokenize_with_units("dap 1350 per bag") == ["dap", "1350 per bag"]


def test_price_times_qty_and_decimals_preserved() -> None:
    """Multiplication shorthand splits cleanly and decimal bag counts stay intact."""
    assert normalize("DAP 1350x200").tokens == ["dap", "1350", "*", "200"]
    assert normalize("2.5 bag").tokens == ["2.5 bag"]
    assert normalize("-50 bag").tokens == ["-50 bag"]
