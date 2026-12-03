"""Evaluation runner for labeled parser accuracy and confusion matrix reporting."""

from __future__ import annotations

import csv
import itertools
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from gramik.config import AppConfig, load_config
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


def _extract_true_items(row: dict[str, str]) -> list[dict[str, Any]]:
    """Build expected item dictionaries from *_1 and *_2 CSV columns."""
    items: list[dict[str, Any]] = []
    for suffix in ("1", "2"):
        prod = row.get(f"true_product_{suffix}", "")
        price_str = row.get(f"true_price_{suffix}", "")
        qty_str = row.get(f"true_qty_{suffix}", "")
        loc = row.get(f"true_location_{suffix}", "")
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


def evaluate_rows(rows: list[dict[str, str]], cfg: AppConfig, name: str = "dataset") -> EvalReport:
    """Run parse_message across labeled rows and compute all accuracy breakdowns."""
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
        )
        results.append(rr)
        if not exact:
            failures.append(rr)

    return EvalReport(name=name, overall=overall, by_language=by_lang, by_intent=by_intent, rows=results, failures=failures)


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


def render_markdown(main_report: EvalReport, edge_report: EvalReport) -> str:
    """Format main and edge evaluation reports into a single markdown document."""
    lines = ["# Parser Evaluation Results", ""]
    lines.extend(_counts_table("Main Test Set Overall", {"Overall": main_report.overall}))
    lines.extend(_counts_table("By Language (Main)", main_report.by_language))
    lines.extend(_counts_table("By Intent (Main)", main_report.by_intent))
    lines.extend(_confusion_matrix_lines(main_report.rows))
    lines.extend(_failures_table(main_report.failures, "Main Set Failures"))
    lines.extend(_counts_table("Adversarial Edge Set Overall", {"Edge Overall": edge_report.overall}))
    lines.extend(_failures_table(edge_report.failures, "Edge Set Failures"))
    return "\n".join(lines)


def run_eval(
    test_csv: Path | None = None,
    edge_csv: Path | None = None,
    output_md: Path | None = None,
    cfg: AppConfig | None = None,
) -> tuple[EvalReport, EvalReport]:
    """Run evaluation on both CSV files, write results.md, and return both reports."""
    app_cfg = cfg or load_config()
    t_path = test_csv or (ROOT_DIR / "data" / "test_messages.csv")
    e_path = edge_csv or (ROOT_DIR / "data" / "edge_messages.csv")
    out_path = output_md or (ROOT_DIR / "eval" / "results.md")

    main_rows = load_eval_rows(t_path)
    edge_rows = load_eval_rows(e_path)
    main_rep = evaluate_rows(main_rows, app_cfg, name="main")
    edge_rep = evaluate_rows(edge_rows, app_cfg, name="edge")

    md = render_markdown(main_rep, edge_rep)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(md, encoding="utf-8")
    return main_rep, edge_rep


if __name__ == "__main__":
    main_report, edge_report = run_eval()
    print(render_markdown(main_report, edge_report))
