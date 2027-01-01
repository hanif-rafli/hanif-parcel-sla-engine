"""Stage 1 Attribute EDA: Editorial monochrome HTML builder and Headless Edge/Chrome PDF CLI."""

from __future__ import annotations

import argparse
import html
import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Sequence
from datetime import date
from pathlib import Path

import pandas as pd

from parcel_sla.config import REPO_ROOT, Settings, load_settings
from parcel_sla.db import get_connection
from parcel_sla.stage1_eda_charts import ATTR_LABELS, Stage1EdaCharts, render_all_charts
from parcel_sla.stage1_eda_data import Stage1EdaBundle, load_stage1_eda_bundle

DEFAULT_OUTPUT_PDF = REPO_ROOT / "docs" / "reports" / "stage1_attribute_eda.pdf"

SPOTLIGHT_TITLES: dict[str, str] = {
    "slowest_deliveries": "Top 5 Slowest Delivered SLA-Valid Orders",
    "heaviest_orders": "Top 5 Heaviest Shipped Orders (Sum of Line-Item Weights)",
    "heaviest_products": "Top 5 Heaviest Catalog Products",
    "highest_item_prices": "Top 5 Highest Single-Item Prices (BRL)",
    "worst_freight_to_price_ratio": "Top 5 Worst Freight-to-Price Ratios",
}

SPOTLIGHT_KEY_LABELS: dict[str, str] = {
    "slowest_deliveries": "Order ID",
    "heaviest_orders": "Order ID",
    "heaviest_products": "Product ID",
    "highest_item_prices": "Order ID (#Item)",
    "worst_freight_to_price_ratio": "Order ID (#Item)",
}


def _default_browser_candidates() -> list[Path]:
    """Return standard Windows/Linux/macOS browser binary paths for headless PDF printing."""
    candidates: list[Path] = []
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    candidates.extend(
        [
            Path(pf86) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            Path(pf) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            Path(pf) / "Google" / "Chrome" / "Application" / "chrome.exe",
            Path(pf86) / "Google" / "Chrome" / "Application" / "chrome.exe",
        ]
    )
    for exe in ("msedge", "microsoft-edge", "google-chrome", "chromium", "chromium-browser"):
        resolved = shutil.which(exe)
        if resolved:
            candidates.append(Path(resolved))
    return candidates


def find_headless_browser(candidates: Sequence[Path] | None = None) -> Path:
    """Locate an installed Chromium/Edge executable for headless PDF printing."""
    search_list = list(candidates) if candidates is not None else _default_browser_candidates()
    for path in search_list:
        if path.is_file():
            return path
    raise FileNotFoundError(
        "No headless Chromium/Edge executable found for PDF rendering. "
        "Install Microsoft Edge or Google Chrome, or pass --browser <path>."
    )


def render_html_to_pdf(
    html_content: str,
    output_pdf_path: Path,
    browser_path: Path | None = None,
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    keep_html_path: Path | None = None,
) -> Path:
    """Render HTML5 content to a print-styled PDF using Headless Edge or Chrome."""
    browser = browser_path if browser_path is not None else find_headless_browser()
    output_pdf_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_abs = output_pdf_path.resolve()

    if keep_html_path is not None:
        keep_html_path.parent.mkdir(parents=True, exist_ok=True)
        keep_html_path.write_text(html_content, encoding="utf-8")
        html_file = keep_html_path.resolve()
        _invoke_browser_pdf(browser, html_file, pdf_abs, runner)
    else:
        with tempfile.TemporaryDirectory(prefix="parcel_sla_eda_") as tmp_dir:
            html_file = Path(tmp_dir) / "stage1_attribute_eda.html"
            html_file.write_text(html_content, encoding="utf-8")
            _invoke_browser_pdf(browser, html_file.resolve(), pdf_abs, runner)

    if not pdf_abs.is_file() or pdf_abs.stat().st_size == 0:
        raise RuntimeError(f"Headless browser did not produce a non-empty PDF at {pdf_abs}.")
    header = pdf_abs.read_bytes()[:5]
    if header != b"%PDF-":
        raise RuntimeError(f"Output file at {pdf_abs} is not a valid PDF (header={header!r}).")
    return pdf_abs


def _invoke_browser_pdf(
    browser: Path,
    html_file: Path,
    pdf_abs: Path,
    runner: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    cmd = [
        str(browser),
        "--headless",
        "--disable-gpu",
        "--no-pdf-header-footer",
        f"--print-to-pdf={pdf_abs}",
        html_file.as_uri(),
    ]
    proc = runner(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        stderr_snippet = (proc.stderr or proc.stdout or "").strip()[:400]
        raise RuntimeError(
            f"Headless PDF conversion failed (exit {proc.returncode}): {stderr_snippet}"
        )


def _fmt_num(value: float | int, decimals: int = 2) -> str:
    if pd.isna(value):
        return "n/a"
    if decimals == 0:
        return f"{int(round(float(value))):,}"
    return f"{float(value):,.{decimals}f}"


def _build_theme_a_table_rows(df: pd.DataFrame) -> str:
    rows: list[str] = []
    for _, r in df.iterrows():
        label = html.escape(ATTR_LABELS.get(str(r["attribute_name"]), str(r["attribute_name"])))
        skew = _fmt_num(r["skewness"], 2)
        rows.append(
            "<tr>"
            f"<td class='left strong'>{label}</td>"
            f"<td>{_fmt_num(r['null_count'], 0)}</td>"
            f"<td>{_fmt_num(r['zero_count'], 0)}</td>"
            f"<td>{_fmt_num(r['min_val'])}</td>"
            f"<td>{_fmt_num(r['q1'])}</td>"
            f"<td class='strong'>{_fmt_num(r['median_val'])}</td>"
            f"<td>{_fmt_num(r['mean_val'])}</td>"
            f"<td>{_fmt_num(r['q3'])}</td>"
            f"<td>{_fmt_num(r['p90'])}</td>"
            f"<td>{_fmt_num(r['p99'])}</td>"
            f"<td>{_fmt_num(r['max_val'])}</td>"
            f"<td>{skew}</td>"
            f"<td>{_fmt_num(r['upper_fence'])}</td>"
            f"<td class='breach'>{_fmt_num(r['high_outlier_count'], 0)} "
            f"({_fmt_num(r['high_outlier_pct'], 1)}%)</td>"
            "</tr>"
        )
    return "\n".join(rows)


def _build_spotlight_section(df: pd.DataFrame, key: str, note: str | None = None) -> str:
    sub = df[df["spotlight_key"] == key]
    title = html.escape(SPOTLIGHT_TITLES.get(key, key))
    key_label = html.escape(SPOTLIGHT_KEY_LABELS.get(key, "Entity Key"))
    body_rows: list[str] = []
    for _, r in sub.iterrows():
        entity = html.escape(str(r["entity_id"]))
        metric = f"{_fmt_num(r['primary_metric'])} {html.escape(str(r['metric_unit']))}"
        ctx = html.escape(str(r["secondary_context"]))
        body_rows.append(
            "<tr>"
            f"<td class='center'>{int(r['rank_num'])}</td>"
            f"<td class='left mono'>{entity}</td>"
            f"<td class='strong'>{metric}</td>"
            f"<td class='left muted'>{ctx}</td>"
            "</tr>"
        )
    note_html = f"<p class='table-note'>{html.escape(note)}</p>" if note else ""
    return (
        "<div class='card avoid-break'>"
        f"<h3>{title}</h3>"
        "<table class='compact'>"
        "<thead><tr>"
        "<th class='center' style='width:4%'>#</th>"
        f"<th class='left' style='width:33%'>{key_label}</th>"
        "<th style='width:13%'>Value</th>"
        "<th class='left'>Operational Context</th>"
        "</tr></thead>"
        f"<tbody>{''.join(body_rows)}</tbody>"
        "</table>"
        f"{note_html}"
        "</div>"
    )


def _build_sla_reviews_table(df: pd.DataFrame) -> str:
    rows: list[str] = []
    for _, r in df.iterrows():
        bo = int(r["bucket_order"])
        row_cls = (
            " class='breach-row'"
            if bo >= 4
            else (" class='highlight-row'" if bo == 3 else "")
        )
        rows.append(
            f"<tr{row_cls}>"
            f"<td class='left strong'>{html.escape(str(r['lateness_bucket']))}</td>"
            f"<td>{_fmt_num(r['order_count'], 0)}</td>"
            f"<td>{_fmt_num(r['reviewed_orders'], 0)}</td>"
            f"<td class='strong'>{_fmt_num(r['mean_review_score'])}</td>"
            f"<td>{_fmt_num(r['median_review_score'], 1)}</td>"
            f"<td class='breach'>{_fmt_num(r['pct_1_star'], 1)}%</td>"
            f"<td>{_fmt_num(r['pct_5_star'], 1)}%</td>"
            f"<td>{_fmt_num(r['pct_with_comment'], 1)}%</td>"
            "</tr>"
        )
    return "\n".join(rows)


def _build_weight_bins_table(df: pd.DataFrame) -> str:
    rows: list[str] = []
    for _, r in df.iterrows():
        rows.append(
            "<tr>"
            f"<td class='left strong'>{html.escape(str(r['weight_bracket']))}</td>"
            f"<td>{_fmt_num(r['item_count'], 0)}</td>"
            f"<td>{_fmt_num(r['median_weight_g'], 0)} g</td>"
            f"<td>R$ {_fmt_num(r['q1_freight'])}</td>"
            f"<td class='strong'>R$ {_fmt_num(r['median_freight'])}</td>"
            f"<td>R$ {_fmt_num(r['mean_freight'])}</td>"
            f"<td>R$ {_fmt_num(r['q3_freight'])}</td>"
            f"<td>{_fmt_num(r['median_freight_to_price_ratio'], 2)}x</td>"
            "</tr>"
        )
    return "\n".join(rows)


def _build_lane_table(df: pd.DataFrame) -> str:
    rows: list[str] = []
    for _, r in df.iterrows():
        rows.append(
            "<tr>"
            f"<td class='left strong'>{html.escape(str(r['lane_type']))}</td>"
            f"<td>{_fmt_num(r['order_count'], 0)}</td>"
            f"<td>{_fmt_num(r['order_share_pct'], 2)}%</td>"
            f"<td class='strong'>{_fmt_num(r['median_carrier_days'])} d</td>"
            f"<td>{_fmt_num(r['mean_carrier_days'])} d</td>"
            f"<td>{_fmt_num(r['p90_carrier_days'])} d</td>"
            f"<td>{_fmt_num(r['median_total_days'])} d</td>"
            f"<td class='breach'>{_fmt_num(r['breach_calendar_pct'], 2)}%</td>"
            f"<td>{_fmt_num(r['breach_timestamp_pct'], 2)}%</td>"
            "</tr>"
        )
    return "\n".join(rows)


def _build_status_pills(status_counts: tuple[tuple[str, int, float], ...]) -> str:
    parts = [
        f"<span class='pill'><strong>{html.escape(st)}</strong> {cnt:,} ({pct:.2f}%)</span>"
        for st, cnt, pct in status_counts
    ]
    return " ".join(parts)


def _stat_val(df: pd.DataFrame, attr: str, col: str) -> float | None:
    sub = df[df["attribute_name"] == attr]
    if sub.empty or pd.isna(sub.iloc[0][col]):
        return None
    return float(sub.iloc[0][col])


def build_report_html(
    bundle: Stage1EdaBundle,
    charts: Stage1EdaCharts,
    report_date: str | None = None,
) -> str:
    """Assemble the complete print-ready HTML5 report with embedded inline vector SVGs."""
    kpi = bundle.kpi
    stamp = report_date or date.today().isoformat()

    # Pull Theme A metrics dynamically for plain-English figure explanations
    ta = bundle.theme_a_stats
    appr_med = _stat_val(ta, "approval_delay_hours", "median_val")
    appr_med_mins = f"{appr_med * 60:.0f} min" if appr_med is not None else "n/a"
    appr_mean_hrs = _stat_val(ta, "approval_delay_hours", "mean_val")
    appr_mean_str = f"{appr_mean_hrs:.1f} hrs" if appr_mean_hrs is not None else "n/a"

    handoff_med = _stat_val(ta, "seller_handoff_days", "median_val")
    handoff_med_str = f"{handoff_med:.1f} days" if handoff_med is not None else "n/a"
    handoff_q3 = _stat_val(ta, "seller_handoff_days", "q3")
    handoff_q3_str = f"{handoff_q3:.1f} days" if handoff_q3 is not None else "n/a"

    carrier_med = _stat_val(ta, "carrier_transit_days", "median_val")
    carrier_med_str = f"{carrier_med:.1f} days" if carrier_med is not None else "n/a"
    carrier_p90 = _stat_val(ta, "carrier_transit_days", "p90")
    carrier_p90_str = f"{carrier_p90:.1f} days" if carrier_p90 is not None else "n/a"

    total_med = _stat_val(ta, "total_delivery_days", "median_val")
    total_med_str = f"{total_med:.1f} days" if total_med is not None else "n/a"
    total_fence = _stat_val(ta, "total_delivery_days", "upper_fence")
    total_fence_str = f"{total_fence:.1f} days" if total_fence is not None else "n/a"
    total_out_cnt = _stat_val(ta, "total_delivery_days", "high_outlier_count")
    total_out_cnt_str = f"{int(total_out_cnt):,}" if total_out_cnt is not None else "n/a"
    total_out_pct = _stat_val(ta, "total_delivery_days", "high_outlier_pct")
    total_out_pct_str = f"{total_out_pct:.1f}%" if total_out_pct is not None else "n/a"
    total_max = _stat_val(ta, "total_delivery_days", "max_val")
    total_max_str = f"{total_max:.1f} days" if total_max is not None else "n/a"

    promised_med = _stat_val(ta, "promised_lead_days", "median_val")
    promised_med_str = f"{promised_med:.1f} days" if promised_med is not None else "n/a"
    delta_med = _stat_val(ta, "sla_delta_days", "median_val")
    delta_early_str = f"{abs(delta_med):.1f} days early" if delta_med is not None else "n/a"

    # Extract concrete review-cliff figures safely (works on both CI & full Olist)
    sla_df = bundle.sla_vs_reviews.set_index("bucket_order")
    very_early_1star = f"{sla_df.loc[1, 'pct_1_star']:.1f}%" if 1 in sla_df.index else "n/a"
    very_early_mean = f"{sla_df.loc[1, 'mean_review_score']:.2f}" if 1 in sla_df.index else "n/a"
    early_1star = f"{sla_df.loc[2, 'pct_1_star']:.1f}%" if 2 in sla_df.index else "n/a"
    early_mean = f"{sla_df.loc[2, 'mean_review_score']:.2f}" if 2 in sla_df.index else "n/a"
    same_day_1star = f"{sla_df.loc[3, 'pct_1_star']:.1f}%" if 3 in sla_df.index else "n/a"
    same_day_mean = f"{sla_df.loc[3, 'mean_review_score']:.2f}" if 3 in sla_df.index else "n/a"
    late_1_3_1star = f"{sla_df.loc[4, 'pct_1_star']:.1f}%" if 4 in sla_df.index else "n/a"
    late_1_3_mean = f"{sla_df.loc[4, 'mean_review_score']:.2f}" if 4 in sla_df.index else "n/a"
    late_4_7_1star = f"{sla_df.loc[5, 'pct_1_star']:.1f}%" if 5 in sla_df.index else "n/a"
    late_gt7_1star = f"{sla_df.loc[6, 'pct_1_star']:.1f}%" if 6 in sla_df.index else "n/a"
    late_gt7_mean = f"{sla_df.loc[6, 'mean_review_score']:.2f}" if 6 in sla_df.index else "n/a"

    # Extract lane comparison figures dynamically
    lane_idx = bundle.lane_transit_sla.set_index("lane_type")
    same_state_med = (
        f"{lane_idx.loc['Same-State', 'median_carrier_days']:.1f} days"
        if "Same-State" in lane_idx.index
        else "n/a"
    )
    same_state_p90 = (
        f"{lane_idx.loc['Same-State', 'p90_carrier_days']:.1f} days"
        if "Same-State" in lane_idx.index
        else "n/a"
    )
    interstate_med = (
        f"{lane_idx.loc['Interstate', 'median_carrier_days']:.1f} days"
        if "Interstate" in lane_idx.index
        else "n/a"
    )
    interstate_p90 = (
        f"{lane_idx.loc['Interstate', 'p90_carrier_days']:.1f} days"
        if "Interstate" in lane_idx.index
        else "n/a"
    )
    interstate_share = (
        f"{lane_idx.loc['Interstate', 'order_share_pct']:.1f}%"
        if "Interstate" in lane_idx.index
        else "n/a"
    )
    same_state_breach = (
        f"{lane_idx.loc['Same-State', 'breach_calendar_pct']:.2f}%"
        if "Same-State" in lane_idx.index
        else "n/a"
    )
    interstate_breach = (
        f"{lane_idx.loc['Interstate', 'breach_calendar_pct']:.2f}%"
        if "Interstate" in lane_idx.index
        else "n/a"
    )
    mixed_cnt = (
        f"{int(lane_idx.loc['Mixed-Lane', 'order_count']):,}"
        if "Mixed-Lane" in lane_idx.index
        else "0"
    )
    mixed_med = (
        f"{lane_idx.loc['Mixed-Lane', 'median_carrier_days']:.1f} days"
        if "Mixed-Lane" in lane_idx.index
        else "n/a"
    )
    mixed_breach = (
        f"{lane_idx.loc['Mixed-Lane', 'breach_calendar_pct']:.2f}%"
        if "Mixed-Lane" in lane_idx.index
        else "n/a"
    )

    corr = bundle.weight_freight_corr
    wb_idx = bundle.weight_vs_freight_bins.set_index("bin_order")
    fr_light = f"R$ {wb_idx.loc[1, 'median_freight']:.2f}" if 1 in wb_idx.index else "n/a"
    fr_1_2kg = f"R$ {wb_idx.loc[4, 'median_freight']:.2f}" if 4 in wb_idx.index else "n/a"
    fr_10_20kg = f"R$ {wb_idx.loc[7, 'median_freight']:.2f}" if 7 in wb_idx.index else "n/a"
    fr_gt20kg = f"R$ {wb_idx.loc[8, 'median_freight']:.2f}" if 8 in wb_idx.index else "n/a"
    max_kg = kpi.max_catalog_weight_g / 1000.0 + 1e-9
    cap_note = (
        f"Note: {kpi.products_at_30kg_cap:,} catalog products tie at exactly 30.00 kg "
        f"(Brazil Correios single-parcel postal cap); only 1 catalog product exceeds it "
        f"at {kpi.max_catalog_weight_g:,.0f} g ({max_kg:.2f} kg). "
        f"Ties are broken deterministically by product_id."
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>Stage 1 Attribute-Level EDA Report | hanif-parcel-sla-engine</title>
<style>
  @page {{
    size: A4;
    margin: 10mm 12mm 11mm 12mm;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Arial, sans-serif;
    color: #111827;
    background: #ffffff;
    font-size: 8.6pt;
    line-height: 1.4;
  }}
  .header-bar {{
    border-bottom: 2px solid #1f2933;
    padding-bottom: 6px;
    margin-bottom: 9px;
    display: flex;
    justify-content: space-between;
    align-items: flex-end;
  }}
  .header-bar h1 {{
    margin: 0 0 2px 0;
    font-size: 15pt;
    font-weight: 700;
    letter-spacing: -0.02em;
    color: #111827;
  }}
  .subtitle {{
    margin: 0;
    font-size: 8.4pt;
    color: #4b5563;
  }}
  .meta-right {{
    text-align: right;
    font-size: 7.7pt;
    color: #4b5563;
    line-height: 1.45;
  }}
  h2 {{
    font-size: 10.8pt;
    font-weight: 700;
    color: #1f2933;
    border-bottom: 1px solid #d1d5db;
    padding-bottom: 2px;
    margin: 10px 0 6px 0;
    letter-spacing: -0.01em;
  }}
  h3 {{
    font-size: 8.7pt;
    font-weight: 700;
    color: #1f2933;
    margin: 0 0 4px 0;
  }}
  p {{ margin: 0 0 5px 0; color: #374151; }}
  .kpi-grid {{
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 7px;
    margin: 7px 0 9px 0;
  }}
  .kpi-card {{
    border: 1px solid #d1d5db;
    border-top: 3px solid #1f2933;
    padding: 6px 8px;
    background: #f9fafb;
  }}
  .kpi-card.breach-card {{
    border-top-color: #991b1b;
    background: #fffafa;
  }}
  .kpi-label {{
    font-size: 7.1pt;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: #4b5563;
    margin-bottom: 3px;
  }}
  .kpi-value {{
    font-size: 14pt;
    font-weight: 700;
    color: #111827;
    font-variant-numeric: tabular-nums;
    line-height: 1.15;
  }}
  .kpi-value.breach {{ color: #991b1b; }}
  .kpi-sub {{
    font-size: 7.1pt;
    color: #4b5563;
    margin-top: 3px;
  }}
  .glossary-grid {{
    display: grid;
    grid-template-columns: repeat(2, 1fr);
    gap: 6px 12px;
    border: 1px solid #d1d5db;
    background: #f9fafb;
    padding: 7px 10px;
    margin: 7px 0 10px 0;
    font-size: 7.8pt;
    color: #374151;
  }}
  .glossary-title {{
    grid-column: 1 / -1;
    font-weight: 700;
    font-size: 8.2pt;
    color: #111827;
    border-bottom: 1px solid #e5e7eb;
    padding-bottom: 2px;
    margin-bottom: 1px;
  }}
  .callout {{
    border-left: 3px solid #1f2933;
    background: #f9fafb;
    padding: 7px 10px;
    margin: 7px 0 9px 0;
    font-size: 8.1pt;
    color: #374151;
  }}
  .callout.breach-callout {{
    border-left-color: #991b1b;
    background: #fffafa;
  }}
  .analysis-box {{
    border-left: 3px solid #4b5563;
    background: #f9fafb;
    padding: 6px 10px;
    margin: 5px 0 9px 0;
    font-size: 8.0pt;
    color: #374151;
  }}
  .analysis-box.breach-analysis {{
    border-left-color: #991b1b;
    background: #fffafa;
  }}
  .analysis-title {{
    font-weight: 700;
    color: #111827;
    margin-bottom: 3px;
    font-size: 8.2pt;
  }}
  .pill-row {{
    display: flex;
    flex-wrap: wrap;
    gap: 5px;
    margin: 4px 0 9px 0;
  }}
  .pill {{
    display: inline-block;
    border: 1px solid #d1d5db;
    background: #f9fafb;
    padding: 2px 6px;
    font-size: 7.4pt;
    color: #374151;
    font-variant-numeric: tabular-nums;
  }}
  table {{
    width: 100%;
    border-collapse: collapse;
    margin: 5px 0 7px 0;
    font-size: 7.4pt;
    font-variant-numeric: tabular-nums;
  }}
  table.compact {{ font-size: 7.1pt; margin: 3px 0 4px 0; }}
  th {{
    background: #f3f4f6;
    color: #1f2933;
    font-weight: 700;
    text-align: right;
    padding: 3.5px 5px;
    border-top: 1px solid #1f2933;
    border-bottom: 1px solid #9ca3af;
    white-space: nowrap;
  }}
  td {{
    text-align: right;
    padding: 3px 5px;
    border-bottom: 1px solid #e5e7eb;
    color: #1f2933;
  }}
  table.compact td {{ padding: 2.5px 5px; }}
  th.left, td.left {{ text-align: left; }}
  th.center, td.center {{ text-align: center; }}
  .strong {{ font-weight: 700; color: #111827; }}
  .muted {{ color: #4b5563; }}
  .mono {{
    font-family: "Cascadia Mono", Consolas, monospace;
    font-size: 6.35pt;
    white-space: nowrap;
  }}
  .breach {{ color: #991b1b; font-weight: 700; }}
  tr.breach-row td {{ background: #fffafa; }}
  tr.highlight-row td {{ background: #f3f4f6; }}
  .chart-box {{
    margin: 5px 0 5px 0;
    border: 1px solid #e5e7eb;
    padding: 5px 6px;
    background: #ffffff;
  }}
  .chart-box svg {{
    width: 100%;
    height: auto;
    display: block;
  }}
  .caption {{
    font-size: 7.3pt;
    color: #4b5563;
    margin-top: 3px;
  }}
  .table-note {{
    font-size: 7.1pt;
    color: #4b5563;
    margin: 2px 0 0 0;
  }}
  .card {{
    margin-bottom: 6px;
  }}
  .avoid-break {{ break-inside: avoid; page-break-inside: avoid; }}
  .page-break {{ break-before: page; page-break-before: always; }}
  ul.tight {{
    margin: 3px 0 2px 0;
    padding-left: 16px;
  }}
  ul.tight li {{
    margin-bottom: 2.5px;
    font-size: 7.95pt;
    color: #374151;
  }}
  .footer-note {{
    margin-top: 9px;
    padding-top: 5px;
    border-top: 1px solid #d1d5db;
    font-size: 7.2pt;
    color: #6b7280;
    display: flex;
    justify-content: space-between;
  }}
</style>
</head>
<body>

<!-- ========================= PAGE 1: EXECUTIVE SUMMARY ========================= -->
<div class="header-bar">
  <div>
    <h1>Stage 1 Attribute-Level Exploratory Data Analysis</h1>
    <p class="subtitle">
      hanif-parcel-sla-engine: Plain-English Diagnostics of Delivery Speed,
      Extreme Outliers &amp; Customer Impact
    </p>
  </div>
  <div class="meta-right">
    <div><strong>Methodology:</strong> Taniar &amp; Rahayu (2021), Ch. 20.2.3&ndash;20.2.5</div>
    <div>
      <strong>Order Window:</strong> {html.escape(kpi.min_purchase_date)} to
      {html.escape(kpi.max_purchase_date)}
    </div>
    <div>
      <strong>Generated:</strong> {html.escape(stamp)} |
      Source: PostgreSQL 16 (<code>clean_oltp</code>)
    </div>
  </div>
</div>

<p>
  Before designing our dimensional Data Warehouse (Stage 2) or building our late-delivery
  early-warning model (v2), this report gets to know the cleaned Olist e-commerce dataset
  (<code>clean_oltp</code>). Following David Taniar &amp; Wenny Rahayu&rsquo;s
  <em>Data Warehousing and Analytics</em> (Springer, 2021, Ch. 20.2.3&ndash;20.2.5), we
  measure how fast orders actually move from checkout to doorstep, inspect extreme outliers,
  and test how delays, parcel weight, and interstate shipping affect costs and customer reviews.
</p>

<div class="kpi-grid">
  <div class="kpi-card">
    <div class="kpi-label">Delivered Orders Analyzed</div>
    <div class="kpi-value">{kpi.delivered_sla_valid:,}</div>
    <div class="kpi-sub">
      of {kpi.delivered_orders:,} delivered ({kpi.total_orders:,} total;
      {kpi.quarantined_sla_orders:,} flagged in Stage 1 DQ)
    </div>
  </div>
  <div class="kpi-card breach-card">
    <div class="kpi-label">SLA Breach (Calendar-Day)</div>
    <div class="kpi-value breach">{kpi.breach_calendar_pct:.2f}%</div>
    <div class="kpi-sub">
      {kpi.breach_calendar_count:,} orders arrived 1+ calendar day past promised date
    </div>
  </div>
  <div class="kpi-card breach-card">
    <div class="kpi-label">SLA Breach (Midnight-TS)</div>
    <div class="kpi-value breach">{kpi.breach_timestamp_pct:.2f}%</div>
    <div class="kpi-sub">
      {kpi.breach_timestamp_count:,} orders arrived after <code>00:00</code> on promised date
    </div>
  </div>
  <div class="kpi-card">
    <div class="kpi-label">Same-Day Midnight Gap</div>
    <div class="kpi-value">{kpi.same_day_midnight_gap_count:,}</div>
    <div class="kpi-sub">
      Delivered on promised day; {kpi.reviewed_sla_valid_orders:,} reviewed
      ({kpi.missing_review_sla_valid_orders:,} no review)
    </div>
  </div>
</div>

<div class="callout breach-callout">
  <strong>Why Two Late-Delivery Rates Are Shown Above:</strong> Every promised delivery date in
  Olist is recorded at midnight (<code>00:00:00</code>, e.g., May 10 00:00), whereas actual
  deliveries happen during the daytime (e.g., May 10 14:30). A naive timestamp check marks those
  <strong>{kpi.same_day_midnight_gap_count:,}</strong> same-day deliveries as &ldquo;late&rdquo;,
  bumping the breach rate from <strong>{kpi.breach_calendar_pct:.2f}%</strong> to
  <strong>{kpi.breach_timestamp_pct:.2f}%</strong>. Page 4 checks customer star ratings for
  those exact same-day orders to see whether buyers actually considered them on time.
</div>

<div class="glossary-grid">
  <div class="glossary-title">How to Read the Statistics in This Report (Quick Guide)</div>
  <div>
    <strong>Median vs. Mean (Average):</strong> The <em>Median</em> is the exact middle order
    (50% faster, 50% slower). The <em>Mean</em> gets pulled upward by a small handful of
    severely delayed parcels, so a big gap between them signals a &ldquo;long tail&rdquo; of
    slow orders.
  </div>
  <div>
    <strong>Q1, Q3 &amp; Middle 50%:</strong> <em>Q1</em> (25th percentile) and <em>Q3</em>
    (75th percentile) bracket the middle half of all orders, showing what a &ldquo;normal&rdquo;
    shipment looks like without extreme edge cases.
  </div>
  <div>
    <strong>P90 &amp; P99 (Slow Tail):</strong> <em>P90</em> means 90% of orders finished faster
    and the slowest 10% took longer; <em>P99</em> marks the worst 1% tail.
  </div>
  <div>
    <strong>Upper Fence &amp; High Outliers:</strong> The statistical cutoff
    (<code>Q3 + 1.5 &times; (Q3 - Q1)</code>) beyond which a delivery time is unusually extreme
    compared to normal operations.
  </div>
</div>

<h3>
  Order Status Breakdown ({kpi.total_orders:,} Total Orders in <code>clean_oltp.orders</code>)
</h3>
<div class="pill-row">{_build_status_pills(kpi.order_status_counts)}</div>

<h2>
  1. Delivery Speed &amp; Order Lifecycle Scorecard (&sect;20.2.3.1 &amp; &sect;20.2.3.3)
</h2>
<p>
  Every timing step below is measured across all <strong>{kpi.delivered_sla_valid:,}</strong>
  delivered orders with clean, chronologically valid timestamps
  (<code>sql/eda/01_theme_a_basic_stats.sql</code>).
</p>

<table>
  <thead>
    <tr>
      <th class="left">Lifecycle Step</th>
      <th>Nulls</th>
      <th>Zeros</th>
      <th>Min</th>
      <th>Q1</th>
      <th>Median</th>
      <th>Mean</th>
      <th>Q3</th>
      <th>P90</th>
      <th>P99</th>
      <th>Max</th>
      <th>Skew</th>
      <th>Upper Fence</th>
      <th>High Outliers</th>
    </tr>
  </thead>
  <tbody>
    {_build_theme_a_table_rows(bundle.theme_a_stats)}
  </tbody>
</table>

<div class="callout avoid-break">
  <strong>Plain-English Summary of the Scorecard:</strong> A typical Olist order takes
  <strong>{total_med_str}</strong> from checkout to doorstep, broken into three legs:
  payment approval (typical <strong>{appr_med_mins}</strong>), seller packing &amp; handoff
  (<strong>{handoff_med_str}</strong>), and courier transit (<strong>{carrier_med_str}</strong>).
  Olist sets generous delivery promises (typical <strong>{promised_med_str}</strong>), so the
  typical parcel arrives <strong>{delta_early_str}</strong>, yet every single metric has
  a higher Mean than Median (positive Skew), showing a minority of extreme slow shipments that
  stretch up to <strong>{total_max_str}</strong>.
</div>

<!-- =================== PAGE 2: FIGURE 1 & FIGURE 2 + EXPLANATIONS =================== -->
<div class="page-break"></div>

<h2>
  2. Visualizing Delivery Timings: Shapes &amp; Extreme Tails (&sect;20.2.3.2 &amp; &sect;20.2.3.3)
</h2>

<div class="chart-box avoid-break">
  {charts.theme_a_histograms_svg}
  <div class="caption">
    <strong>Figure 1 (Count Distributions / Histograms):</strong> Each bar counts how many
    orders fell into that time window (trimmed at the 99th percentile so extreme outliers do
    not squash the chart). Solid black line = Median (typical order); dashed line = Mean (average);
    crimson shading on the bottom-right panel marks late orders past <code>0d</code>.
  </div>
</div>

<div class="analysis-box avoid-break">
  <div class="analysis-title">What Figure 1 Shows &amp; What It Means</div>
  <ul class="tight">
    <li>
      <strong>Why none of these look like a symmetric bell curve:</strong> All five duration charts
      spike sharply on the left and trail off slowly to the right (&ldquo;right-skewed&rdquo;).
      Most deliveries run smoothly, while a smaller tail drags on for weeks. That gap pulls the
      dashed Mean noticeably to the right of the solid Median.
    </li>
    <li>
      <strong>Payment Approval hides two very different behaviors:</strong> Half of orders are
      approved in just <strong>{appr_med_mins}</strong> (instant credit-card checkout), yet the
      average looks like <strong>{appr_mean_str}</strong> because Brazilian <em>boleto</em>
      (bank slip) payments often wait 1&ndash;3 days to clear.
    </li>
    <li>
      <strong>Couriers, not sellers, drive wait time:</strong> Sellers typically hand parcels over
      in <strong>{handoff_med_str}</strong> (75% within <strong>{handoff_q3_str}</strong>), whereas
      carrier transit takes <strong>{carrier_med_str}</strong> typically and
      <strong>{carrier_p90_str}</strong> for the slowest 10%.
    </li>
    <li>
      <strong>Conservative promises create a built-in safety buffer:</strong> Because promised lead
      time (<strong>{promised_med_str}</strong> typical) is more than double actual delivery time
      (<strong>{total_med_str}</strong>), the bottom-right <em>SLA Delta</em> bell sits mostly in
      negative territory (arriving <strong>{delta_early_str}</strong>), leaving a smaller crimson
      tail of late deliveries on the right.
    </li>
  </ul>
</div>

<div class="chart-box avoid-break">
  {charts.theme_a_boxplots_svg}
  <div class="caption">
    <strong>Figure 2 (Boxplots &amp; Outlier Cutoffs):</strong> Each grey box spans the middle
    50% of orders (Q1 to Q3) with a dark bar at the median. Crimson diamonds mark the statistical
    &ldquo;unusually slow&rdquo; cutoff (Upper Fence), labeled with how many orders exceed it.
  </div>
</div>

<div class="analysis-box avoid-break">
  <div class="analysis-title">What Figure 2 Shows &amp; What It Means</div>
  <ul class="tight">
    <li>
      <strong>How to read it at a glance:</strong> A narrow grey box means predictable timing;
      a wide box means high variability. <em>Seller Handoff</em> is tight and consistent, whereas
      <em>Carrier Transit</em> and <em>Total Delivery</em> spread much wider.
    </li>
    <li>
      <strong>Why averages hide real customer pain:</strong> On <em>Total Delivery</em>,
      <strong>{total_out_cnt_str} orders ({total_out_pct_str})</strong> cross the
      <strong>{total_fence_str}</strong> extreme-delay cutoff, reaching up to
      <strong>{total_max_str}</strong> (~7 months). Even though 95% of orders look healthy inside
      the whiskers, that 5% tail drives severe customer dissatisfaction (proved on Page 4).
    </li>
  </ul>
</div>

<!-- =================== PAGE 3: ALL 5 EXTREME OUTLIER SPOTLIGHTS =================== -->
<div class="page-break"></div>

<h2>3. Inspecting Real Extreme Outliers (&sect;20.2.4 &ldquo;Search Records&rdquo;)</h2>
<p>
  Charts tell us outliers exist; pulling the actual top-5 records directly from PostgreSQL
  (<code>sql/eda/02_extreme_outliers.sql</code>) reveals <em>why</em> they happened,
  whether they are genuine heavy/long-haul shipments or unusual edge cases.
</p>

{_build_spotlight_section(bundle.extreme_outliers, "slowest_deliveries")}
{_build_spotlight_section(bundle.extreme_outliers, "heaviest_orders")}
{_build_spotlight_section(bundle.extreme_outliers, "heaviest_products", note=cap_note)}
{_build_spotlight_section(bundle.extreme_outliers, "highest_item_prices")}
{_build_spotlight_section(
    bundle.extreme_outliers,
    "worst_freight_to_price_ratio",
    note=(
        "Extreme ratios happen when tiny sub-R$ 1.00 promotional/hardware items "
        "pay standard interstate parcel shipping (~R$ 18-22)."
    ),
)}

<div class="analysis-box avoid-break">
  <div class="analysis-title">What These Extreme Records Tell Us in Plain English</div>
  <ul class="tight">
    <li>
      <strong>Slowest deliveries (195&ndash;210 days):</strong> Nearly the entire wait happened
      <em>after</em> courier pickup (188&ndash;205 days in carrier transit) on long interstate
      routes (e.g., MG/SP to PA, PI, SE), pointing to lost or stalled parcels rather than slow
      sellers.
    </li>
    <li>
      <strong>Heaviest shipments vs. heaviest products:</strong> Single products top out at
      <strong>30.00 kg</strong> (Brazil&rsquo;s Correios postal limit, shared by
      {kpi.products_at_30kg_cap:,} SKUs, with one 40.43 kg exception), but multi-item bulk orders
      (6&ndash;10 items) reach <strong>112&ndash;184 kg</strong> and up to
      <strong>R$ 1,795</strong> in shipping fees.
    </li>
    <li>
      <strong>Highest prices &amp; worst shipping ratios:</strong> Both extremes are realistic
      commercial transactions (R$ 4.7k&ndash;6.7k appliances/computers on one end; R$ 0.85 small
      parts paying R$ 18&ndash;22 interstate shipping on the other). These are legitimate records to
      keep in our warehouse rather than deleting as dirty data.
    </li>
  </ul>
</div>

<!-- ================= PAGE 4: MULTI-ATTRIBUTE CHECK #1 (SLA VS REVIEWS) ================= -->
<div class="page-break"></div>

<h2>
  4. Multi-Attribute Check #1: Do Late Deliveries Really Drive 1-Star Reviews? (&sect;20.2.5)
</h2>
<p>
  Every delivered SLA-valid order is matched to its latest customer review
  (<code>sql/eda/03_sla_vs_reviews.sql</code>) and grouped by how many calendar days early or
  late it arrived. We intentionally give <strong><code>0d (Promised Day)</code></strong> its own
  group so we can test how customers react when a package arrives on the exact promised date.
</p>

<div class="chart-box avoid-break">
  {charts.sla_vs_reviews_svg}
  <div class="caption">
    <strong>Figure 3 (Delivery Lateness vs. Customer Reviews):</strong> Left panel: height of
    each bar shows the % of buyers leaving a 1-star review, while the black line tracks the
    average star score (1 to 5). Right panel: total order count in each group.
  </div>
</div>

<div class="analysis-box breach-analysis avoid-break">
  <div class="analysis-title">What Figure 3 Shows &amp; What It Means</div>
  <ul class="tight">
    <li>
      <strong>Early deliveries keep buyers happy:</strong> The vast majority of orders arrive at
      least 1 day early (top two bars on the right) and average
      <strong>{early_mean}&ndash;{very_early_mean} stars</strong>, with only
      <strong>{very_early_1star}&ndash;{early_1star}</strong> leaving 1-star complaints.
    </li>
    <li>
      <strong>Answering the &ldquo;midnight timestamp&rdquo; puzzle:</strong> Buyers whose parcel
      arrived on <strong><code>0d (Promised Day)</code></strong> gave an average of
      <strong>{same_day_mean} stars</strong> and only <strong>{same_day_1star}</strong> 1-star
      reviews, almost identical to early arrivals! That proves customers treat arriving
      anytime on the promised calendar day as <strong>on time</strong>, confirming Calendar-Day
      Breach (<strong>{kpi.breach_calendar_pct:.2f}%</strong>) is the real business metric.
    </li>
    <li>
      <strong>The brutal post-deadline cliff:</strong> Missing the promised date by just
      <strong>1&ndash;3 days</strong> makes 1-star reviews <strong>jump 3&times;</strong>
      (from <strong>{same_day_1star}</strong> to <strong>{late_1_3_1star}</strong>; mean drops to
      <strong>{late_1_3_mean}</strong>). By <strong>4&ndash;7 days late</strong>,
      <strong>{late_4_7_1star}</strong> leave 1 star, and past <strong>7 days late</strong>,
      <strong>{late_gt7_1star}</strong> (7 out of 10 buyers!) give 1 star (mean
      <strong>{late_gt7_mean}</strong>), and two-thirds write angry comments.
    </li>
    <li>
      <strong>Why this justifies our v2 ML engine:</strong> Even though late orders are only
      ~7% of shipments, they cause a disproportionate share of 1-star reviews and churn. Catching
      at-risk parcels early enough to warn buyers or expedite shipping has huge real-world payoff.
    </li>
  </ul>
</div>

<table class="compact avoid-break">
  <thead>
    <tr>
      <th class="left">Calendar-Day Lateness Group</th>
      <th>Orders</th>
      <th>Reviewed</th>
      <th>Mean Score</th>
      <th>Median</th>
      <th>% 1-Star</th>
      <th>% 5-Star</th>
      <th>% Comment</th>
    </tr>
  </thead>
  <tbody>
    {_build_sla_reviews_table(bundle.sla_vs_reviews)}
  </tbody>
</table>

<!-- ================= PAGE 5: MULTI-ATTRIBUTE CHECK #2 (WEIGHT VS FREIGHT) ================= -->
<div class="page-break"></div>

<h2>
  5. Multi-Attribute Check #2: How Much Does Parcel Weight Drive Shipping Cost? (&sect;20.2.5)
</h2>
<p>
  Across all <strong>{corr.n_pairs:,}</strong> shipped line items with a known weight
  ({kpi.zero_freight_items:,} with free shipping at R$ 0.00;
  <code>sql/eda/04_weight_vs_freight_bins.sql</code>), we test whether heavier items reliably
  cost more to ship, or whether something else (like shipping distance) matters just as much.
</p>

<div class="chart-box avoid-break">
  {charts.weight_vs_freight_svg}
  <div class="caption">
    <strong>Figure 4 (Product Weight vs. Shipping Cost):</strong> Faint grey dots are real
    shipped items (stretched horizontally on a log scale so both 100 g items and 30 kg boxes
    fit legibly). The solid black line connects the typical (median) shipping fee in each weight
    tier, and the shaded grey ribbon shows the normal spread (middle 50% of fees, Q1&ndash;Q3).
  </div>
</div>

<div class="analysis-box avoid-break">
  <div class="analysis-title">What Figure 4 Shows &amp; What It Means</div>
  <ul class="tight">
    <li>
      <strong>Light parcels barely change price by weight:</strong> Moving from tiny packages
      (&le;250 g) all the way up to 2 kg raises the typical shipping fee by only ~R$ 3
      (from <strong>{fr_light}</strong> to <strong>{fr_1_2kg}</strong>). In this flat zone,
      the grey dots scatter vertically from R$ 8 to R$ 40+, meaning <strong>how far the parcel
      travels</strong> (route distance) matters far more than whether it weighs 200 g or 1 kg.
    </li>
    <li>
      <strong>Heavy parcels trigger steep shipping jumps:</strong> Above 5 kg, the black median
      line climbs rapidly, reaching <strong>{fr_10_20kg}</strong> for 10&ndash;20 kg items
      and <strong>{fr_gt20kg}</strong> above 20 kg, with the grey IQR ribbon widening dramatically
      because shipping a 25 kg box across states is vastly pricier than shipping it locally.
    </li>
    <li>
      <strong>What Pearson r ({corr.pearson_r:.3f}) vs. Spearman &rho; ({corr.spearman_rho:.3f})
      means in plain English:</strong> Both numbers run from 0 (no link) to 1 (perfect link).
      <em>Pearson r</em> is higher (<strong>{corr.pearson_r:.3f}</strong>) because heavy
      10&ndash;30 kg boxes pull the straight-line trend strongly upward. <em>Spearman &rho;</em>
      checks whether &ldquo;heavier always ranks pricier&rdquo; across <em>all</em> items.
      It is lower (<strong>{corr.spearman_rho:.3f}</strong>) precisely because most items are light
      (&lt;2 kg), where shipping distance scrambles the ranking.
    </li>
  </ul>
</div>

<table class="compact avoid-break">
  <thead>
    <tr>
      <th class="left">Weight Bracket</th>
      <th>Line Items</th>
      <th>Typical Weight</th>
      <th>Q1 Freight</th>
      <th>Median Freight</th>
      <th>Mean Freight</th>
      <th>Q3 Freight</th>
      <th>Median Freight / Price</th>
    </tr>
  </thead>
  <tbody>
    {_build_weight_bins_table(bundle.weight_vs_freight_bins)}
  </tbody>
</table>

<!-- ================= PAGE 6: MULTI-ATTRIBUTE CHECK #3 (LANES) + NEXT STAGES ================= -->
<div class="page-break"></div>

<h2>
  6. Multi-Attribute Check #3: Local (Same-State) vs. Cross-State Shipping (&sect;20.2.5)
</h2>
<p>
  Every delivered SLA-valid order is grouped into one of three non-overlapping route types
  (<code>sql/eda/05_lane_transit_sla.sql</code>): <strong>Same-State</strong> (seller and buyer
  in the same Brazilian state), <strong>Interstate</strong> (parcel crosses state borders), or
  <strong>Mixed-Lane</strong> (multi-item order combining both local and out-of-state sellers).
  All three sum cleanly to <strong>{kpi.delivered_sla_valid:,}</strong> orders.
</p>

<div class="chart-box avoid-break">
  {charts.lane_comparison_svg}
  <div class="caption">
    <strong>Figure 5 (Same-State vs. Interstate vs. Mixed-Lane):</strong> Left panel: each
    horizontal bar connects the typical courier travel time (black dot) to the slow-10% tail
    (P90, crimson diamond); a longer bar means less predictable delivery. Right panel:
    true Calendar-Day late rate (crimson) vs. Midnight-Timestamp late rate (grey).
  </div>
</div>

<div class="analysis-box avoid-break">
  <div class="analysis-title">What Figure 5 Shows &amp; What It Means</div>
  <ul class="tight">
    <li>
      <strong>Most Olist orders travel long distance:</strong> Nearly two-thirds
      (<strong>{interstate_share}</strong>) cross state borders (largely because sellers cluster
      heavily in S&atilde;o Paulo while buyers live across all 27 Brazilian states).
    </li>
    <li>
      <strong>Crossing a state border stretches wait times 2.5&times; and doubles lateness:</strong>
      Local same-state parcels typically spend <strong>{same_state_med}</strong> with the courier
      (worst 10% take <strong>{same_state_p90}</strong>) and miss the deadline only
      <strong>{same_state_breach}</strong> of the time. Interstate parcels take
      <strong>{interstate_med}</strong> typically, stretch to <strong>{interstate_p90}</strong> at
      the slow-10% tail, and miss deadlines at <strong>{interstate_breach}</strong>
      (nearly double!).
    </li>
    <li>
      <strong>Why Mixed-Lane ({mixed_cnt} orders) looks surprisingly fast:</strong> Multi-seller
      mixed baskets show a <strong>{mixed_med}</strong> typical transit and only
      <strong>{mixed_breach}</strong> late rate, likely because Olist buffers multi-seller
      orders with wider promised delivery windows. Keeping them as an explicit third bucket prevents
      silently dropping or misclassifying them.
    </li>
  </ul>
</div>

<table class="compact avoid-break">
  <thead>
    <tr>
      <th class="left">Order Route Type</th>
      <th>Orders</th>
      <th>Share</th>
      <th>Median Carrier</th>
      <th>Mean Carrier</th>
      <th>P90 Carrier</th>
      <th>Median Total</th>
      <th>Calendar Breach</th>
      <th>Midnight-TS Breach</th>
    </tr>
  </thead>
  <tbody>
    {_build_lane_table(bundle.lane_transit_sla)}
  </tbody>
</table>

<div class="callout avoid-break">
  <strong>How These Findings Guide What We Build Next:</strong>
  <ul class="tight">
    <li>
      <strong>Stage 2 (Core Star Schema):</strong> Because delivery times and freight are heavily
      skewed (Means &gt; Medians), we will store raw, exact line-item numbers rather than
      pre-averaged summaries, and track <em>both</em> seller origin and customer destination
      geography separately so interstate routes are easy to slice.
    </li>
    <li>
      <strong>Stage 3 (Bridge Tables):</strong> Finding {mixed_cnt} multi-seller mixed-lane orders
      (alongside split credit-card/voucher payments) proves why Stage 3 needs Bridge Tables so
      order-level totals never get accidentally double-counted.
    </li>
    <li>
      <strong>Stage 7 (v2 SLA Risk &amp; Intervention Engine):</strong> The steep 1-star cliff
      starting at just 1&ndash;3 days late (<strong>{late_1_3_1star}</strong> &rarr;
      <strong>{late_gt7_1star}</strong>) plus wide interstate unpredictability
      (<strong>{interstate_p90}</strong> P90) shows why predicting a <em>range of likely arrival
      times</em> and flagging high-risk orders early beats a simple average-days guess.
    </li>
  </ul>
</div>

<div class="footer-note">
  <span>hanif-parcel-sla-engine | Stage 1 Attribute-Level EDA Report</span>
  <span>Reproducible via: <code>python -m parcel_sla.stage1_eda_report</code></span>
</div>

</body>
</html>
"""


def generate_stage1_eda_pdf(
    settings: Settings | None = None,
    output_pdf: Path = DEFAULT_OUTPUT_PDF,
    browser_path: Path | None = None,
    keep_html_path: Path | None = None,
) -> Path:
    """Query `clean_oltp`, render SVG charts, and print the editorial PDF via Edge/Chrome."""
    cfg = settings if settings is not None else load_settings()
    with get_connection(cfg) as conn:
        bundle = load_stage1_eda_bundle(conn)
    charts = render_all_charts(bundle)
    html_doc = build_report_html(bundle, charts)
    return render_html_to_pdf(
        html_doc,
        output_pdf_path=output_pdf,
        browser_path=browser_path,
        keep_html_path=keep_html_path,
    )


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate the Stage 1 Attribute-Level EDA editorial PDF report."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PDF,
        help="Destination PDF path (default: docs/reports/stage1_attribute_eda.pdf).",
    )
    parser.add_argument(
        "--browser",
        type=Path,
        default=None,
        help="Optional explicit path to msedge.exe / chrome.exe for headless PDF printing.",
    )
    parser.add_argument(
        "--keep-html",
        type=Path,
        default=None,
        help="Optional path to save the intermediate HTML preview (gitignored in docs/reports/).",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    args = _parse_args(argv)
    pdf_path = generate_stage1_eda_pdf(
        output_pdf=args.output,
        browser_path=args.browser,
        keep_html_path=args.keep_html,
    )
    size_kb = pdf_path.stat().st_size / 1024.0
    print(f"Generated Stage 1 EDA PDF: {pdf_path} ({size_kb:.1f} KB)")


if __name__ == "__main__":
    main()
