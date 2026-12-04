"""Multilingual short template rendering and match/option formatters."""

from __future__ import annotations

from gramik.config import AppConfig
from gramik.matcher import MatchOption, SplitLeg
from gramik.models import Language


def render(
    template_id: str,
    lang: Language,
    cfg: AppConfig,
    **kwargs: object,
) -> str:
    """Render a template in the target language, collapsing blank extra lines."""
    entry = cfg.templates[template_id]
    pattern = entry.get(lang) or entry["hinglish"]
    text = pattern.format(**kwargs).strip()
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return "\n".join(lines[:3])


def product_display(product: str, cfg: AppConfig) -> str:
    """Return human-readable product name."""
    return cfg.products[product].display if product in cfg.products else product.upper()


def location_display(district: str, cfg: AppConfig) -> str:
    """Return human-readable district name."""
    return cfg.locations[district].display if district in cfg.locations else district.title()


def cluster_display(cluster: str, cfg: AppConfig) -> str:
    """Return human-readable cluster name."""
    return cfg.clusters[cluster].display if cluster in cfg.clusters else cluster.title()


def format_options_line(options: list[MatchOption], cfg: AppConfig, pack_kg: int = 50) -> str:
    """Format up to 3 anonymous match options onto one compact line with ₹/kg and product pack_kg stock."""
    parts: list[str] = []
    for idx, opt in enumerate(options, start=1):
        loc = location_display(opt.district, cfg)
        per_kg = round(opt.price_per_bag / pack_kg, 2)
        parts.append(
            f"({idx}) {loc} ₹{per_kg:g}/kg (₹{opt.price_per_bag}/{pack_kg}kg bag, {opt.available_bags} bag / {opt.available_bags * pack_kg}kg, {opt.reason})"
        )
    return " | ".join(parts)


def format_split_legs(legs: list[SplitLeg], cfg: AppConfig, pack_kg: int = 50) -> str:
    """Format split-plan legs onto one compact line without revealing vendor names."""
    parts = [
        f"{location_display(leg.district, cfg)} {leg.bags} bag ({leg.bags * pack_kg}kg) @₹{round(leg.price_per_bag / pack_kg, 2):g}/kg"
        for leg in legs
    ]
    return " + ".join(parts)
