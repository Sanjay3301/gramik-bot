"""Rule-based field extractors and number disambiguation (Phase 2)."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from rapidfuzz import fuzz

from gramik.config import AppConfig
from gramik.lang import detect_language
from gramik.models import Confidence, Intent, MissingField, ParsedItem, ParsedMessage
from gramik.textnorm import NormalizedText, extract_numbers, normalize

FUZZY_THRESHOLD = 80
MIN_FUZZY_LEN = 4
MAX_VALID_BAGS = 100_000
PER_KG_MIN = 15
PER_KG_MAX = 70

BAG_UNITS: frozenset[str] = frozenset(
    {"bag", "bags", "bori", "bora", "katta", "kattey", "बोरी", "बैग", "बोरा"}
)
KG_UNITS: frozenset[str] = frozenset({"kg", "kgs", "kilo", "kilos", "किलो"})
QUINTAL_UNITS: frozenset[str] = frozenset({"quintal", "quintals", "qtl", "qtls", "क्विंटल"})
TON_UNITS: frozenset[str] = frozenset({"ton", "tons", "tonne", "tonnes", "टन"})

PRICE_PREFIX_MARKERS: frozenset[str] = frozenset(
    {"₹", "rs", "@", "rate", "bhav", "bhaav", "price", "rs.", "रेट", "भाव"}
)
PRICE_POST_MARKERS: frozenset[str] = frozenset(
    {"me", "mein", "mai", "में", "rupay", "rupaye", "rs", "/bag", "per bag", "tak", "रुपये", "रुपए"}
)
PER_KG_HINTS: tuple[str, ...] = (
    "/kg",
    "per kg",
    "kg ke hisab",
    "kilo ke hisab",
    "kg hisab",
    "kilo hisab",
    "rupay kilo",
    "rupaye kilo",
    "rupay kg",
    "rs kilo",
    "rs kg",
    "per kilo",
    "रुपये किलो",
    "रुपए किलो",
    "रुपये प्रति किलो",
    "प्रति किलो",
    "/किलो",
)
PER_QUINTAL_HINTS: tuple[str, ...] = (
    "/quintal",
    "/qtl",
    "per quintal",
    "per qtl",
    "quintal ke hisab",
    "qtl ke hisab",
    "rupay quintal",
    "rupaye quintal",
    "rs quintal",
    "rs qtl",
    "प्रति क्विंटल",
    "रुपये क्विंटल",
    "रुपए क्विंटल",
    "/क्विंटल",
)
BUY_HINT_WORDS: frozenset[str] = frozenset(
    {"chahiye", "chahie", "chiye", "chaiye", "chye", "need", "want", "buy", "order", "kharidna", "arrange", "require", "lena", "leni", "चाहिए", "लेना"}
)
COMMON_NON_ENTITY_WORDS: frozenset[str] = frozenset(
    {
        "aur", "and", "se", "ke", "ka", "ki", "ko", "par", "pe", "tak", "hai", "hain",
        "ho", "gaya", "kar", "do", "bhej", "bhejwa", "bhijwa", "dilwa", "karwa", "hisab",
        "dono", "sab", "ab", "naya", "new", "in", "at", "to", "from", "for", "of", "the",
        "is", "are", "was", "our", "your", "this", "that", "will", "what", "does", "cost",
        "kitne", "kya", "rate", "bhav", "bhaav", "price", "quote", "quotation", "share",
        "just", "stock", "available", "offering", "ready", "delivered", "arrange", "dispatch",
        "please", "sirf", "bilkul", "confirm", "mandi", "aaj", "today", "now", "urgent",
        "immediately", "tomorrow", "kal", "subah", "morning", "evening", "bhai", "bhaiya",
        "sir", "ji", "sahab", "turant", "fertilizer", "fertilizers", "khaad", "खाद",
        "godown", "warehouse", "depot", "dukaan", "shop", "quantity", "qty", "remaining",
        "left", "revised", "active", "inactive", "mark", "drop", "procured", "distributor",
        "request", "sending", "yahi", "manzoor", "zarurat", "baad", "dekhenge",
        "mujhe", "mere", "mera", "meri", "apna", "apne", "krna", "karna", "krni", "karni",
        "krdo", "kardo", "badalna", "rakhna", "dena", "lena", "change", "wala", "wale",
        "wali", "kaun", "konsa", "chahiye", "kaise", "tum", "sakte", "karu", "help",
        "madad", "shukriya", "thank", "thanks", "bye", "goodbye", "rehne", "chhod",
        "dobara", "repeat", "start", "again", "reset", "dikhao", "sabse", "sasta",
        "paas", "nazdeek", "vendor", "vendors", "option", "options", "select", "karo",
        "book", "kam", "badha", "badhao", "ghata", "ghatao", "aa", "gaye", "aaye", "baki",
        "dusre", "more", "kuch", "haal", "hlo", "hey",
        "bag", "bags", "bori", "bora", "katta", "kg", "kilo", "quintal", "qtl", "ton",
        "tonne", "per", "my", "listings", "listing",
    }
)


@dataclass
class _NumCandidate:
    """Internal representation of a numeric token and its surrounding unit/markers."""

    idx: int
    value: float
    unit: str | None
    is_per_kg_price: bool
    is_per_quintal_price: bool
    is_per_bag_marker: bool
    has_price_marker: bool
    near_buy_word: bool


def _ensure_norm(text_or_norm: str | NormalizedText) -> NormalizedText:
    """Normalize plain strings once while passing NormalizedText straight through."""
    return text_or_norm if isinstance(text_or_norm, NormalizedText) else normalize(text_or_norm)


def _non_entity_vocab(cfg: AppConfig) -> set[str]:
    """Collect lexicon words that must never fuzzy-match into products or districts."""
    vocab = set(COMMON_NON_ENTITY_WORDS) | BAG_UNITS | KG_UNITS | QUINTAL_UNITS | TON_UNITS
    vocab |= PRICE_PREFIX_MARKERS | PRICE_POST_MARKERS | BUY_HINT_WORDS
    for section in ("yes", "no", "stopwords"):
        vocab.update(w.lower() for w in cfg.lexicon.get(section, []))
    for kw_list in cfg.lexicon.get("intent_keywords", {}).values():
        for phrase in kw_list:
            vocab.update(phrase.lower().split())
    return vocab


def _match_safe_transposition(word: str, alias_map: dict[str, str]) -> str | None:
    """Resolve unambiguous single adjacent character swaps (e.g. 'dpa' -> 'dap') without lowering fuzzy threshold."""
    if len(word) < 3:
        return None
    owners: set[str] = set()
    for i in range(len(word) - 1):
        if word[i] == word[i + 1]:
            continue
        swapped = word[:i] + word[i + 1] + word[i] + word[i + 2 :]
        if swapped in alias_map and len(swapped) >= 3:
            owners.add(alias_map[swapped])
    return next(iter(owners)) if len(owners) == 1 else None


def _match_aliases(
    tokens: list[str],
    alias_map: dict[str, str],
    non_entity: set[str],
    allow_transposition: bool = False,
) -> list[str]:
    """Match multi-word and single-token aliases, safe transpositions, and RapidFuzz >= threshold."""
    # Strip unit suffixes so we inspect word tokens in order of appearance.
    words = [tok for tok in tokens if not re.fullmatch(r"-?\d+(?:\.\d+)?(?:\s+.*)?", tok) and tok not in {",", ";", "+", "*", "₹", "?"}]
    matched: list[str] = []
    consumed_indices: set[int] = set()

    # 1. Exact multi-word phrases (longest first, up to 3 words).
    for size in (3, 2):
        for i in range(len(words) - size + 1):
            if any(j in consumed_indices for j in range(i, i + size)):
                continue
            phrase = " ".join(words[i : i + size])
            if phrase in alias_map:
                key = alias_map[phrase]
                if key not in matched:
                    matched.append(key)
                consumed_indices.update(range(i, i + size))

    # 2. Exact single-word aliases.
    for i, word in enumerate(words):
        if i in consumed_indices:
            continue
        if word in alias_map:
            key = alias_map[word]
            if key not in matched:
                matched.append(key)
            consumed_indices.add(i)

    # 2.5 Safe single adjacent-character transpositions for short product typos ("dpa" -> "dap").
    if allow_transposition:
        for i, word in enumerate(words):
            if i in consumed_indices or word in non_entity or not word.isalpha():
                continue
            trans_key = _match_safe_transposition(word, alias_map)
            if trans_key is not None:
                if trans_key not in matched:
                    matched.append(trans_key)
                consumed_indices.add(i)

    # 3. Fuzzy match remaining candidate words (length >= 4, not in lexicon stopwords/markers).
    for i, word in enumerate(words):
        if i in consumed_indices or len(word) < MIN_FUZZY_LEN or word in non_entity:
            continue
        best_key, best_score = _best_fuzzy_alias(word, alias_map)
        if best_key is not None and best_score >= FUZZY_THRESHOLD:
            if best_key not in matched:
                matched.append(best_key)
            consumed_indices.add(i)
    return matched


def _best_fuzzy_alias(word: str, alias_map: dict[str, str]) -> tuple[str | None, float]:
    """Return the highest-scoring alias owner using RapidFuzz ratio."""
    best_key: str | None = None
    best_score = 0.0
    for alias, owner in alias_map.items():
        # Skip short abbreviations (lko, bbk) during fuzzy matching to avoid accidental hits.
        if len(alias) < MIN_FUZZY_LEN:
            continue
        score = fuzz.ratio(word, alias)
        if score > best_score:
            best_score = score
            best_key = owner
    return best_key, best_score


def find_products(text: str | NormalizedText, cfg: AppConfig) -> tuple[list[str], list[str]]:
    """Extract matched product keys in order of appearance, flagging unknown products."""
    norm = _ensure_norm(text)
    non_entity = _non_entity_vocab(cfg) | set(cfg.location_alias_map.keys())
    matched = _match_aliases(norm.tokens, cfg.product_alias_map, non_entity, allow_transposition=True)
    notes: list[str] = []
    if not matched:
        # Flag unknown product nouns when the message has non-location, non-lexicon alphabetic words.
        ignore = _non_entity_vocab(cfg) | set(cfg.location_alias_map.keys())
        loc_found, _ = find_location(norm, cfg)
        if loc_found:
            ignore.update(cfg.locations[loc_found].aliases)
        unknown_words = [
            tok for tok in norm.tokens
            if tok.isalpha() and len(tok) >= 3 and tok not in ignore
        ]
        if unknown_words:
            notes.append("unknown_product")
    return matched, notes


def find_location(text: str | NormalizedText, cfg: AppConfig) -> tuple[str | None, list[str]]:
    """Extract the first UP district matched above threshold, noting multiple or unsupported locations."""
    norm = _ensure_norm(text)
    non_entity = _non_entity_vocab(cfg) | set(cfg.product_alias_map.keys())
    matched = _match_aliases(norm.tokens, cfg.location_alias_map, non_entity)
    if not matched:
        prep_hits = re.findall(r"\b(?:in|at|to|from)\s+([a-z]{3,})\b", norm.text)
        prep_hi = re.findall(r"(?:में|से)\s+([\u0900-\u097f]{3,})", norm.text)
        ignore = non_entity | set(cfg.location_alias_map.keys()) | set(cfg.product_alias_map.keys())
        for cand in prep_hits + prep_hi:
            if cand not in ignore:
                return None, ["unknown_location"]
        if isinstance(text, str):
            cap_hits = re.findall(r"\b(?:in|at|to|from)\s+([A-Z][a-z]{3,})\b", text)
            for cap in cap_hits:
                if cap.lower() not in ignore:
                    return None, ["unknown_location"]
        return None, []
    notes = ["multiple_locations"] if len(matched) > 1 else []
    return matched[0], notes


def _collect_numbers(tokens: list[str], norm_text: str) -> list[_NumCandidate]:
    """Inspect numeric tokens and record adjacent units, price markers, and buy cues."""
    has_buy_hint = any(tok in BUY_HINT_WORDS for tok in tokens)
    candidates: list[_NumCandidate] = []
    for i, tok in enumerate(tokens):
        parts = tok.split()
        if not re.fullmatch(r"-?\d+(?:\.\d+)?", parts[0]):
            continue
        val = float(parts[0])
        unit_tail = " ".join(parts[1:]) if len(parts) > 1 else None
        prev_tok = tokens[i - 1] if i > 0 else ""
        next_tok = tokens[i + 1] if i + 1 < len(tokens) else ""
        next_two = " ".join(tokens[i + 1 : i + 3])

        # Stop window at any adjacent numeric token so another number's '/kg' doesn't bleed over.
        right_tokens = []
        for t in tokens[i + 1 : min(len(tokens), i + 4)]:
            if re.fullmatch(r"-?\d+(?:\.\d+)?(?:\s+.*)?", t):
                break
            right_tokens.append(t)
        window = " ".join([tokens[i]] + right_tokens)
        can_be_kg_unit = unit_tail is None or unit_tail in KG_UNITS
        is_per_kg = unit_tail in {"/kg", "per kg", "per kilo"} or (
            can_be_kg_unit
            and any(h in window for h in PER_KG_HINTS)
            and (unit_tail in KG_UNITS or "kilo" in window or "kg" in window or "किलो" in window)
        )
        can_be_qtl_unit = unit_tail is None or unit_tail in {"/quintal", "/qtl", "per quintal", "per qtl"}
        is_per_quintal = unit_tail in {"/quintal", "/qtl", "per quintal", "per qtl"} or (
            can_be_qtl_unit
            and any(h in window for h in PER_QUINTAL_HINTS)
        )
        is_per_bag = unit_tail in {"/bag", "per bag"}
        has_price_marker = (
            prev_tok in PRICE_PREFIX_MARKERS
            or next_tok in PRICE_POST_MARKERS
            or next_two in PRICE_POST_MARKERS
            or is_per_bag
            or is_per_kg
            or is_per_quintal
        )
        near_buy = has_buy_hint and (next_tok in BUY_HINT_WORDS or prev_tok in BUY_HINT_WORDS or len(tokens) <= 5)
        # Treat "stock 150 ho gaya" as a quantity cue when no price marker is adjacent.
        near_stock = prev_tok == "stock" and not has_price_marker
        candidates.append(
            _NumCandidate(
                idx=i,
                value=val,
                unit=unit_tail,
                is_per_kg_price=is_per_kg,
                is_per_quintal_price=is_per_quintal,
                is_per_bag_marker=is_per_bag,
                has_price_marker=has_price_marker,
                near_buy_word=near_buy or near_stock,
            )
        )
    return candidates


def _convert_qty_to_bags(cand: _NumCandidate, pack_kg: int | None, notes: list[str]) -> int | None:
    """Convert a quantity candidate to whole bags using explicit product pack_kg, flagging fractions."""
    val = cand.value
    if val <= 0:
        notes.append("invalid_qty")
        return None
    if cand.unit in (QUINTAL_UNITS | TON_UNITS | KG_UNITS):
        if pack_kg is None:
            if "pack_size_unknown" not in notes:
                notes.append("pack_size_unknown")
            return None
        if cand.unit in QUINTAL_UNITS:
            exact_bags = val * 100 / pack_kg
        elif cand.unit in TON_UNITS:
            exact_bags = val * 1000 / pack_kg
        else:
            exact_bags = val / pack_kg
    else:
        exact_bags = val

    if abs(exact_bags - round(exact_bags)) > 1e-6:
        notes.append("fractional_rounded_down")
        exact_fmt = f"{exact_bags:.2f}".rstrip("0").rstrip(".")
        notes.append(f"fractional_bags:{exact_fmt}")
    bags = math.floor(exact_bags)

    if bags <= 0 or bags > MAX_VALID_BAGS:
        notes.append("invalid_qty")
        return None
    return int(bags)


def _in_bag_price_range(val: float, product: str | None, cfg: AppConfig) -> bool:
    """Check whether val lies inside the product's per-bag price range (or generic fallback)."""
    if product and product in cfg.products:
        low, high = cfg.products[product].price_range_per_bag
        return low <= val <= high
    return 100 <= val <= 3000


def _extract_explicit_qty(
    cands: list[_NumCandidate], pack_kg: int | None, notes: list[str], used: set[int]
) -> int | None:
    """Resolve the first number carrying an explicit quantity unit (skipping pack size/per-kg)."""
    has_bag_qty = any(c.unit in (BAG_UNITS | QUINTAL_UNITS | TON_UNITS) for c in cands)
    for c in cands:
        if c.is_per_kg_price or c.is_per_quintal_price or c.is_per_bag_marker:
            continue
        if c.unit in (BAG_UNITS | QUINTAL_UNITS | TON_UNITS):
            used.add(c.idx)
            return _convert_qty_to_bags(c, pack_kg, notes)
        if c.unit in KG_UNITS and not (has_bag_qty and pack_kg is not None and c.value == pack_kg):
            used.add(c.idx)
            return _convert_qty_to_bags(c, pack_kg, notes)
    return None


def _extract_explicit_price(
    cands: list[_NumCandidate],
    product: str | None,
    pack_kg: int | None,
    cfg: AppConfig,
    notes: list[str],
    used: set[int],
) -> int | None:
    """Resolve the first number carrying an explicit per-kg, per-quintal, or currency/price marker."""
    for c in cands:
        if c.idx in used:
            continue
        if c.is_per_kg_price:
            used.add(c.idx)
            if pack_kg is None:
                if "pack_size_unknown" not in notes:
                    notes.append("pack_size_unknown")
                return None
            converted = int(round(c.value * pack_kg))
            if _in_bag_price_range(converted, product, cfg):
                return converted
            notes.append(f"price_out_of_range:{converted}")
            return None
        if c.is_per_quintal_price:
            used.add(c.idx)
            if pack_kg is None:
                if "pack_size_unknown" not in notes:
                    notes.append("pack_size_unknown")
                return None
            converted = int(round(c.value * pack_kg / 100.0))
            if _in_bag_price_range(converted, product, cfg):
                return converted
            notes.append(f"price_out_of_range:{converted}")
            return None
        if c.has_price_marker:
            used.add(c.idx)
            if _in_bag_price_range(c.value, product, cfg):
                return int(round(c.value))
            if pack_kg is not None and not c.is_per_bag_marker and PER_KG_MIN <= c.value <= PER_KG_MAX and _in_bag_price_range(c.value * pack_kg, product, cfg):
                return int(round(c.value * pack_kg))
            notes.append(f"price_out_of_range:{int(round(c.value))}")
            return None
    return None


def disambiguate_numbers(
    text: str | NormalizedText,
    product: str | None,
    cfg: AppConfig,
    is_buy: bool = False,
) -> tuple[int | None, int | None, list[str]]:
    """Assign numeric tokens to (price_per_bag, qty_bags) with unit conversion and range checks."""
    norm = _ensure_norm(text)
    pack_kg = cfg.products[product].pack_kg if product and product in cfg.products else None
    cands = _collect_numbers(norm.tokens, norm.text)
    notes: list[str] = list(norm.notes)
    used: set[int] = set()

    qty = _extract_explicit_qty(cands, pack_kg, notes, used)
    price = _extract_explicit_price(cands, product, pack_kg, cfg, notes, used)

    # Disambiguate remaining unmarked numbers by price_range_per_bag vs buy/quantity context.
    remaining = [c for c in cands if c.idx not in used]
    for c in remaining:
        if qty is None and (is_buy or c.near_buy_word) and len(remaining) == 1:
            qty = _convert_qty_to_bags(c, pack_kg, notes)
            if qty is not None:
                notes.append("unit assumed bags")
            used.add(c.idx)
        elif price is None and _in_bag_price_range(c.value, product, cfg):
            price = int(round(c.value))
            used.add(c.idx)
        elif pack_kg is not None and price is None and PER_KG_MIN <= c.value <= PER_KG_MAX and _in_bag_price_range(c.value * pack_kg, product, cfg):
            if qty is not None or len(remaining) > 1:
                price = int(round(c.value * pack_kg))
                used.add(c.idx)

    # Any leftover unmarked number fills quantity unless it is a lone out-of-range price.
    for c in cands:
        if c.idx in used or qty is not None:
            continue
        if price is None and len(cands) == 1 and not is_buy:
            notes.append(f"price_out_of_range:{int(round(c.value))}")
            continue
        qty = _convert_qty_to_bags(c, pack_kg, notes)
        if qty is not None:
            notes.append("unit assumed bags")
        break
    return price, qty, notes


def find_quantity(text: str | NormalizedText, product: str | None, cfg: AppConfig) -> tuple[int | None, list[str]]:
    """Extract quantity in whole bags from a message."""
    _, qty, notes = disambiguate_numbers(text, product, cfg)
    return qty, notes


def find_price(text: str | NormalizedText, product: str | None, cfg: AppConfig) -> tuple[int | None, list[str]]:
    """Extract price per bag in rupees from a message."""
    price, _, notes = disambiguate_numbers(text, product, cfg)
    return price, notes


SEGMENT_DELIMITERS = frozenset({",", ";", "+", "&", "aur", "and", "और"})
SHARED_BOTH_WORDS = frozenset({"dono", "both", "दोनों"})
REMOVE_ALL_WORDS = frozenset({"sab", "all", "sabhi", "सारे", "सब"})
_WB_L = r"(?<![a-z0-9\u0900-\u097f])"
_WB_R = r"(?![a-z0-9\u0900-\u097f])"


def _has_phrase(text: str, phrase: str) -> bool:
    """Match a keyword or phrase on whole-word boundaries."""
    return bool(re.search(_WB_L + re.escape(phrase) + _WB_R, text))


def _raw_token_split(norm_text: str) -> list[str]:
    """Split normalized text on conjunctions and punctuation delimiters."""
    parts: list[list[str]] = [[]]
    for tok in norm_text.split():
        if tok in SEGMENT_DELIMITERS:
            parts.append([])
        else:
            parts[-1].append(tok)
    return [" ".join(p) for p in parts if p]


def _is_location_only_part(part: str, cfg: AppConfig) -> bool:
    """Return True if a split chunk carries only a district (no product or numbers)."""
    prods, p_notes = find_products(part, cfg)
    loc, _ = find_location(part, cfg)
    nums = extract_numbers(part)
    return loc is not None and not prods and "unknown_product" not in p_notes and not nums


def _merge_parts(parts: list[str], cfg: AppConfig) -> tuple[list[str], list[str]]:
    """Drop location-only parts into shared_locs and attach trailing non-product fragments."""
    segments: list[str] = []
    shared_locs: list[str] = []
    for part in parts:
        if _is_location_only_part(part, cfg):
            loc, _ = find_location(part, cfg)
            if loc and loc not in shared_locs:
                shared_locs.append(loc)
            continue
        prods, p_notes = find_products(part, cfg)
        # Merge product-less continuation chunks (e.g. "450 kg ready in Gonda", "150 bags available now", "share quote")
        # unless the chunk looks like an independent unknown product with both price and qty.
        if segments and not prods and ("unknown_product" not in p_notes or len(extract_numbers(part)) < 2):
            segments[-1] = f"{segments[-1]} {part}"
        else:
            segments.append(part)
    return segments, shared_locs


def split_segments(raw_text: str, cfg: AppConfig) -> tuple[list[str], list[str], list[str]]:
    """Split a message into product segments and collect any shared locations/notes."""
    notes: list[str] = []
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    # Only treat newlines as segment delimiters when at least two lines name a product.
    if len(lines) > 1 and sum(1 for ln in lines if find_products(ln, cfg)[0]) >= 2:
        raw_parts: list[str] = []
        for ln in lines:
            norm_ln = normalize(ln)
            notes.extend(norm_ln.notes)
            raw_parts.extend(_raw_token_split(norm_ln.text))
    else:
        norm = normalize(raw_text)
        notes.extend(norm.notes)
        raw_parts = _raw_token_split(norm.text)
    segments, shared_locs = _merge_parts(raw_parts, cfg)
    return segments, shared_locs, list(dict.fromkeys(notes))


def _keyword_hits(text: str, cfg: AppConfig) -> dict[str, int]:
    """Count lexicon intent keyword hits after masking composite and negated phrases."""
    masked = re.sub(
        r"(lena hai|leni hai|nahi hai|nhi hai|rate kya hai|kya hai|sahi hai|galat hai|zarurat nahi hai|band nahi hai|available\s+(?:qty|quantity|stock)|kuch\s+(?:karna|krna|karni|krni)(?:\s+hai)?|लेना है|लेनी है|नहीं है|बंद नहीं है|सही है|गलत है|क्या है)",
        " ",
        text,
    )
    buy_masked = re.sub(
        r"(?:(?:chahiye|chahie|chiye|chaiye|chye|lena|need|want|buy)\s+(?:nahi|nhi|na|not)\b|(?:nahi|nhi|na|not|don't|do\s+not|mat|नहीं|मत)\s+(?:chahiye|chahie|chiye|chaiye|chye|lena|leni|need|want|buy|send|bhej\w*|चाहिए|लेना|भेज\S*)|(?:jisko|jise|kisi\s+ko|anyone|whoever)\s+(?:chahiye|chahie|chiye|chaiye|need|want)\b|(?:चाहिए|लेना)\s+नहीं)",
        " ",
        text,
    )
    update_masked = re.sub(r"\bkuch\s+(?:karna|krna|karni|krni)(?:\s+hai)?\b", " ", text)
    hits: dict[str, int] = {}
    for intent, phrases in cfg.lexicon["intent_keywords"].items():
        if intent == "listing":
            source = masked
        elif intent == "buy":
            source = buy_masked
        elif intent == "update":
            source = update_masked
        else:
            source = text
        hits[intent] = sum(1 for p in phrases if _has_phrase(source, p.lower()))

    # Structural cues for natural price-check and availability questions ("Lucknow mein urea available hai?", "Sabse sasta DAP dikhao").
    if re.search(
        r"\b(?:what|how|share|tell|check|batao?|क्या|बता\S*)\b.*\b(?:price|rate|cost|quote|quotation|bhav|bhaav|daam|dam|रेट|भाव|कीमत)\b|\b(?:rate|price|bhav|bhaav|daam|dam|रेट|भाव|कीमत)\b.*\b(?:kya|kitne|क्या|कितने)\b",
        text,
    ):
        hits["price_check"] += 2
    if text.endswith("?") and any(w in text.split() for w in ("rate", "price", "cost", "quote", "bhav", "bhaav", "daam", "dam", "भाव", "रेट", "कीमत")):
        hits["price_check"] += 2
    if text.endswith("?") and any(_has_phrase(text, p) for p in ("available hai", "mil jayega", "hai kya", "उपलब्ध है")):
        hits["price_check"] += 3
        hits["listing"] = 0
    if any(_has_phrase(text, p) for p in ("sabse sasta", "cheapest", "lowest rate", "mere paas ka vendor", "paas ka vendor", "nearest vendor", "nazdeek")):
        hits["price_check"] += 2

    # Relative stock delta cues ("50 bag aur aa gaye", "20 bag kam kar do") signal update intent.
    if any(_has_phrase(text, p) for p in ("aur aa gaye", "aur aaye", "aur aaya", "aur aagaye", "badha do", "badha de", "badhao", "jod do", "कम कर दो", "घटा दो", "बढ़ा दो", "और आ गए", "kam kar do", "kam krdo", "kam kr do", "kam kardo", "ghata do")):
        hits["update"] += 2

    # Buyer dispatch requests ("Basti ke liye ... bhejwa/bhijwa do") when no explicit listing cue is present.
    if (
        hits["listing"] == 0
        and any(_has_phrase(buy_masked, p) for p in ("ke liye", "के लिए"))
        and any(w in text for w in ("bhejwa", "bhijwa", "भिजवा"))
    ):
        hits["buy"] += 1
    return hits


def _is_bare_yes_no(norm_text: str, cfg: AppConfig, has_entities: bool) -> Intent | None:
    """Detect yes/no only when no product, price, qty, location, or pure greeting is present."""
    if has_entities or not norm_text:
        return None
    yes_hit = any(_has_phrase(norm_text, w.lower()) for w in cfg.lexicon["yes"])
    no_hit = any(_has_phrase(norm_text, w.lower()) for w in cfg.lexicon["no"])
    if yes_hit and not no_hit:
        return "yes"
    if no_hit and not yes_hit:
        return "no"
    return None


def _score_intent(
    norm_text: str,
    cfg: AppConfig,
    has_product: bool,
    has_price: bool,
    has_qty: bool,
    has_loc: bool,
    notes: list[str],
) -> Intent:
    """Resolve the single message intent using keyword scores and domain tie-breaks."""
    if not norm_text:
        return "unknown"
    tokens = norm_text.split()
    stopwords = [w.lower() for w in cfg.lexicon["stopwords"]]
    has_entities = has_product or has_price or has_qty or has_loc

    yes_hit = any(_has_phrase(norm_text, w.lower()) for w in cfg.lexicon["yes"])
    no_hit = any(_has_phrase(norm_text, w.lower()) for w in cfg.lexicon["no"])
    if not has_entities and not yes_hit and not no_hit and any(_has_phrase(norm_text, sw) for sw in stopwords):
        return "unknown"

    hits = _keyword_hits(norm_text, cfg)
    has_question = "?" in norm_text or any(
        _has_phrase(norm_text, q) for q in ("kya", "kitne", "what", "how", "batao", "bata", "bataiye", "क्या", "कितने", "बताओ", "बताइए", "किस")
    )
    has_stock_or_listing_word = has_product or any(w in tokens for w in REMOVE_ALL_WORDS) or any(
        _has_phrase(norm_text, w) for w in ("stock", "listing", "listings", "maal", "स्टॉक", "लिस्टिंग", "माल")
    )

    negated_closure = any(_has_phrase(norm_text, p) for p in ("band nahi", "बंद नहीं", "not closed"))

    # Bare yes/no replies, plus contextual confirmations/declines that have no product/price/location.
    if not has_product and not has_price and not has_loc and not negated_closure:
        if no_hit and not yes_hit and not has_stock_or_listing_word and not has_question:
            return "no"
        has_action_verb = any(
            _has_phrase(norm_text, w)
            for w in ("update", "change", "badal", "naya rate", "revised", "ab", "sell", "bechna", "chahiye", "need", "want", "buy", "चाहिए", "अपडेट")
        )
        if yes_hit and not no_hit and not has_question and not has_action_verb:
            return "yes"
    if hits["remove"] == 0 and hits["update"] == 0 and hits["buy"] == 0 and hits["price_check"] == 0 and not negated_closure:
        yn = _is_bare_yes_no(norm_text, cfg, has_entities)
        if yn is not None:
            return yn

    # Negated closures ("band nahi hai", "बंद नहीं है", "not closed") and bare "nahi hai" without product/stock cannot remove.
    unconditional_remove_cues = (
        "hata do", "hata de", "remove", "delete", "withdraw", "inactive", "out of stock", "sold out", "khatam", "हटा", "खत्म"
    )
    has_unconditional_remove = any(_has_phrase(norm_text, p) for p in unconditional_remove_cues)
    if hits["remove"] > 0 and not negated_closure and (has_unconditional_remove or has_stock_or_listing_word):
        if any(w in tokens for w in REMOVE_ALL_WORDS):
            notes.append("remove_all")
        return "remove"

    # Update cues ("ab", "badal", "krdo", "krna hai", "price change", "ho gaya", "naya rate", "अपडेट") beat listing ("stock").
    explicit_update_cues = (
        "krdo", "kr do", "kardo", "kar do", "krna", "karna", "krni", "karni",
        "price change", "rate change", "bhav change", "stock change",
        "change", "badal", "badalna", "naya rate", "new rate", "revised",
        "कर दो", "करना है", "बदलना है", "अपडेट",
    )
    has_explicit_update = any(_has_phrase(norm_text, w) for w in explicit_update_cues)
    has_update_value = has_price or has_qty or any(n.startswith(("price_out_of_range:", "fractional_bags:")) for n in notes)
    if hits["update"] > 0 and (has_update_value or not has_product or (has_explicit_update and not has_question)):
        return "update"

    # Price check questions when no buy/listing quantity is offered.
    if hits["price_check"] > 0 and hits["buy"] == 0 and not (has_price and has_qty):
        return "price_check"

    # Strong contradiction: explicit sell verbs ("bechna", "sell", "selling") AND buy verbs together -> ambiguous.
    explicit_sell = any(_has_phrase(norm_text, w) for w in ("bechna", "becho", "sell", "selling", "बेचना"))
    if hits["buy"] > 0 and hits["listing"] > 0 and (explicit_sell or not (has_price and has_qty)):
        notes.append("ambiguous_intent")
        return "unknown"

    if hits["buy"] > 0:
        return "buy"
    if hits["listing"] > 0 and (has_product or has_price or has_qty or "pack_size_unknown" in notes):
        return "listing"

    # Implicit listing when a user supplies product + price, or shared multi-product quantity.
    if has_product and (has_price or (any(w in tokens for w in SHARED_BOTH_WORDS) and has_qty)):
        return "listing"
    return "unknown"


def _parse_single_segment(
    seg: str, cfg: AppConfig, is_buy_hint: bool, shared_notes: list[str]
) -> list[ParsedItem]:
    """Extract one or more ParsedItems from a segment, flagging shared-number ambiguity."""
    prods, p_notes = find_products(seg, cfg)
    loc, l_notes = find_location(seg, cfg)
    shared_notes.extend(p_notes)
    shared_notes.extend(l_notes)

    if len(prods) > 1:
        # Multi-product within one unsplit segment (e.g. "DAP aur urea" if merged) is ambiguous.
        price, qty, n_notes = disambiguate_numbers(seg, prods[0], cfg, is_buy=is_buy_hint)
        shared_notes.extend(n_notes)
        shared_notes.append("ambiguous_shared_fields")
        return [ParsedItem(product=p, price_per_bag=None, qty_bags=qty, location=loc) for p in prods]

    product = prods[0] if prods else None
    price, qty, n_notes = disambiguate_numbers(seg, product, cfg, is_buy=is_buy_hint)
    shared_notes.extend(n_notes)
    return [ParsedItem(product=product, price_per_bag=price, qty_bags=qty, location=loc)]


def _finalize_items(
    items: list[ParsedItem],
    shared_locs: list[str],
    intent: Intent,
    norm_text: str,
    notes: list[str],
) -> list[ParsedItem]:
    """Propagate shared locations, handle 'dono' sharing, and convert buy prices to max_price."""
    # Propagate shared or single-segment location to any item lacking its own location.
    fallback_loc = shared_locs[0] if shared_locs else next((it.location for it in items if it.location), None)
    for it in items:
        if it.location is None and fallback_loc is not None:
            it.location = fallback_loc

    # Handle E3.2: two products sharing one qty/price via "dono" or missing numbers on first item.
    if len(items) > 1:
        has_dono = any(w in norm_text.split() for w in SHARED_BOTH_WORDS)
        some_empty = any(it.price_per_bag is None and it.qty_bags is None for it in items)
        if has_dono or some_empty:
            shared_qty = next((it.qty_bags for it in items if it.qty_bags is not None), None)
            for it in items:
                if has_dono and it.qty_bags is None:
                    it.qty_bags = shared_qty
                it.price_per_bag = None
            if "ambiguous_shared_fields" not in notes:
                notes.append("ambiguous_shared_fields")

    if intent == "buy":
        for it in items:
            if it.price_per_bag is not None:
                notes.append(f"max_price:{it.price_per_bag}")
                it.price_per_bag = None
    return items


def _compute_missing_and_confidence(
    intent: Intent,
    items: list[ParsedItem],
    notes: list[str],
) -> tuple[list[MissingField], Confidence]:
    """Compute required missing fields and overall confidence score."""
    if intent in ("yes", "no"):
        return [], "high"
    if intent == "unknown":
        return [], "low"

    missing: list[MissingField] = []
    targets = items if items else [ParsedItem()]
    for it in targets:
        if intent == "listing":
            for fld, val in (("product", it.product), ("price", it.price_per_bag), ("qty", it.qty_bags)):
                if val is None and fld not in missing:
                    missing.append(fld)  # type: ignore[arg-type]
        elif intent == "update":
            if it.product is None and "product" not in missing:
                missing.append("product")
            if it.price_per_bag is None and it.qty_bags is None and "price" not in missing:
                missing.append("price")
        elif intent == "buy":
            for fld, val in (("product", it.product), ("qty", it.qty_bags)):
                if val is None and fld not in missing:
                    missing.append(fld)  # type: ignore[arg-type]
        elif intent == "price_check":
            if it.product is None and "product" not in missing:
                missing.append("product")
        elif intent == "remove":
            if "remove_all" not in notes and it.product is None and "product" not in missing:
                missing.append("product")

    if missing or "ambiguous_shared_fields" in notes or "ambiguous_intent" in notes:
        return missing, "low"
    soft_notes = {"unit assumed bags", "approximate", "fractional_rounded_down"}
    if any(n in soft_notes for n in notes):
        return missing, "medium"
    return missing, "high"


def _annotate_conversational_notes(
    norm_text: str,
    intent: Intent,
    items: list[ParsedItem],
    notes: list[str],
) -> None:
    """Attach semantic conversational tags (greetings, help, vendor inventory, stock deltas) to notes."""
    has_product = any(it.product is not None for it in items)
    has_qty = any(it.qty_bags is not None for it in items)
    has_price = any(it.price_per_bag is not None for it in items)

    if any(_has_phrase(norm_text, p) for p in ("mera stock", "meri listing", "meri listings", "mere paas kya stock", "mera current rate", "mera rate", "my stock", "my listings", "my rate", "मेरा स्टॉक", "मेरी लिस्टिंग")):
        notes.append("chat_act:my_inventory")

    m_corr = re.search(r"\b(\d+(?:\.\d+)?)\s+(?:nahi|nhi|not|no)\s+(\d+(?:\.\d+)?)\b", norm_text)
    if m_corr:
        notes.append(f"self_correct:{int(round(float(m_corr.group(2))))}")

    inc_cues = ("aur aa gaye", "aur aaye", "aur aaya", "aur aagaye", "badha do", "badha de", "badhao", "badha", "jod do", "plus", "और आ गए", "बढ़ा दो", "बढ़ा", "जोड़ दो")
    dec_cues = ("kam kar do", "kam krdo", "kam kr do", "kam kardo", "kam karo", "ghata do", "ghata de", "ghatao", "bik gaye", "कम कर दो", "घटा दो", "बिक गए")
    inc_hit = any(_has_phrase(norm_text, p) for p in inc_cues)
    dec_hit = any(_has_phrase(norm_text, p) for p in dec_cues)
    if inc_hit and dec_hit:
        notes.append("ambiguous_stock_op")
    elif inc_hit:
        notes.append("stock_delta:add" if has_qty else "ambiguous_stock_op")
    elif dec_hit:
        notes.append("stock_delta:sub" if has_qty else "ambiguous_stock_op")

    if intent == "price_check":
        if "?" in norm_text and any(_has_phrase(norm_text, p) for p in ("available hai", "mil jayega", "hai kya", "उपलब्ध है")):
            notes.append("chat_act:availability_check")
        if any(_has_phrase(norm_text, p) for p in ("sabse sasta", "cheapest", "lowest rate")):
            notes.append("chat_act:sort_cheapest")
        if any(_has_phrase(norm_text, p) for p in ("mere paas ka vendor", "paas ka vendor", "nearest vendor", "nazdeek")):
            notes.append("chat_act:sort_nearest")

    if any(_has_phrase(norm_text, p) for p in ("aur options", "more options", "dusre options", "baki options", "show more")):
        notes.append("chat_act:more_options")
    if any(_has_phrase(norm_text, p) for p in ("deal confirm", "confirm deal", "book karo", "lock deal")):
        notes.append("chat_act:confirm_deal")
    if any(_has_phrase(norm_text, p) for p in ("start again", "start over", "reset chat", "naya shuru", "dobara shuru")):
        notes.append("chat_act:start_again")
    if any(_has_phrase(norm_text, p) for p in ("dobara batao", "phir se batao", "repeat")):
        notes.append("chat_act:repeat")

    if intent == "unknown" and not has_product and not has_qty and not has_price:
        if any(_has_phrase(norm_text, p) for p in ("tum kaun ho", "aap kaun ho", "who are you", "what are you", "आप कौन हो", "तुम कौन हो")):
            notes.append("chat_act:identity")
        elif any(_has_phrase(norm_text, p) for p in ("tum kya kar sakte ho", "kya kar sakte ho", "what can you do", "kaise use karu", "how to use", "help", "madad", "मदद", "सहायता")):
            notes.append("chat_act:help")
        elif any(_has_phrase(norm_text, p) for p in ("kaise ho", "kya haal", "how are you", "kaise hain", "कैसे हो")):
            notes.append("chat_act:wellbeing")
        elif any(_has_phrase(norm_text, p) for p in ("bye", "goodbye", "alvida", "good night", "बाय")):
            notes.append("chat_act:bye")
        elif any(_has_phrase(norm_text, p) for p in ("thanks", "thank you", "shukriya", "dhanyavad", "thnx", "धन्यवाद", "शुक्रिया")):
            notes.append("chat_act:thanks")
        elif any(_has_phrase(norm_text, p) for p in ("hello", "hi", "hey", "hlo", "namaste", "नमस्ते", "good morning", "good evening")):
            notes.append("chat_act:greeting")


def parse_message(raw: str, cfg: AppConfig) -> ParsedMessage:
    """Parse a raw WhatsApp-style message into the canonical ParsedMessage contract."""
    language = detect_language(raw)
    if not raw or not raw.strip():
        return ParsedMessage(raw=raw, language=language, intent="unknown", items=[], confidence="low")

    segments, shared_locs, notes = split_segments(raw, cfg)
    norm_full = normalize(raw)
    if not norm_full.text:
        return ParsedMessage(raw=raw, language=language, intent="unknown", items=[], confidence="low", notes=notes)

    is_buy_hint = bool(re.search(r"\b(?:chahiye|chahie|chiye|chaiye|chye|need|want|buy|order|kharidna|arrange|require)\b", norm_full.text)) and not re.search(r"(?:chahiye|need|want|buy)\s+(?:nahi|nhi|na|not)", norm_full.text)
    items: list[ParsedItem] = []
    for seg in segments:
        items.extend(_parse_single_segment(seg, cfg, is_buy_hint, notes))

    # Drop completely empty placeholder items if no entities exist anywhere.
    items = [
        it for it in items
        if any(v is not None for v in (it.product, it.price_per_bag, it.qty_bags, it.location))
    ]

    has_product = any(it.product is not None for it in items)
    has_price = any(it.price_per_bag is not None for it in items)
    has_qty = any(it.qty_bags is not None for it in items)
    has_loc = bool(shared_locs) or any(it.location is not None for it in items)

    intent = _score_intent(norm_full.text, cfg, has_product, has_price, has_qty, has_loc, notes)
    if not items and shared_locs and intent not in ("yes", "no", "unknown"):
        items = [ParsedItem(location=loc) for loc in shared_locs]
    items = _finalize_items(items, shared_locs, intent, norm_full.text, notes)
    _annotate_conversational_notes(norm_full.text, intent, items, notes)
    missing, confidence = _compute_missing_and_confidence(intent, items, notes)

    dedup_notes = list(dict.fromkeys(notes))
    return ParsedMessage(
        raw=raw,
        language=language,
        intent=intent,
        items=items,
        confidence=confidence,
        missing=missing,
        notes=dedup_notes,
    )
