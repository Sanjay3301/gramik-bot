"""Tests for static JSON config loading and strict validation (Phase 0)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from gramik.config import DEFAULT_CONFIG_DIR, ConfigError, load_config


def _copy_valid_config(tmp_path: Path) -> Path:
    """Copy the real config directory into tmp_path so tests can mutate one file safely."""
    dest = tmp_path / "config"
    shutil.copytree(DEFAULT_CONFIG_DIR, dest)
    return dest


def test_load_valid_config_products_and_packs() -> None:
    """Valid config loads all 5 products with product-specific bag weights."""
    cfg = load_config()
    assert set(cfg.products.keys()) == {"dap", "urea", "mop", "ssp", "npk"}
    assert cfg.products["dap"].pack_kg == 50
    assert cfg.products["urea"].pack_kg == 45
    assert cfg.products["mop"].pack_kg == 50
    assert cfg.products["ssp"].pack_kg == 50
    assert cfg.products["npk"].pack_kg == 50
    assert cfg.settings.listing_expiry_hours == 72
    assert cfg.settings.reminder_hours == 48
    assert cfg.settings.outlier_threshold == 0.20


def test_every_district_cluster_exists() -> None:
    """Every district in locations.json must map to a valid cluster in clusters.json."""
    cfg = load_config()
    assert len(cfg.locations) >= 25
    assert len(cfg.clusters) == 8
    for loc in cfg.locations.values():
        assert loc.cluster in cfg.clusters


def test_malformed_json_raises_with_filename(tmp_path: Path) -> None:
    """E0.1: Malformed JSON fails loudly and includes the offending filename."""
    cfg_dir = _copy_valid_config(tmp_path)
    (cfg_dir / "products.json").write_text("{bad json", encoding="utf-8")

    with pytest.raises(ConfigError) as exc_info:
        load_config(cfg_dir)
    assert "products.json" in str(exc_info.value)


def test_missing_required_key_raises_with_file_and_key(tmp_path: Path) -> None:
    """E0.1: Missing required key names both the config file and missing key."""
    cfg_dir = _copy_valid_config(tmp_path)
    products = json.loads((cfg_dir / "products.json").read_text(encoding="utf-8"))
    del products["dap"]["pack_kg"]
    (cfg_dir / "products.json").write_text(json.dumps(products), encoding="utf-8")

    with pytest.raises(ConfigError) as exc_info:
        load_config(cfg_dir)
    msg = str(exc_info.value)
    assert "products.json" in msg
    assert "pack_kg" in msg


def test_duplicate_alias_within_products_raises(tmp_path: Path) -> None:
    """E0.2: Two products sharing an alias fail validation at load time."""
    cfg_dir = _copy_valid_config(tmp_path)
    products = json.loads((cfg_dir / "products.json").read_text(encoding="utf-8"))
    products["urea"]["aliases"].append("  DAP  ")
    (cfg_dir / "products.json").write_text(json.dumps(products), encoding="utf-8")

    with pytest.raises(ConfigError) as exc_info:
        load_config(cfg_dir)
    assert "dap" in str(exc_info.value).lower()


def test_duplicate_alias_between_product_and_location_raises(tmp_path: Path) -> None:
    """E0.2: A product and a district sharing an alias fail validation."""
    cfg_dir = _copy_valid_config(tmp_path)
    locations = json.loads((cfg_dir / "locations.json").read_text(encoding="utf-8"))
    locations["lucknow"]["aliases"].append("dap")
    (cfg_dir / "locations.json").write_text(json.dumps(locations), encoding="utf-8")

    with pytest.raises(ConfigError) as exc_info:
        load_config(cfg_dir)
    assert "dap" in str(exc_info.value).lower()


def test_aliases_normalized_at_load(tmp_path: Path) -> None:
    """E0.3: Uppercase and stray spaces in aliases are normalized when loaded."""
    cfg_dir = _copy_valid_config(tmp_path)
    locations = json.loads((cfg_dir / "locations.json").read_text(encoding="utf-8"))
    locations["barabanki"]["aliases"].append("  Bara   BANKI  New ")
    (cfg_dir / "locations.json").write_text(json.dumps(locations), encoding="utf-8")

    cfg = load_config(cfg_dir)
    assert "bara banki new" in cfg.locations["barabanki"].aliases
    assert cfg.location_alias_map["bara banki new"] == "barabanki"


def test_district_unknown_cluster_raises(tmp_path: Path) -> None:
    """E0.4: District referencing a nonexistent cluster raises ConfigError."""
    cfg_dir = _copy_valid_config(tmp_path)
    locations = json.loads((cfg_dir / "locations.json").read_text(encoding="utf-8"))
    locations["barabanki"]["cluster"] = "nonexistent_cluster"
    (cfg_dir / "locations.json").write_text(json.dumps(locations), encoding="utf-8")

    with pytest.raises(ConfigError) as exc_info:
        load_config(cfg_dir)
    msg = str(exc_info.value)
    assert "nonexistent_cluster" in msg
    assert "locations.json" in msg
