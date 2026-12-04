"""Rule-based reply language detection (hi, hinglish, en)."""

from __future__ import annotations

import re

from gramik.models import Language

# Roman Hindi function words and agri-trading terms that signal Hinglish over English.
HINGLISH_MARKERS: frozenset[str] = frozenset(
    {
        "hai", "hain", "chahiye", "chahie", "chiye", "chaiye", "chye", "me", "mein", "mai", "aur", "kya",
        "bhav", "bhaav", "hata", "kar", "do", "ab", "naya", "nahi", "nhi",
        "haan", "han", "ha", "haa", "sahi", "theek", "ji", "galat", "khatam",
        "band", "bechna", "becho", "lena", "leni", "kharidna", "dunga", "pada",
        "rakha", "dono", "sab", "tak", "lagbhag", "kareeb", "rupay", "rupaye",
        "bori", "bora", "katta", "kattey", "namaste", "dhanyavad", "khad", "khaad",
        "kitne", "ke", "ka", "ki", "se", "ho", "gaya", "hisab", "bhej", "bhi",
        "dedh", "dhai", "sawa", "sau", "hazaar", "hazar",
        "mujhe", "mere", "mera", "meri", "apna", "apne", "krna", "karna", "krni", "karni",
        "krdo", "kardo", "badalna", "rakhna", "wala", "wale", "wali", "abhi", "bhai", "bhaiya", "ji",
        "kaise", "kaun", "tum", "dikhao", "batao", "shukriya", "rehne", "dobara", "sabse",
        "sasta", "paas", "kam", "badha", "badhao", "aaye", "gaye", "karu", "karo", "haal",
    }
)

# Plain English words used to distinguish English from Hinglish when no Devanagari is present.
ENGLISH_MARKERS: frozenset[str] = frozenset(
    {
        "need", "want", "buy", "order", "sell", "selling", "available", "stock",
        "price", "rate", "what", "is", "the", "in", "at", "for", "of", "and",
        "remove", "delete", "update", "change", "new", "yes", "no", "ok", "okay",
        "cancel", "sold", "out", "bag", "bags", "per", "around", "hello",
        "thanks", "please", "both", "all",
    }
)


def detect_language(text: str) -> Language:
    """Detect whether to reply in Hindi ('hi'), Hinglish ('hinglish'), or English ('en')."""
    if not text or not text.strip():
        return "hinglish"

    devanagari_tokens = re.findall(r"[\u0900-\u097f]+", text)
    latin_tokens = re.findall(r"[a-zA-Z]+", text.lower())

    hinglish_hits = sum(1 for tok in latin_tokens if tok in HINGLISH_MARKERS)
    english_hits = sum(1 for tok in latin_tokens if tok in ENGLISH_MARKERS)
    if latin_tokens == ["hi"]:
        english_hits = 1

    # Devanagari majority (or presence without strong English majority) selects Hindi.
    if devanagari_tokens:
        if len(devanagari_tokens) >= (hinglish_hits + english_hits) or hinglish_hits + english_hits == 0:
            return "hi"
        # If English/Hinglish outnumber Devanagari words, follow the majority script.
        if english_hits > len(devanagari_tokens) and english_hits > hinglish_hits:
            return "en"
        if hinglish_hits > len(devanagari_tokens):
            return "hinglish"
        return "hi"

    if hinglish_hits > 0 and hinglish_hits >= english_hits:
        return "hinglish"
    if english_hits > hinglish_hits:
        return "en"
    return "hinglish"
