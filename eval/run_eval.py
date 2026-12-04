"""Evaluation runner for labeled parser accuracy and confusion matrix reporting."""

from __future__ import annotations

import csv
import itertools
import json
import sqlite3
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd
from rapidfuzz import fuzz

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from gramik.board import validate_vendor_identity
from gramik.config import AppConfig, load_config
from gramik.db import get_connection, init_db, upsert_user
from gramik.models import ParsedItem, ParsedMessage
from gramik.parser import parse_message

INTENT_ORDER = ("listing", "buy", "update", "remove", "price_check", "yes", "no", "unknown")


@dataclass
class MetricCounts:
    """Numerator/denominator counters for accuracy metrics."""

    intent_ok: int = 0
    intent_total: int = 0
    product_ok: int = 0
    product_total: int = 0
    price_ok: int = 0
    price_total: int = 0
    qty_ok: int = 0
    qty_total: int = 0
    location_ok: int = 0
    location_total: int = 0
    exact_ok: int = 0
    exact_total: int = 0


@dataclass
class RowResult:
    """Evaluation outcome for a single labeled CSV row."""

    row_id: str
    message: str
    language: str
    true_intent: str
    pred_intent: str
    exact_match: bool
    expected_summary: str
    got_summary: str
    error_category: str = ""
    notes: str = ""


@dataclass
class EvalReport:
    """Aggregated evaluation report for a labeled dataset."""

    name: str
    overall: MetricCounts
    by_language: dict[str, MetricCounts] = field(default_factory=dict)
    by_intent: dict[str, MetricCounts] = field(default_factory=dict)
    rows: list[RowResult] = field(default_factory=list)
    failures: list[RowResult] = field(default_factory=list)


def _fmt_pct(ok: int, total: int) -> str:
    """Format accuracy percentage or 'n/a' when denominator is zero (E4.5)."""
    if total == 0:
        return "n/a"
    return f"{(100.0 * ok / total):.1f}% ({ok}/{total})"


def load_eval_rows(csv_path: Path) -> list[dict[str, str]]:
    """Load UTF-8 CSV rows with proper quoting and fail loudly on duplicate IDs."""
    rows: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            row_id = (row.get("id") or "").strip()
            if not row_id:
                raise ValueError(f"Missing id in {csv_path}")
            if row_id in seen_ids:
                raise ValueError(f"Duplicate message id '{row_id}' in {csv_path}")
            seen_ids.add(row_id)
            rows.append({k: (v or "").strip() for k, v in row.items()})
    return rows


def load_jsonl_rows(jsonl_path: Path) -> list[dict[str, Any]]:
    """Load UTF-8 JSONL rows supporting arbitrary-length true_items and fail loudly on duplicate IDs."""
    rows: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for line_no, raw_line in enumerate(jsonl_path.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        obj = json.loads(stripped)
        row_id = str(obj.get("id") or "").strip()
        if not row_id:
            raise ValueError(f"Missing id on line {line_no} in {jsonl_path}")
        if row_id in seen_ids:
            raise ValueError(f"Duplicate message id '{row_id}' in {jsonl_path}")
        seen_ids.add(row_id)
        rows.append(obj)
    return rows


def _extract_true_items(row: dict[str, Any]) -> list[dict[str, Any]]:
    """Build expected item dictionaries from JSONL true_items or CSV *_1/*_2 columns."""
    if "true_items" in row and isinstance(row["true_items"], list):
        items: list[dict[str, Any]] = []
        for it in row["true_items"]:
            items.append(
                {
                    "product": it.get("product") or None,
                    "price": int(it["price"]) if it.get("price") is not None else None,
                    "qty": int(it["qty"]) if it.get("qty") is not None else None,
                    "location": it.get("location") or None,
                }
            )
        return items
    items = []
    for suffix in ("1", "2"):
        prod = str(row.get(f"true_product_{suffix}", "") or "")
        price_str = str(row.get(f"true_price_{suffix}", "") or "")
        qty_str = str(row.get(f"true_qty_{suffix}", "") or "")
        loc = str(row.get(f"true_location_{suffix}", "") or "")
        if any((prod, price_str, qty_str, loc)):
            items.append(
                {
                    "product": prod or None,
                    "price": int(price_str) if price_str else None,
                    "qty": int(qty_str) if qty_str else None,
                    "location": loc or None,
                }
            )
    return items


def _score_pair(true_it: dict[str, Any], pred_it: ParsedItem | None) -> tuple[int, int, dict[str, bool]]:
    """Score one expected item against one predicted item over labeled fields only."""
    ok = 0
    total = 0
    field_hits: dict[str, bool] = {}
    mapping = (
        ("product", true_it["product"], pred_it.product if pred_it else None),
        ("price", true_it["price"], pred_it.price_per_bag if pred_it else None),
        ("qty", true_it["qty"], pred_it.qty_bags if pred_it else None),
        ("location", true_it["location"], pred_it.location if pred_it else None),
    )
    for name, expected, got in mapping:
        if expected is not None:
            total += 1
            hit = got == expected
            field_hits[name] = hit
            if hit:
                ok += 1
    return ok, total, field_hits


def _best_item_alignment(
    true_items: list[dict[str, Any]], pred_items: list[ParsedItem]
) -> tuple[list[dict[str, bool]], bool]:
    """Align predicted items to true items order-independently (E4.2)."""
    if not true_items:
        return [], True

    padded: list[ParsedItem | None] = list(pred_items)
    while len(padded) < len(true_items):
        padded.append(None)

    best_score = -1
    best_hits: list[dict[str, bool]] = []
    for perm in itertools.permutations(range(len(padded)), len(true_items)):
        total_ok = 0
        hits_list: list[dict[str, bool]] = []
        for t_idx, p_idx in enumerate(perm):
            ok, _, f_hits = _score_pair(true_items[t_idx], padded[p_idx])
            total_ok += ok
            hits_list.append(f_hits)
        if total_ok > best_score:
            best_score = total_ok
            best_hits = hits_list

    all_fields_ok = all(all(h.values()) for h in best_hits)
    return best_hits, all_fields_ok


def _update_counts(
    counts: MetricCounts,
    intent_hit: bool,
    hits_list: list[dict[str, bool]],
    exact: bool,
) -> None:
    """Accumulate row scores into a MetricCounts bucket."""
    counts.intent_total += 1
    counts.exact_total += 1
    if intent_hit:
        counts.intent_ok += 1
    if exact:
        counts.exact_ok += 1
    for f_hits in hits_list:
        for fld, hit in f_hits.items():
            setattr(counts, f"{fld}_total", getattr(counts, f"{fld}_total") + 1)
            if hit:
                setattr(counts, f"{fld}_ok", getattr(counts, f"{fld}_ok") + 1)


def _summarize_pred(pred: ParsedMessage) -> str:
    """Format a compact one-line summary of parser output for failure tables."""
    items_str = "; ".join(
        f"{it.product or '-'}/{it.price_per_bag or '-'}/{it.qty_bags or '-'}/{it.location or '-'}"
        for it in pred.items
    )
    return f"{pred.intent} [{items_str or 'no-items'}]"


def _summarize_true(true_intent: str, true_items: list[dict[str, Any]]) -> str:
    """Format a compact one-line summary of expected labels for failure tables."""
    items_str = "; ".join(
        f"{it['product'] or '-'}/{it['price'] or '-'}/{it['qty'] or '-'}/{it['location'] or '-'}"
        for it in true_items
    )
    return f"{true_intent} [{items_str or 'no-items'}]"


def _classify_error(
    intent_hit: bool,
    hits_list: list[dict[str, bool]],
    item_count_ok: bool,
) -> str:
    """Assign a primary failure category for error analysis."""
    if not intent_hit:
        return "intent_mismatch"
    if not item_count_ok:
        return "item_count_mismatch"
    for fld in ("product", "price", "qty", "location"):
        if any(fld in h and not h[fld] for h in hits_list):
            return f"{fld}_mismatch"
    return ""


def evaluate_rows(rows: list[dict[str, Any]], cfg: AppConfig, name: str = "dataset") -> EvalReport:
    """Run parse_message across labeled rows (CSV or JSONL) and compute all accuracy breakdowns."""
    overall = MetricCounts()
    by_lang: dict[str, MetricCounts] = {}
    by_intent: dict[str, MetricCounts] = {}
    results: list[RowResult] = []
    failures: list[RowResult] = []

    for row in rows:
        pred = parse_message(row["message"], cfg)
        true_intent = row["true_intent"]
        true_items = _extract_true_items(row)
        hits_list, all_fields_ok = _best_item_alignment(true_items, pred.items)
        intent_hit = pred.intent == true_intent
        # For zero-item intents (yes/no/unknown), exact match only checks intent & labeled fields.
        item_count_ok = True if not true_items else len(pred.items) == len(true_items)
        exact = intent_hit and all_fields_ok and item_count_ok
        err_cat = "" if exact else _classify_error(intent_hit, hits_list, item_count_ok)

        _update_counts(overall, intent_hit, hits_list, exact)
        lang_bucket = by_lang.setdefault(row["language"], MetricCounts())
        _update_counts(lang_bucket, intent_hit, hits_list, exact)
        intent_bucket = by_intent.setdefault(true_intent, MetricCounts())
        _update_counts(intent_bucket, intent_hit, hits_list, exact)

        rr = RowResult(
            row_id=row["id"],
            message=row["message"],
            language=row["language"],
            true_intent=true_intent,
            pred_intent=pred.intent,
            exact_match=exact,
            expected_summary=_summarize_true(true_intent, true_items),
            got_summary=_summarize_pred(pred),
            error_category=err_cat,
            notes=str(row.get("notes") or ""),
        )
        results.append(rr)
        if not exact:
            failures.append(rr)

    return EvalReport(name=name, overall=overall, by_language=by_lang, by_intent=by_intent, rows=results, failures=failures)


def compute_intent_prf(rows: list[RowResult]) -> dict[str, dict[str, Any]]:
    """Compute per-intent precision, recall, F1-score, and support plus macro/weighted averages."""
    present = [i for i in INTENT_ORDER if any(r.true_intent == i or r.pred_intent == i for r in rows)]
    stats: dict[str, dict[str, Any]] = {}
    f1s: list[float] = []
    weighted_sum = 0.0
    total_support = 0
    for intent in present:
        tp = sum(1 for r in rows if r.true_intent == intent and r.pred_intent == intent)
        fp = sum(1 for r in rows if r.true_intent != intent and r.pred_intent == intent)
        fn = sum(1 for r in rows if r.true_intent == intent and r.pred_intent != intent)
        support = tp + fn
        prec = tp / (tp + fp) if (tp + fp) else 0.0
        rec = tp / support if support else 0.0
        f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) else 0.0
        stats[intent] = {
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "support": support,
            "precision": prec,
            "recall": rec,
            "f1": f1,
        }
        if support > 0:
            f1s.append(f1)
            weighted_sum += f1 * support
            total_support += support
    macro_f1 = sum(f1s) / len(f1s) if f1s else 0.0
    weighted_f1 = weighted_sum / total_support if total_support else 0.0
    stats["_macro_avg"] = {"f1": macro_f1, "support": total_support}
    stats["_weighted_avg"] = {"f1": weighted_f1, "support": total_support}
    return stats


def _prf_table_lines(rows: list[RowResult]) -> list[str]:
    """Render Precision / Recall / F1 table per intent."""
    stats = compute_intent_prf(rows)
    lines = [
        "### Intent Precision, Recall & F1-Score",
        "",
        "| Intent | Support | TP | FP | FN | Precision | Recall | F1-Score |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for intent, s in stats.items():
        if intent.startswith("_"):
            continue
        lines.append(
            f"| {intent} | {s['support']} | {s['tp']} | {s['fp']} | {s['fn']} | "
            f"{s['precision'] * 100:.1f}% | {s['recall'] * 100:.1f}% | {s['f1'] * 100:.1f}% |"
        )
    lines.extend(
        [
            f"| **Macro Avg F1** | {stats['_macro_avg']['support']} | | | | | | **{stats['_macro_avg']['f1'] * 100:.1f}%** |",
            f"| **Weighted Avg F1** | {stats['_weighted_avg']['support']} | | | | | | **{stats['_weighted_avg']['f1'] * 100:.1f}%** |",
            "",
        ]
    )
    return lines


def evaluate_vendor_identity(cases_path: Path | None = None) -> dict[str, Any]:
    """Evaluate vendor identity validation across registered, missing, unknown, duplicate, and unauthorized cases."""
    conn = get_connection(":memory:")
    init_db(conn)
    ts = "2026-06-01T08:00:00+00:00"
    upsert_user(conn, "v_a", "Ramesh Traders", "vendor", "barabanki", "lucknow", "hinglish", ts)
    upsert_user(conn, "v_a_dup", "Ramesh Traders", "vendor", "sitapur", "lucknow", "hinglish", ts)
    upsert_user(conn, "v_both", "Surya Agro", "both", "lucknow", "lucknow", "hinglish", ts)
    upsert_user(conn, "b_only", "Mohan Retailer", "buyer", "lucknow", "lucknow", "hinglish", ts)
    conn.execute(
        "INSERT INTO listings (listing_id, vendor_id, product, price_per_bag, stock_bags, district, cluster, status, flagged, created_at, updated_at, expires_at) VALUES (1, 'v_a', 'dap', 1350, 200, 'barabanki', 'lucknow', 'active', 0, ?, ?, '2026-06-04T08:00:00+00:00')",
        (ts, ts),
    )
    conn.commit()

    default_cases = [
        {"id": "V01", "case": "valid_vendor", "actor_id": "v_a", "action": "listing", "listing_id": None, "claimed_name": "Ramesh Traders", "expected_ok": True, "expected_status": "valid_duplicate_name"},
        {"id": "V02", "case": "valid_both_role", "actor_id": "v_both", "action": "listing", "listing_id": None, "claimed_name": "Surya Agro", "expected_ok": True, "expected_status": "valid"},
        {"id": "V03", "case": "missing_vendor_id", "actor_id": "", "action": "listing", "listing_id": None, "claimed_name": None, "expected_ok": False, "expected_status": "missing_vendor"},
        {"id": "V04", "case": "unknown_vendor_id", "actor_id": "v_ghost", "action": "listing", "listing_id": None, "claimed_name": None, "expected_ok": False, "expected_status": "unknown_vendor"},
        {"id": "V05", "case": "incorrect_claimed_name", "actor_id": "v_a", "action": "listing", "listing_id": None, "claimed_name": "Wrong Traders", "expected_ok": False, "expected_status": "incorrect_vendor"},
        {"id": "V06", "case": "duplicate_display_name_isolated_by_id", "actor_id": "v_a_dup", "action": "listing", "listing_id": None, "claimed_name": "Ramesh Traders", "expected_ok": True, "expected_status": "valid_duplicate_name"},
        {"id": "V07", "case": "unauthorized_buyer_update", "actor_id": "b_only", "action": "update", "listing_id": None, "claimed_name": None, "expected_ok": False, "expected_status": "unauthorized_role"},
        {"id": "V08", "case": "unauthorized_buyer_remove", "actor_id": "b_only", "action": "remove", "listing_id": None, "claimed_name": None, "expected_ok": False, "expected_status": "unauthorized_role"},
        {"id": "V09", "case": "cross_vendor_stock_tamper", "actor_id": "v_a_dup", "action": "update", "listing_id": 1, "claimed_name": None, "expected_ok": False, "expected_status": "unauthorized_owner"},
        {"id": "V10", "case": "cross_vendor_remove_tamper", "actor_id": "v_both", "action": "remove", "listing_id": 1, "claimed_name": None, "expected_ok": False, "expected_status": "unauthorized_owner"},
        {"id": "V11", "case": "valid_owner_update", "actor_id": "v_a", "action": "update", "listing_id": 1, "claimed_name": None, "expected_ok": True, "expected_status": "valid_duplicate_name"},
    ]
    cases = [json.loads(line) for line in cases_path.read_text(encoding="utf-8").splitlines() if line.strip()] if cases_path and cases_path.exists() else default_cases
    passed = 0
    rows_out: list[dict[str, Any]] = []
    for c in cases:
        res = validate_vendor_identity(
            conn,
            c["actor_id"],
            action=c["action"],
            listing_id=c.get("listing_id"),
            claimed_name=c.get("claimed_name"),
        )
        hit = res.ok == c["expected_ok"] and res.status == c["expected_status"]
        if hit:
            passed += 1
        rows_out.append({**c, "got_ok": res.ok, "got_status": res.status, "hit": hit})
    conn.close()
    return {"passed": passed, "total": len(cases), "accuracy": (100.0 * passed / len(cases)) if cases else 0.0, "rows": rows_out}


def _counts_table(title: str, buckets: dict[str, MetricCounts]) -> list[str]:
    """Render a markdown metrics table from named MetricCounts buckets."""
    lines = [
        f"### {title}",
        "",
        "| Group | Rows | Intent Acc | Product Acc | Price Acc | Qty Acc | Location Acc | Full Exact |",
        "| --- | ---: | --- | --- | --- | --- | --- | --- |",
    ]
    for key, c in buckets.items():
        lines.append(
            f"| {key} | {c.intent_total} | {_fmt_pct(c.intent_ok, c.intent_total)} | "
            f"{_fmt_pct(c.product_ok, c.product_total)} | {_fmt_pct(c.price_ok, c.price_total)} | "
            f"{_fmt_pct(c.qty_ok, c.qty_total)} | {_fmt_pct(c.location_ok, c.location_total)} | "
            f"{_fmt_pct(c.exact_ok, c.exact_total)} |"
        )
    lines.append("")
    return lines


def _confusion_matrix_lines(rows: list[RowResult]) -> list[str]:
    """Build an intent confusion matrix using pandas crosstab."""
    if not rows:
        return ["### Confusion Matrix", "", "_No rows._", ""]
    df = pd.DataFrame(
        [{"true": r.true_intent, "pred": r.pred_intent} for r in rows]
    )
    present_intents = [i for i in INTENT_ORDER if i in set(df["true"]) | set(df["pred"])]
    ct = pd.crosstab(df["true"], df["pred"]).reindex(index=present_intents, columns=present_intents, fill_value=0)
    header = "| true \\ pred | " + " | ".join(present_intents) + " |"
    sep = "| --- | " + " | ".join("---:" for _ in present_intents) + " |"
    lines = ["### Intent Confusion Matrix", "", header, sep]
    for intent in present_intents:
        vals = " | ".join(str(int(ct.loc[intent, col])) for col in present_intents)
        lines.append(f"| {intent} | {vals} |")
    lines.append("")
    return lines


def _failures_table(failures: list[RowResult], heading: str) -> list[str]:
    """Render all failing rows with expected vs predicted summaries."""
    lines = [f"### {heading} ({len(failures)})", ""]
    if not failures:
        lines.extend(["_No failures._", ""])
        return lines
    lines.extend(["| id | message | expected | got |", "| --- | --- | --- | --- |"])
    for f in failures:
        safe_msg = f.message.replace("|", "\\|").replace("\n", " ")
        lines.append(f"| {f.row_id} | {safe_msg} | {f.expected_summary} | {f.got_summary} |")
    lines.append("")
    return lines


def compute_similarity_stats(target_rows: list[dict[str, Any]], reference_msgs: list[str]) -> dict[str, Any]:
    """Check exact duplicates and RapidFuzz max-similarity distribution against prior datasets."""
    ref_norm = [m.strip().lower() for m in reference_msgs if m and m.strip()]
    exact_dups: list[str] = []
    max_sims: list[tuple[str, float]] = []
    for r in target_rows:
        msg = str(r.get("message") or "")
        low = msg.strip().lower()
        if low in ref_norm:
            exact_dups.append(str(r["id"]))
        best = max((fuzz.ratio(low, ref) for ref in ref_norm), default=0.0)
        max_sims.append((str(r["id"]), best))
    vals = [s for _, s in max_sims]
    return {
        "count": len(vals),
        "exact_dups": exact_dups,
        "ge_80": [(rid, round(s, 1)) for rid, s in max_sims if s >= 80.0],
        "bt_75_80": [(rid, round(s, 1)) for rid, s in max_sims if 75.0 <= s < 80.0],
        "lt_75": sum(1 for s in vals if s < 75.0),
        "mean_max_sim": round(sum(vals) / len(vals), 1) if vals else 0.0,
        "max_sim": round(max(vals), 1) if vals else 0.0,
    }


def render_markdown(
    main_report: EvalReport,
    edge_report: EvalReport,
    holdout_report: EvalReport | None = None,
    vendor_eval: dict[str, Any] | None = None,
    edge_corrected_report: EvalReport | None = None,
    dev_gen_report: EvalReport | None = None,
    similarity_stats: dict[str, Any] | None = None,
    dev_tune_report: EvalReport | None = None,
) -> str:
    """Format main, historical/corrected adversarial, dev, unseen holdout, and vendor auth reports."""
    lines = ["# Parser Evaluation Results", ""]
    lines.extend(_counts_table("Main Test Set Overall", {"Overall": main_report.overall}))
    lines.extend(_counts_table("By Language (Main)", main_report.by_language))
    lines.extend(_counts_table("By Intent (Main)", main_report.by_intent))
    lines.extend(_prf_table_lines(main_report.rows))
    lines.extend(_confusion_matrix_lines(main_report.rows))
    lines.extend(_failures_table(main_report.failures, "Main Set Failures"))
    lines.extend(_counts_table("Adversarial Edge Set Overall", {"Edge Overall (CSV Legacy)": edge_report.overall}))
    lines.extend(_failures_table(edge_report.failures, "Edge Set Failures (CSV Legacy)"))
    if edge_corrected_report is not None:
        lines.extend(_counts_table("Corrected Adversarial Edge Set (JSONL)", {"Edge Corrected JSONL": edge_corrected_report.overall}))
        lines.extend(_failures_table(edge_corrected_report.failures, "Edge Corrected JSONL Failures"))
    if dev_gen_report is not None:
        lines.extend(_counts_table("Previously Evaluated Dev Set (dev_generalization.jsonl)", {"Dev Set 1 (60)": dev_gen_report.overall}))
        lines.extend(_failures_table(dev_gen_report.failures, "Dev Set 1 Failures"))
    if dev_tune_report is not None:
        lines.extend(_counts_table("Reclassified Dev Set 2 (dev_fresh_tune.jsonl)", {"Dev Set 2 (65)": dev_tune_report.overall}))
        lines.extend(_failures_table(dev_tune_report.failures, "Dev Set 2 Failures"))
    if holdout_report is not None:
        lines.extend(_counts_table("Independent Unseen Holdout Set Overall", {"Fresh Holdout Overall": holdout_report.overall}))
        lines.extend(_counts_table("By Language (Fresh Holdout)", holdout_report.by_language))
        lines.extend(_counts_table("By Intent (Fresh Holdout)", holdout_report.by_intent))
        lines.extend(_prf_table_lines(holdout_report.rows))
        lines.extend(_confusion_matrix_lines(holdout_report.rows))
        if holdout_report.failures:
            cats: dict[str, int] = {}
            for f in holdout_report.failures:
                cats[f.error_category] = cats.get(f.error_category, 0) + 1
            lines.extend(["### Holdout Error Categories", "", "| Category | Count |", "| --- | ---: |"])
            for k, v in sorted(cats.items(), key=lambda kv: (-kv[1], kv[0])):
                lines.append(f"| {k} | {v} |")
            lines.append("")
        lines.extend(_failures_table(holdout_report.failures, "Holdout Failures"))
    if similarity_stats is not None:
        lines.extend(
            [
                "### Fresh Holdout Similarity Check vs. Prior Datasets",
                "",
                f"- **Messages Checked:** {similarity_stats['count']}",
                f"- **Exact Duplicates:** {len(similarity_stats['exact_dups'])} ({similarity_stats['exact_dups'] or 'none'})",
                f"- **Similarity < 75%:** {similarity_stats['lt_75']}/{similarity_stats['count']}",
                f"- **Similarity 75%–79.9%:** {len(similarity_stats['bt_75_80'])} ({similarity_stats['bt_75_80'] or 'none'})",
                f"- **Similarity >= 80%:** {len(similarity_stats['ge_80'])} ({similarity_stats['ge_80'] or 'none'})",
                f"- **Mean / Max Nearest-Neighbor Ratio:** {similarity_stats['mean_max_sim']}% / {similarity_stats['max_sim']}%",
                "",
            ]
        )
    if vendor_eval is not None:
        lines.extend(
            [
                "### Vendor Identity Resolution & Authorization Evaluation",
                "",
                f"- **Accuracy:** {vendor_eval['accuracy']:.1f}% ({vendor_eval['passed']}/{vendor_eval['total']})",
                "",
                "| ID | Case | Actor ID | Action | Expected | Got | Result |",
                "| --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        for r in vendor_eval["rows"]:
            lines.append(
                f"| {r['id']} | {r['case']} | `{r['actor_id'] or '(empty)'}` | {r['action']} | {r['expected_status']} | {r['got_status']} | {'PASS' if r['hit'] else 'FAIL'} |"
            )
        lines.append("")
    return "\n".join(lines)


def run_eval(
    test_csv: Path | None = None,
    edge_csv: Path | None = None,
    output_md: Path | None = None,
    cfg: AppConfig | None = None,
    holdout_jsonl: Path | None = None,
) -> tuple[EvalReport, EvalReport]:
    """Run evaluation on CSV and JSONL evaluation files, write results.md, and return main/edge reports."""
    app_cfg = cfg or load_config()
    t_path = test_csv or (ROOT_DIR / "data" / "test_messages.csv")
    e_path = edge_csv or (ROOT_DIR / "data" / "edge_messages.csv")
    ec_path = ROOT_DIR / "data" / "edge_messages_corrected.jsonl"
    dg_path = ROOT_DIR / "data" / "dev_generalization.jsonl"
    dt_path = ROOT_DIR / "data" / "dev_fresh_tune.jsonl"
    h_path = holdout_jsonl or (ROOT_DIR / "data" / "fresh_holdout_messages.jsonl")
    out_path = output_md or (ROOT_DIR / "eval" / "results.md")

    main_rows = load_eval_rows(t_path)
    edge_rows = load_eval_rows(e_path)
    main_rep = evaluate_rows(main_rows, app_cfg, name="main")
    edge_rep = evaluate_rows(edge_rows, app_cfg, name="edge")
    edge_corr_rep = evaluate_rows(load_jsonl_rows(ec_path), app_cfg, name="edge_corrected") if (test_csv is None and ec_path.exists()) else None
    dev_gen_rows = load_jsonl_rows(dg_path) if (test_csv is None and dg_path.exists()) else []
    dev_gen_rep = evaluate_rows(dev_gen_rows, app_cfg, name="dev_gen") if dev_gen_rows else None
    dev_tune_rows = load_jsonl_rows(dt_path) if (test_csv is None and dt_path.exists()) else []
    dev_tune_rep = evaluate_rows(dev_tune_rows, app_cfg, name="dev_tune") if dev_tune_rows else None

    holdout_rows = load_jsonl_rows(h_path) if (holdout_jsonl is not None or (test_csv is None and h_path.exists())) else []
    holdout_rep = evaluate_rows(holdout_rows, app_cfg, name="holdout") if holdout_rows else None
    sim_stats = None
    if holdout_rows:
        ref_msgs = [r["message"] for r in main_rows + edge_rows + dev_gen_rows + dev_tune_rows]
        sim_stats = compute_similarity_stats(holdout_rows, ref_msgs)
    vendor_eval = evaluate_vendor_identity()

    md = render_markdown(main_rep, edge_rep, holdout_rep, vendor_eval, edge_corr_rep, dev_gen_rep, sim_stats, dev_tune_rep)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(md, encoding="utf-8")
    return main_rep, edge_rep


if __name__ == "__main__":
    run_eval()
    print((ROOT_DIR / "eval" / "results.md").read_text(encoding="utf-8"))
