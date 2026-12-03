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
KG_UNITS: frozenset[str] = frozenset({"kg", "kilo", "किलो"})
QUINTAL_UNITS: frozenset[str] = frozenset({"quintal", "qtl", "क्विंटल"})
TON_UNITS: frozenset[str] = frozenset({"ton", "tonne", "टन"})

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
BUY_HINT_WORDS: frozenset[str] = frozenset(
    {"chahiye", "chahie", "chiye", "chaiye", "chye", "need", "want", "buy", "order", "kharidna", "lena", "leni", "चाहिए", "लेना"}
)
COMMON_NON_ENTITY_WORDS: frozenset[str] = frozenset(
    {
        "aur", "and", "se", "ke", "ka", "ki", "ko", "par", "pe", "tak", "hai", "hain",
        "ho", "gaya", "kar", "do", "bhej", "hisab", "dono", "sab", "ab", "naya", "new",
        "in", "at", "to", "from", "for", "of", "the", "is", "what", "kitne", "kya",
        "rate", "bhav", "bhaav", "price", "stock", "available", "bag", "bags", "bori",
        "bora", "katta", "kg", "kilo", "quintal", "qtl", "ton", "tonne", "per",
    }
)


@dataclass
class _NumCandidate:
    """Internal representation of a numeric token and its surrounding unit/markers."""

    idx: int
    value: float
    unit: str | None
    is_per_kg_price: bool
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


def _match_aliases(
    tokens: list[str],
    alias_map: dict[str, str],
    non_entity: set[str],
) -> list[str]:
    """Match multi-word and single-token aliases, falling back to RapidFuzz >= threshold."""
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
    matched = _match_aliases(norm.tokens, cfg.product_alias_map, non_entity)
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
    """Extract the first UP district matched above threshold, noting multiple districts."""
    norm = _ensure_norm(text)
    non_entity = _non_entity_vocab(cfg) | set(cfg.product_alias_map.keys())
    matched = _match_aliases(norm.tokens, cfg.location_alias_map, non_entity)
    if not matched:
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
        is_per_bag = unit_tail in {"/bag", "per bag"}
        has_price_marker = (
            prev_tok in PRICE_PREFIX_MARKERS
            or next_tok in PRICE_POST_MARKERS
            or next_two in PRICE_POST_MARKERS
            or is_per_bag
            or is_per_kg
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
                is_per_bag_marker=is_per_bag,
                has_price_marker=has_price_marker,
                near_buy_word=near_buy or near_stock,
            )
        )
    return candidates


def _convert_qty_to_bags(cand: _NumCandidate, pack_kg: int, notes: list[str]) -> int | None:
    """Convert a quantity candidate to whole bags, enforcing >0 and reasonable bounds."""
    val = cand.value
    if val <= 0:
        notes.append("invalid_qty")
        return None
    if cand.unit in QUINTAL_UNITS:
        bags = math.floor(val * 100 / pack_kg)
    elif cand.unit in TON_UNITS:
        bags = math.floor(val * 1000 / pack_kg)
    elif cand.unit in KG_UNITS:
        bags = math.floor(val / pack_kg)
    else:
        if val != math.floor(val):
            notes.append("fractional_rounded_down")
        bags = math.floor(val)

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
    cands: list[_NumCandidate], pack_kg: int, notes: list[str], used: set[int]
) -> int | None:
    """Resolve the first number carrying an explicit quantity unit (skipping pack size/per-kg)."""
    has_bag_qty = any(c.unit in (BAG_UNITS | QUINTAL_UNITS | TON_UNITS) for c in cands)
    for c in cands:
        if c.is_per_kg_price or c.is_per_bag_marker:
            continue
        if c.unit in (BAG_UNITS | QUINTAL_UNITS | TON_UNITS):
            used.add(c.idx)
            return _convert_qty_to_bags(c, pack_kg, notes)
        if c.unit in KG_UNITS and not (has_bag_qty and c.value == pack_kg):
            used.add(c.idx)
            return _convert_qty_to_bags(c, pack_kg, notes)
    return None


def _extract_explicit_price(
    cands: list[_NumCandidate],
    product: str | None,
    pack_kg: int,
    cfg: AppConfig,
    notes: list[str],
    used: set[int],
) -> int | None:
    """Resolve the first number carrying an explicit per-kg or currency/price marker."""
    for c in cands:
        if c.idx in used:
            continue
        if c.is_per_kg_price:
            used.add(c.idx)
            converted = int(round(c.value * pack_kg))
            if _in_bag_price_range(converted, product, cfg):
                return converted
            notes.append(f"price_out_of_range:{converted}")
            return None
        if c.has_price_marker:
            used.add(c.idx)
            if _in_bag_price_range(c.value, product, cfg):
                return int(round(c.value))
            if not c.is_per_bag_marker and PER_KG_MIN <= c.value <= PER_KG_MAX and _in_bag_price_range(c.value * pack_kg, product, cfg):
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
    pack_kg = cfg.products[product].pack_kg if product and product in cfg.products else 50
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
        elif price is None and PER_KG_MIN <= c.value <= PER_KG_MAX and _in_bag_price_range(c.value * pack_kg, product, cfg):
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
    """Drop location-only trailing/leading parts into shared_locs and merge weak fragments."""
    segments: list[str] = []
    shared_locs: list[str] = []
    for part in parts:
        if _is_location_only_part(part, cfg):
            loc, _ = find_location(part, cfg)
            if loc and loc not in shared_locs:
                shared_locs.append(loc)
            continue
        prods, p_notes = find_products(part, cfg)
        nums = extract_numbers(part)
        # Merge trailing verb/noise fragments (e.g. "hai bhi" in "DAP chahiye aur hai bhi").
        if segments and not prods and "unknown_product" not in p_notes and not nums:
            segments[-1] = f"{segments[-1]} aur {part}"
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
    """Count lexicon intent keyword hits after masking composite phrases that include 'hai'."""
    masked = re.sub(
        r"(lena hai|leni hai|nahi hai|nhi hai|rate kya hai|kya hai|sahi hai|galat hai|लेना है|लेनी है|नहीं है|सही है|गलत है|क्या है)",
        " ",
        text,
    )
    hits: dict[str, int] = {}
    for intent, phrases in cfg.lexicon["intent_keywords"].items():
        source = text if intent != "listing" else masked
        hits[intent] = sum(1 for p in phrases if _has_phrase(source, p.lower()))

    # Structural cues for natural price-check questions ("what is DAP price in Lucknow").
    if re.search(r"\bwhat\b.*\b(price|rate)\b|\bkya\b.*\b(rate|price|bhav|bhaav)\b|\bkitne\b.*\b(ka|rs|rupay)\b", text):
        hits["price_check"] += 2
    if text.endswith("?") and any(w in text.split() for w in ("rate", "price", "bhav", "bhaav", "भाव", "रेट")):
        hits["price_check"] += 2
    return hits


def _is_bare_yes_no(norm_text: str, cfg: AppConfig, has_entities: bool) -> Intent | None:
    """Detect yes/no only when no product, price, qty, location, or greeting is present."""
    if has_entities or not norm_text:
        return None
    if any(_has_phrase(norm_text, w.lower()) for w in cfg.lexicon["stopwords"]):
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
    if not has_entities and any(_has_phrase(norm_text, sw) for sw in stopwords):
        return "unknown"

    hits = _keyword_hits(norm_text, cfg)
    if hits["remove"] == 0 and hits["update"] == 0 and hits["buy"] == 0 and hits["price_check"] == 0:
        yn = _is_bare_yes_no(norm_text, cfg, has_entities)
        if yn is not None:
            return yn

    # Remove beats listing even when "hai" appears in "nahi hai".
    if hits["remove"] > 0:
        if any(w in tokens for w in REMOVE_ALL_WORDS):
            notes.append("remove_all")
        return "remove"

    # Update cues ("ab", "badal", "ho gaya", "naya rate") beat listing ("stock") on partial changes.
    if hits["update"] > 0 and (has_price or has_qty or not has_product):
        return "update"

    # Price check questions when no buy/listing quantity is offered.
    if hits["price_check"] > 0 and hits["buy"] == 0 and not (has_price and has_qty):
        return "price_check"

    # Conflicting buy and listing words without strong numeric disambiguation -> ask user.
    if hits["buy"] > 0 and hits["listing"] > 0 and not (has_price and has_qty):
        notes.append("ambiguous_intent")
        return "unknown"

    if hits["buy"] > 0:
        return "buy"
    if hits["listing"] > 0 and (has_product or has_price or has_qty):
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


def parse_message(raw: str, cfg: AppConfig) -> ParsedMessage:
    """Parse a raw WhatsApp-style message into the canonical ParsedMessage contract."""
    language = detect_language(raw)
    if not raw or not raw.strip():
        return ParsedMessage(raw=raw, language=language, intent="unknown", items=[], confidence="low")

    segments, shared_locs, notes = split_segments(raw, cfg)
    norm_full = normalize(raw)
    if not norm_full.text:
        return ParsedMessage(raw=raw, language=language, intent="unknown", items=[], confidence="low", notes=notes)

    is_buy_hint = any(_has_phrase(norm_full.text, w.lower()) for w in cfg.lexicon["intent_keywords"]["buy"])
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
    items = _finalize_items(items, shared_locs, intent, norm_full.text, notes)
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
