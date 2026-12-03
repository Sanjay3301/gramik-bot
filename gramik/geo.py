"""Geographic distance and static cluster lookup helpers."""

from __future__ import annotations

import math

from gramik.config import AppConfig

EARTH_RADIUS_KM = 6371.0


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute great-circle distance in kilometers between two lat/lon points."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lam = math.radians(lon2 - lon1)
    a = math.sin(d_phi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lam / 2.0) ** 2
    return 2.0 * EARTH_RADIUS_KM * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def distance_between_districts(district_a: str, district_b: str, cfg: AppConfig) -> float:
    """Return haversine distance in km between two configured UP districts."""
    if district_a not in cfg.locations:
        raise ValueError(f"Unknown district '{district_a}'")
    if district_b not in cfg.locations:
        raise ValueError(f"Unknown district '{district_b}'")
    if district_a == district_b:
        return 0.0
    loc_a = cfg.locations[district_a]
    loc_b = cfg.locations[district_b]
    return haversine_km(loc_a.lat, loc_a.lon, loc_b.lat, loc_b.lon)


def cluster_of(district: str, cfg: AppConfig) -> str:
    """Return the cluster key for a district, raising ValueError if unknown."""
    if district not in cfg.locations:
        raise ValueError(f"Unknown district '{district}' is not in any cluster")
    return cfg.locations[district].cluster


def nearest_clusters(cluster: str, cfg: AppConfig) -> list[str]:
    """Return all other clusters sorted by hub-to-hub haversine distance."""
    if cluster not in cfg.clusters:
        raise ValueError(f"Unknown cluster '{cluster}'")
    hub_a = cfg.clusters[cluster].hub
    others = [key for key in cfg.clusters if key != cluster]
    others.sort(key=lambda key: (distance_between_districts(hub_a, cfg.clusters[key].hub, cfg), key))
    return others
