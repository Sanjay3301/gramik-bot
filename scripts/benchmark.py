"""Local latency benchmark using time.perf_counter across parsing, matching, and end-to-end chat."""

from __future__ import annotations

import os
import platform
import statistics
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from gramik.chat import handle_message
from gramik.config import load_config
from gramik.matcher import MatchRequest, match_request
from gramik.parser import parse_message
from scripts.seed_demo import reset_demo_db


def _summary(samples_ms: list[float]) -> dict[str, float]:
    ordered = sorted(samples_ms)
    p95_idx = min(len(ordered) - 1, int(0.95 * len(ordered)))
    return {
        "n": len(samples_ms),
        "avg_ms": statistics.mean(samples_ms),
        "median_ms": statistics.median(samples_ms),
        "p95_ms": ordered[p95_idx],
    }


def run_benchmarks(n_parse: int = 1000, n_match: int = 500, n_e2e: int = 300) -> None:
    cfg = load_config()
    messages = [
        "DAP 1350 me 200 bag hai, Barabanki",
        "400 kg DAP chahiye Lucknow",
        "DAP 1350 me 200 bag, urea 270 me 100 bag aur NPK 1450 me 50 bag hai Lucknow.",
        "यूरिया का भाव क्या है?",
        "SSP ab 455 kar do",
    ]

    parse_samples: list[float] = []
    for i in range(n_parse):
        msg = messages[i % len(messages)]
        t0 = time.perf_counter()
        parse_message(msg, cfg)
        parse_samples.append((time.perf_counter() - t0) * 1000.0)

    sim_t0 = datetime(2026, 6, 1, 8, 0, tzinfo=timezone.utc)
    conn = reset_demo_db(db_path=":memory:", now=sim_t0, cfg=cfg)

    match_samples: list[float] = []
    match_reqs = [
        MatchRequest("buyer_lko", "dap", 50, "lucknow"),
        MatchRequest("buyer_lko", "dap", 250, "lucknow"),
        MatchRequest("buyer_agr", "dap", 50, "agra"),
    ]
    for i in range(n_match):
        req = match_reqs[i % len(match_reqs)]
        t0 = time.perf_counter()
        match_request(conn, req, cfg, now=sim_t0)
        match_samples.append((time.perf_counter() - t0) * 1000.0)

    e2e_samples: list[float] = []
    e2e_inputs = [
        ("buyer_lko", "DAP rate kya hai Lucknow?"),
        ("buyer_lko", "400 kg DAP chahiye Lucknow"),
        ("buyer_lko", "nahi"),
        ("vendor_a", "DAP ab 1360 kar do"),
        ("vendor_a", "nahi"),
    ]
    for i in range(n_e2e):
        uid, msg = e2e_inputs[i % len(e2e_inputs)]
        ts = sim_t0 + timedelta(seconds=i * 30)
        t0 = time.perf_counter()
        handle_message(conn, uid, msg, f"bench_{i}", cfg, now=ts)
        e2e_samples.append((time.perf_counter() - t0) * 1000.0)
    conn.close()

    p = _summary(parse_samples)
    m = _summary(match_samples)
    e = _summary(e2e_samples)
    print(f"Environment: {platform.platform()} | Python {sys.version.split()[0]} | CPU: {platform.processor()} | Logical cores: {os.cpu_count()}")
    print(f"Parser (n={p['n']}): avg={p['avg_ms']:.3f} ms, median={p['median_ms']:.3f} ms, p95={p['p95_ms']:.3f} ms")
    print(f"Matcher (n={m['n']}): avg={m['avg_ms']:.3f} ms, median={m['median_ms']:.3f} ms, p95={m['p95_ms']:.3f} ms")
    print(f"E2E handle_message (n={e['n']}): avg={e['avg_ms']:.3f} ms, median={e['median_ms']:.3f} ms, p95={e['p95_ms']:.3f} ms")


if __name__ == "__main__":
    run_benchmarks()
