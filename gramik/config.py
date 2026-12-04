"""Load and strictly validate static JSON configuration files."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"

REQUIRED_PRODUCT_KEYS = ("display", "pack_kg", "aliases", "price_range_per_bag")
REQUIRED_LOCATION_KEYS = ("display", "aliases", "lat", "lon", "cluster")
REQUIRED_CLUSTER_KEYS = ("display", "hub", "nearest")
REQUIRED_LEXICON_KEYS = (
    "intent_keywords",
    "number_words",
    "units",
    "price_markers",
    "yes",
    "no",
    "stopwords",
)
REQUIRED_INTENTS = ("listing", "buy", "price_check", "remove", "update")
REQUIRED_UNITS = ("bag", "kg", "quintal", "ton")
REQUIRED_LANGUAGES = ("hi", "hinglish", "en")


class ConfigError(ValueError):
    """Raised when a configuration file is malformed or fails validation."""


@dataclass(frozen=True)
class ProductSpec:
    """Normalized catalog specification for a single product."""

    key: str
    display: str
    pack_kg: int
    aliases: tuple[str, ...]
    price_range_per_bag: tuple[int, int]


@dataclass(frozen=True)
class LocationSpec:
    """Normalized district specification with cluster assignment."""

    key: str
    display: str
    aliases: tuple[str, ...]
    lat: float
    lon: float
    cluster: str


@dataclass(frozen=True)
class ClusterSpec:
    """Static trading cluster specification."""

    key: str
    display: str
    hub: str
    nearest: tuple[str, ...]


@dataclass(frozen=True)
class TradingSettings:
    """Configurable expiry, outlier, matching, and rate-limit rules."""

    listing_expiry_hours: int = 72
    reminder_hours: int = 48
    pending_ttl_minutes: int = 10
    reservation_ttl_minutes: int = 10
    outlier_threshold: float = 0.20
    min_outlier_peers: int = 3
    max_price_per_bag: int = 50_000
    max_stock_bags: int = 100_000
    max_split_vendors: int = 3
    weight_price: float = 0.50
    weight_distance: float = 0.30
    weight_stock: float = 0.20
    rate_limit_per_min: int = 20


@dataclass(frozen=True)
class AppConfig:
    """Immutable bundle of all validated runtime configuration."""

    products: dict[str, ProductSpec]
    locations: dict[str, LocationSpec]
    clusters: dict[str, ClusterSpec]
    lexicon: dict[str, Any]
    templates: dict[str, dict[str, str]]
    product_alias_map: dict[str, str]
    location_alias_map: dict[str, str]
    settings: TradingSettings = TradingSettings()


def _normalize_alias(raw: str) -> str:
    """Collapse stray whitespace and lowercase so alias matching is uniform."""
    return " ".join(raw.strip().lower().split())


def _read_json(path: Path) -> dict[str, Any]:
    """Read a UTF-8 JSON object from disk, failing loudly on parse or type errors."""
    if not path.exists():
        raise ConfigError(f"Missing required config file: {path.name}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"Malformed JSON in {path.name}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"Top-level JSON in {path.name} must be an object")
    return data


def _require_keys(obj: dict[str, Any], keys: tuple[str, ...], context: str) -> None:
    """Ensure all required keys exist in a config dictionary."""
    for key in keys:
        if key not in obj:
            raise ConfigError(f"Missing required key '{key}' in {context}")


def _validate_products(raw: dict[str, Any]) -> tuple[dict[str, ProductSpec], dict[str, str]]:
    """Parse products.json and reject missing fields or duplicate aliases."""
    products: dict[str, ProductSpec] = {}
    alias_map: dict[str, str] = {}
    for key, entry in raw.items():
        if not isinstance(entry, dict):
            raise ConfigError(f"Entry '{key}' in products.json must be an object")
        _require_keys(entry, REQUIRED_PRODUCT_KEYS, f"products.json -> '{key}'")
        price_range = entry["price_range_per_bag"]
        if not isinstance(price_range, list) or len(price_range) != 2 or price_range[0] >= price_range[1]:
            raise ConfigError(f"Invalid 'price_range_per_bag' in products.json -> '{key}'")
        norm_aliases = _register_aliases(entry["aliases"], key, "products.json", alias_map)
        pack_kg = int(entry["pack_kg"])
        if pack_kg <= 0:
            raise ConfigError(f"Invalid 'pack_kg' in products.json -> '{key}': must be > 0")
        products[key] = ProductSpec(
            key=key,
            display=str(entry["display"]),
            pack_kg=pack_kg,
            aliases=norm_aliases,
            price_range_per_bag=(int(price_range[0]), int(price_range[1])),
        )
    return products, alias_map


def _register_aliases(
    raw_aliases: Any, owner_key: str, filename: str, alias_map: dict[str, str]
) -> tuple[str, ...]:
    """Normalize aliases and raise ConfigError if another entity already owns one."""
    if not isinstance(raw_aliases, list) or not raw_aliases:
        raise ConfigError(f"Key 'aliases' must be a non-empty list in {filename} -> '{owner_key}'")
    cleaned: list[str] = []
    for raw_alias in raw_aliases:
        norm = _normalize_alias(str(raw_alias))
        if not norm:
            raise ConfigError(f"Blank alias in {filename} -> '{owner_key}'")
        if norm in alias_map and alias_map[norm] != owner_key:
            raise ConfigError(
                f"Duplicate alias '{norm}' in {filename}: used by '{alias_map[norm]}' and '{owner_key}'"
            )
        alias_map[norm] = owner_key
        if norm not in cleaned:
            cleaned.append(norm)
    return tuple(cleaned)


def _validate_locations(
    raw: dict[str, Any], clusters: dict[str, ClusterSpec]
) -> tuple[dict[str, LocationSpec], dict[str, str]]:
    """Parse locations.json, normalize aliases, and check cluster foreign keys."""
    locations: dict[str, LocationSpec] = {}
    alias_map: dict[str, str] = {}
    for key, entry in raw.items():
        if not isinstance(entry, dict):
            raise ConfigError(f"Entry '{key}' in locations.json must be an object")
        _require_keys(entry, REQUIRED_LOCATION_KEYS, f"locations.json -> '{key}'")
        cluster_id = str(entry["cluster"])
        if cluster_id not in clusters:
            raise ConfigError(
                f"Unknown cluster '{cluster_id}' for location '{key}' in locations.json (key 'cluster')"
            )
        norm_aliases = _register_aliases(entry["aliases"], key, "locations.json", alias_map)
        locations[key] = LocationSpec(
            key=key,
            display=str(entry["display"]),
            aliases=norm_aliases,
            lat=float(entry["lat"]),
            lon=float(entry["lon"]),
            cluster=cluster_id,
        )
    return locations, alias_map


def _validate_clusters(raw: dict[str, Any]) -> dict[str, ClusterSpec]:
    """Parse clusters.json and verify cross-references among clusters."""
    clusters: dict[str, ClusterSpec] = {}
    for key, entry in raw.items():
        if not isinstance(entry, dict):
            raise ConfigError(f"Entry '{key}' in clusters.json must be an object")
        _require_keys(entry, REQUIRED_CLUSTER_KEYS, f"clusters.json -> '{key}'")
        nearest = entry["nearest"]
        if not isinstance(nearest, list):
            raise ConfigError(f"Key 'nearest' must be a list in clusters.json -> '{key}'")
        clusters[key] = ClusterSpec(
            key=key,
            display=str(entry["display"]),
            hub=str(entry["hub"]),
            nearest=tuple(str(c) for c in nearest),
        )
    for key, spec in clusters.items():
        for neighbour in spec.nearest:
            if neighbour not in clusters:
                raise ConfigError(
                    f"Unknown nearest cluster '{neighbour}' in clusters.json -> '{key}'"
                )
    return clusters


def _validate_cross_references(
    clusters: dict[str, ClusterSpec],
    locations: dict[str, LocationSpec],
    product_aliases: dict[str, str],
    location_aliases: dict[str, str],
) -> None:
    """Catch cluster hubs missing from locations.json and product/location alias collisions."""
    for key, spec in clusters.items():
        if spec.hub not in locations:
            raise ConfigError(f"Unknown hub '{spec.hub}' in clusters.json -> '{key}'")
    shared = set(product_aliases) & set(location_aliases)
    if shared:
        alias = sorted(shared)[0]
        raise ConfigError(
            f"Duplicate alias '{alias}' shared between products.json ('{product_aliases[alias]}') "
            f"and locations.json ('{location_aliases[alias]}')"
        )


def _validate_lexicon(raw: dict[str, Any]) -> dict[str, Any]:
    """Ensure lexicon.json has all required sections and normalized string lists."""
    _require_keys(raw, REQUIRED_LEXICON_KEYS, "lexicon.json")
    _require_keys(raw["intent_keywords"], REQUIRED_INTENTS, "lexicon.json -> 'intent_keywords'")
    _require_keys(raw["units"], REQUIRED_UNITS, "lexicon.json -> 'units'")
    return raw


def _validate_templates(raw: dict[str, Any]) -> dict[str, dict[str, str]]:
    """Ensure every template provides hi, hinglish, and en translations."""
    validated: dict[str, dict[str, str]] = {}
    for tpl_id, langs in raw.items():
        if not isinstance(langs, dict):
            raise ConfigError(f"Entry '{tpl_id}' in templates.json must be an object")
        _require_keys(langs, REQUIRED_LANGUAGES, f"templates.json -> '{tpl_id}'")
        validated[tpl_id] = {lang: str(langs[lang]) for lang in REQUIRED_LANGUAGES}
    return validated


def _validate_settings(raw: dict[str, Any] | None) -> TradingSettings:
    """Parse and validate optional settings.json, preserving safe defaults when absent."""
    if raw is None:
        return TradingSettings()
    defaults = TradingSettings()
    s = TradingSettings(
        listing_expiry_hours=int(raw.get("listing_expiry_hours", defaults.listing_expiry_hours)),
        reminder_hours=int(raw.get("reminder_hours", defaults.reminder_hours)),
        pending_ttl_minutes=int(raw.get("pending_ttl_minutes", defaults.pending_ttl_minutes)),
        reservation_ttl_minutes=int(raw.get("reservation_ttl_minutes", defaults.reservation_ttl_minutes)),
        outlier_threshold=float(raw.get("outlier_threshold", defaults.outlier_threshold)),
        min_outlier_peers=int(raw.get("min_outlier_peers", defaults.min_outlier_peers)),
        max_price_per_bag=int(raw.get("max_price_per_bag", defaults.max_price_per_bag)),
        max_stock_bags=int(raw.get("max_stock_bags", defaults.max_stock_bags)),
        max_split_vendors=int(raw.get("max_split_vendors", defaults.max_split_vendors)),
        weight_price=float(raw.get("weight_price", defaults.weight_price)),
        weight_distance=float(raw.get("weight_distance", defaults.weight_distance)),
        weight_stock=float(raw.get("weight_stock", defaults.weight_stock)),
        rate_limit_per_min=int(raw.get("rate_limit_per_min", defaults.rate_limit_per_min)),
    )
    if s.listing_expiry_hours <= 0 or s.reminder_hours <= 0 or s.pending_ttl_minutes <= 0 or s.reservation_ttl_minutes <= 0:
        raise ConfigError("All expiry and TTL durations in settings.json must be > 0")
    if s.outlier_threshold <= 0 or s.outlier_threshold >= 1:
        raise ConfigError("outlier_threshold in settings.json must be between 0 and 1")
    if s.max_split_vendors < 2:
        raise ConfigError("max_split_vendors in settings.json must be >= 2")
    weight_sum = s.weight_price + s.weight_distance + s.weight_stock
    if abs(weight_sum - 1.0) > 1e-6:
        raise ConfigError(f"Matching weights in settings.json must sum to 1.0 (got {weight_sum})")
    return s


def load_config(config_dir: Path | str | None = None) -> AppConfig:
    """Load and validate all JSON config files from config_dir."""
    base = Path(config_dir) if config_dir is not None else DEFAULT_CONFIG_DIR
    products_raw = _read_json(base / "products.json")
    locations_raw = _read_json(base / "locations.json")
    clusters_raw = _read_json(base / "clusters.json")
    lexicon_raw = _read_json(base / "lexicon.json")
    templates_raw = _read_json(base / "templates.json")
    settings_path = base / "settings.json"
    settings_raw = _read_json(settings_path) if settings_path.exists() else None

    products, product_aliases = _validate_products(products_raw)
    clusters = _validate_clusters(clusters_raw)
    locations, location_aliases = _validate_locations(locations_raw, clusters)
    _validate_cross_references(clusters, locations, product_aliases, location_aliases)
    lexicon = _validate_lexicon(lexicon_raw)
    templates = _validate_templates(templates_raw)
    settings = _validate_settings(settings_raw)

    return AppConfig(
        products=products,
        locations=locations,
        clusters=clusters,
        lexicon=lexicon,
        templates=templates,
        product_alias_map=product_aliases,
        location_alias_map=location_aliases,
        settings=settings,
    )
