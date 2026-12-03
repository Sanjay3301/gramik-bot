"""Shared dataclasses defining the parser output contract."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

Language = Literal["hi", "hinglish", "en"]
Intent = Literal[
    "listing",
    "update",
    "remove",
    "buy",
    "price_check",
    "yes",
    "no",
    "unknown",
]
Confidence = Literal["high", "medium", "low"]
MissingField = Literal["product", "price", "qty", "location"]


@dataclass
class ParsedItem:
    """One extracted product offer or request from a user message."""

    product: str | None = None
    price_per_bag: int | None = None
    qty_bags: int | None = None
    location: str | None = None


@dataclass
class ParsedMessage:
    """Canonical output contract consumed by chat, board, and matcher modules."""

    raw: str
    language: Language
    intent: Intent
    items: list[ParsedItem] = field(default_factory=list)
    confidence: Confidence = "low"
    missing: list[MissingField] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
