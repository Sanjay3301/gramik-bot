"""Text normalization, Hindi/Devanagari number parsing, and unit-paired tokenization."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

# Map Devanagari digits and danda punctuation to ASCII equivalents early in the pipeline.
DEVANAGARI_TRANS = str.maketrans("०१२३४५६७८९।॥", "0123456789  ")

# Word boundary macros that handle both Latin and Devanagari scripts cleanly.
_WB_LEFT = r"(?<![a-z0-9\u0900-\u097f])"
_WB_RIGHT = r"(?![a-z0-9\u0900-\u097f])"

# Fractional and multi-word Hindi number phrases resolved before standalone words.
COMPOUND_NUMBERS: tuple[tuple[str, int], ...] = (
    ("dedh hazaar", 1500),
    ("dedh hazar", 1500),
    ("डेढ़ हजार", 1500),
    ("डेढ़ हज़ार", 1500),
    ("dhai hazaar", 2500),
    ("dhai hazar", 2500),
    ("ढाई हजार", 2500),
    ("ढाई हज़ार", 2500),
    ("sawa hazaar", 1250),
    ("sawa hazar", 1250),
    ("सवा हजार", 1250),
    ("dedh sau", 150),
    ("डेढ़ सौ", 150),
    ("डेढ सौ", 150),
    ("dhai sau", 250),
    ("ढाई सौ", 250),
    ("sawa sau", 125),
    ("सवा सौ", 125),
)

STANDALONE_NUMBER_WORDS: dict[str, int] = {
    "ek": 1,
    "do": 2,
    "teen": 3,
    "char": 4,
    "chaar": 4,
    "paanch": 5,
    "panch": 5,
    "chhe": 6,
    "saat": 7,
    "aath": 8,
    "nau": 9,
    "das": 10,
    "bees": 20,
    "pachees": 25,
    "pachas": 50,
    "sau": 100,
    "hazaar": 1000,
    "hazar": 1000,
    "एक": 1,
    "दो": 2,
    "तीन": 3,
    "चार": 4,
    "पांच": 5,
    "पाँच": 5,
    "दस": 10,
    "बीस": 20,
    "पचास": 50,
    "सौ": 100,
    "हजार": 1000,
    "हज़ार": 1000,
}

# Hindi verbs where "do" means "give/do" (e.g. "hata do", "kar do"), NOT the number 2.
DO_VERB_PREFIXES: frozenset[str] = frozenset(
    {
        "hata", "kar", "kr", "bhej", "bhejwa", "bhijwa", "karwa", "dilwa", "mangwa", "pahunchwa",
        "lagwa", "katwa", "de", "rakh", "badal", "bata", "dikha", "nikal", "chal", "bech",
        "le", "rehne", "chhod", "change", "update", "book", "pause", "lock", "cancel", "drop",
    }
)
DO_ENGLISH_NEXT: frozenset[str] = frozenset({"you", "we", "they", "i", "not", "it", "this", "that"})

MULTIPLIER_WORDS: dict[str, int] = {
    "sau": 100,
    "सौ": 100,
    "hazaar": 1000,
    "hazar": 1000,
    "हजार": 1000,
    "हज़ार": 1000,
}

APPROX_WORDS: tuple[str, ...] = (
    "lagbhag",
    "kareeb",
    "karib",
    "approx",
    "approximately",
    "around",
    "about",
    "लगभग",
    "करीब",
)

UNIT_WORDS: frozenset[str] = frozenset(
    {
        "bag",
        "bags",
        "bori",
        "bora",
        "katta",
        "kattey",
        "बोरी",
        "बैग",
        "बोरा",
        "kg",
        "kgs",
        "kilo",
        "kilos",
        "किलो",
        "quintal",
        "quintals",
        "qtl",
        "qtls",
        "क्विंटल",
        "ton",
        "tons",
        "tonne",
        "tonnes",
        "टन",
        "/kg",
        "/bag",
        "/quintal",
        "/qtl",
    }
)


@dataclass
class NormalizedText:
    """Normalized message text, unit-paired tokens, and parsing notes."""

    text: str
    tokens: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _format_num(value: float) -> str:
    """Format whole floats as clean integers while keeping genuine fractions intact."""
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f"{value:g}"


def _clean_surface(text: str) -> str:
    """Normalize Unicode, Devanagari digits, commas in numbers, shouting, and emoji."""
    # NFKC unifies compatibility glyphs; strip zero-width joiners/spaces common on mobile.
    cleaned = unicodedata.normalize("NFKC", text)
    cleaned = re.sub(r"[\u200b\u200c\u200d\ufeff]", "", cleaned)
    cleaned = cleaned.translate(DEVANAGARI_TRANS).lower()

    # Collapse Indian/Western thousand-separator commas inside numbers before stripping punctuation.
    cleaned = re.sub(r"\b\d{1,3}(?:,\d{2,3})+\b", lambda m: m.group(0).replace(",", ""), cleaned)

    # Strip trailing "/-" price suffix (e.g. "1350/-" -> "1350") before general punctuation handling.
    cleaned = re.sub(r"(\d)\s*/-", r"\1", cleaned)

    # Separate Latin, Devanagari, and digits when scripts collide in one word (preserve 1.2k / 50kg / /kg).
    cleaned = re.sub(r"([a-z])([\u0900-\u097f])", r"\1 \2", cleaned)
    cleaned = re.sub(r"([\u0900-\u097f])([a-z])", r"\1 \2", cleaned)
    cleaned = re.sub(r"(\d)([\u0900-\u097f])", r"\1 \2", cleaned)
    cleaned = re.sub(r"([\u0900-\u097f])(\d)", r"\1 \2", cleaned)

    # Reduce 3+ consecutive Latin letters ("daaaap" -> "dap") while preserving doubles ("ssp", "haan").
    cleaned = re.sub(r"([a-z])\1{2,}", r"\1", cleaned)

    # Replace emojis and noisy symbols with spaces, keeping letters, Devanagari, digits, and key syntax.
    cleaned = re.sub(r"[^\w\s\u0900-\u097f.,\-/*×@+;?₹~]", " ", cleaned)

    # Isolate ₹, +, ;, ? and trailing commas so tokens stay crisp without breaking 1350*200 or 27/kg.
    cleaned = re.sub(r"(₹)", r" \1 ", cleaned)
    cleaned = re.sub(r"\brs\.?\s*(\d)", r"rs \1", cleaned)
    # Remove sentence periods not inside decimals (e.g. "1350." -> "1350", keep "1.2k" and "2.5").
    cleaned = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", cleaned)
    cleaned = re.sub(r"([+;?])", r" \1 ", cleaned)
    cleaned = re.sub(r"\s*,\s*", " , ", cleaned)
    return " ".join(cleaned.split())


def _normalize_ranges_and_approx(text: str, notes: list[str]) -> str:
    """Convert numeric ranges (N-M) to lower bound and record an approximate note."""
    # Expand 3-part NPK grades like "12-32-16" to "12 32 16" before 2-part range matching.
    text = re.sub(r"(\d+)-(\d+)-(\d+)", r"\1 \2 \3", text)

    # Match two-number ranges like "200-250" or "1350 ya 1400", leaving negative numbers like "-50" intact.
    range_pat = re.compile(r"(?<![\d-])(\d+(?:\.\d+)?)\s*(?:-|ya|or|या)\s*(\d+(?:\.\d+)?)(?![\d-])")

    def _replace_range(match: re.Match[str]) -> str:
        low = float(match.group(1))
        high = float(match.group(2))
        if "approximate" not in notes:
            notes.append("approximate")
        return _format_num(min(low, high))

    text = range_pat.sub(_replace_range, text)

    approx_pat = re.compile(
        _WB_LEFT + "(?:" + "|".join(re.escape(w) for w in APPROX_WORDS) + r")" + _WB_RIGHT + r"\s*(?=\d)"
    )
    if approx_pat.search(text) or re.search(r"~\s*\d", text):
        if "approximate" not in notes:
            notes.append("approximate")
        text = approx_pat.sub("", text)
        text = re.sub(r"~\s*(\d)", r"\1", text)
    return " ".join(text.split())


def _normalize_multipliers_and_words(text: str) -> str:
    """Expand k-suffixes, compound Hindi number phrases, and whole-word number words."""
    # 1.2k -> 1200 (word boundary after k ensures "50kg" is untouched).
    text = re.sub(
        r"(?<![a-z0-9.])(\d+(?:\.\d+)?)\s*k" + _WB_RIGHT,
        lambda m: _format_num(float(m.group(1)) * 1000),
        text,
    )

    # Compound Hindi fractions like "dedh sau" -> "150" before single-word replacement.
    for phrase, value in COMPOUND_NUMBERS:
        pat = re.compile(_WB_LEFT + re.escape(phrase) + _WB_RIGHT)
        text = pat.sub(str(value), text)

    # Separate digits attached to known unit words (e.g. "50kg" -> "50 kg", "200bag" -> "200 bag").
    text = re.sub(r"/\s*(kg|kilo|bag|quintal|qtl)\b", r"/\1", text)
    text = re.sub(r"(\d+(?:\.\d+)?)(bag|bags|bori|bora|katta|kg|kgs|kilo|kilos|qtl|qtls|quintal|quintals|ton|tons|tonne|tonnes)\b", r"\1 \2", text)
    text = re.sub(r"(\d+(?:\.\d+)?)\s*(/kg|/bag|/quintal|/qtl)\b", r"\1 \2", text)
    text = re.sub(r"(\d+(?:\.\d+)?)\s*[x×*]\s*(\d+(?:\.\d+)?)", r"\1 * \2", text)

    # Convert standalone number words (not "do" when used as a Hindi verb or English auxiliary).
    tokens = text.split()
    converted: list[str] = []
    for idx, tok in enumerate(tokens):
        prev_tok = tokens[idx - 1] if idx > 0 else ""
        next_tok = tokens[idx + 1] if idx + 1 < len(tokens) else ""
        if tok == "do" and (prev_tok in DO_VERB_PREFIXES or next_tok in DO_ENGLISH_NEXT):
            converted.append(tok)
        elif tok in STANDALONE_NUMBER_WORDS:
            converted.append(str(STANDALONE_NUMBER_WORDS[tok]))
        else:
            converted.append(tok)

    # Collapse "<number> <sau|hazaar>" (e.g. "13.5 sau" -> "1350", "2 100" -> "200").
    merged: list[str] = []
    i = 0
    while i < len(converted):
        cur = converted[i]
        nxt = converted[i + 1] if i + 1 < len(converted) else ""
        orig_nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
        if re.fullmatch(r"\d+(?:\.\d+)?", cur) and orig_nxt in MULTIPLIER_WORDS:
            merged.append(_format_num(float(cur) * MULTIPLIER_WORDS[orig_nxt]))
            i += 2
            continue
        merged.append(cur)
        i += 1
    return " ".join(merged)


def tokenize_with_units(text: str) -> list[str]:
    """Tokenize normalized text while keeping number+unit pairs together."""
    raw_tokens = text.split()
    paired: list[str] = []
    i = 0
    while i < len(raw_tokens):
        cur = raw_tokens[i]
        is_num = bool(re.fullmatch(r"-?\d+(?:\.\d+)?", cur))
        if is_num and i + 2 < len(raw_tokens) and raw_tokens[i + 1] == "per" and raw_tokens[i + 2] in {"bag", "kg", "kilo", "quintal", "qtl"}:
            paired.append(f"{cur} per {raw_tokens[i + 2]}")
            i += 3
            continue
        if is_num and i + 1 < len(raw_tokens) and raw_tokens[i + 1] in UNIT_WORDS:
            paired.append(f"{cur} {raw_tokens[i + 1]}")
            i += 2
            continue
        paired.append(cur)
        i += 1
    return paired


def normalize(text: str) -> NormalizedText:
    """Normalize a raw user message into canonical lowercase text, tokens, and notes."""
    if not text or not text.strip():
        return NormalizedText(text="", tokens=[], notes=[])
    notes: list[str] = []
    cleaned = _clean_surface(text)
    if not cleaned:
        return NormalizedText(text="", tokens=[], notes=[])
    ranged = _normalize_ranges_and_approx(cleaned, notes)
    numbered = _normalize_multipliers_and_words(ranged)
    tokens = tokenize_with_units(numbered)
    return NormalizedText(text=numbered, tokens=tokens, notes=notes)


def extract_numbers(text: str) -> list[int | float]:
    """Extract numeric values from a message after normalization (useful for tests/extractors)."""
    norm = normalize(text)
    nums: list[int | float] = []
    for tok in norm.tokens:
        head = tok.split()[0]
        if re.fullmatch(r"-?\d+", head):
            nums.append(int(head))
        elif re.fullmatch(r"-?\d+\.\d+", head):
            nums.append(float(head))
    return nums
