"""Optional non-binding vendor price suggestion based on cluster median."""

from __future__ import annotations

import sqlite3
import statistics
from datetime import datetime, timezone

from gramik.board import OUTLIER_THRESHOLD
from gramik.config import AppConfig
from gramik.db import utc_now_iso
from gramik.models import Language
from gramik.templates import product_display

SUGGEST_MIN_PEERS = 3
SUGGEST_DIFF_THRESHOLD = 0.05

SUGGEST_TEMPLATES: dict[Language, str] = {
    "hi": "क्लस्टर में अभी {product} ~₹{median}। यही रखना है?",
    "hinglish": "Cluster me abhi {product} ~₹{median}. Rakhna hai?",
    "en": "Cluster median for {product} is ~₹{median}. Keep yours?",
}


def suggest_price_hint(
    conn: sqlite3.Connection,
    product: str,
    posted_price: int,
    cluster: str,
    vendor_id: str,
    lang: Language,
    cfg: AppConfig,
    now: datetime | None = None,
) -> str | None:
    """Return a short median-only hint if >5% away from >=3 peers, never overriding outlier (>20%)."""
    dt = now if now is not None else datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    now_iso = utc_now_iso(dt)

    rows = conn.execute(
        """
        SELECT price_per_bag FROM listings
        WHERE cluster = ? AND product = ? AND status = 'active'
          AND expires_at > ? AND vendor_id != ?
        """,
        (cluster, product, now_iso, vendor_id),
    ).fetchall()
    peer_prices = [int(r["price_per_bag"]) for r in rows]
    if len(peer_prices) < SUGGEST_MIN_PEERS:
        return None

    med = float(statistics.median(peer_prices))
    rel_diff = abs(posted_price - med) / med
    # Stay silent within +/-5% and never mask an outlier warning.
    if rel_diff <= SUGGEST_DIFF_THRESHOLD or rel_diff > cfg.settings.outlier_threshold:
        return None

    med_rounded = int(round(med))
    return SUGGEST_TEMPLATES[lang].format(product=product_display(product, cfg), median=med_rounded)
