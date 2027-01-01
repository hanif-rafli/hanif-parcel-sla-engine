"""Editorial monochrome matplotlib SVG chart builders for the Stage 1 Attribute EDA report.

Palette rules:
  - Utilitarian editorial monochrome: charcoal (`#1f2933`), slate (`#4b5563`),
    muted grey (`#9ca3af`), light grid (`#e5e7eb`), white background.
  - One restrained dark-crimson accent (`#991b1b`) reserved strictly for SLA breach
    thresholds, post-deadline bars, and Tukey 1.5 x IQR upper outlier fences.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from parcel_sla.stage1_eda_data import Stage1EdaBundle

INK = "#111827"
CHARCOAL = "#1f2933"
SLATE = "#4b5563"
MUTED = "#9ca3af"
FILL_LIGHT = "#d1d5db"
FILL_SOFT = "#f3f4f6"
GRID = "#e5e7eb"
BREACH = "#991b1b"
BREACH_SOFT = "#fee2e2"

ATTR_LABELS: dict[str, str] = {
    "approval_delay_hours": "Approval Delay (hours)",
    "seller_handoff_days": "Seller Handoff (days)",
    "carrier_transit_days": "Carrier Transit (days)",
    "total_delivery_days": "Total Delivery (days)",
    "promised_lead_days": "Promised Lead Time (days)",
    "sla_delta_days": "SLA Delta vs. Midnight Est. (days)",
}


@dataclass(frozen=True)
class Stage1EdaCharts:
    """All 5 inline SVG figures embedded in the editorial PDF report."""

    theme_a_histograms_svg: str
    theme_a_boxplots_svg: str
    sla_vs_reviews_svg: str
    weight_vs_freight_svg: str
    lane_comparison_svg: str


def _apply_editorial_rc() -> None:
    plt.rcParams.update(
        {
            "font.family": "sans-serif",
            "font.sans-serif": ["DejaVu Sans", "Arial", "Helvetica"],
            "font.size": 8.5,
            "axes.titlesize": 9.2,
            "axes.titleweight": "bold",
            "axes.labelsize": 8.2,
            "axes.edgecolor": "#cbd5e1",
            "axes.linewidth": 0.7,
            "xtick.labelsize": 7.6,
            "ytick.labelsize": 7.6,
            "xtick.color": SLATE,
            "ytick.color": SLATE,
            "text.color": INK,
            "figure.facecolor": "white",
            "axes.facecolor": "white",
            "svg.fonttype": "path",
        }
    )


def _style_axis(ax: plt.Axes, grid_axis: str = "y") -> None:
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.grid(axis=grid_axis, color=GRID, linestyle="--", linewidth=0.6, zorder=0)
    ax.set_axisbelow(True)


def _fig_to_inline_svg(fig: plt.Figure) -> str:
    """Serialize a matplotlib Figure into an inline HTML5-safe `<svg>` snippet."""
    buf = io.StringIO()
    fig.savefig(buf, format="svg", bbox_inches="tight", pad_inches=0.06)
    plt.close(fig)
    raw = buf.getvalue()
    # Strip XML declaration and DOCTYPE so the SVG embeds directly inside HTML5
    cleaned = re.sub(r"^<\?xml[^>]*>\s*", "", raw)
    cleaned = re.sub(r"<!DOCTYPE[^>]*>\s*", "", cleaned)
    return cleaned.strip()


def render_theme_a_histograms_svg(
    raw_timings: pd.DataFrame,
    theme_a_stats: pd.DataFrame,
) -> str:
    """Fig 1 (Ch. 20.2.3.2): 2x3 count histograms for all 6 Theme A timing attributes."""
    _apply_editorial_rc()
    fig, axes = plt.subplots(2, 3, figsize=(10.2, 3.85), constrained_layout=True)
    stats_by_attr = theme_a_stats.set_index("attribute_name")

    for ax, attr in zip(axes.flat, theme_a_stats["attribute_name"], strict=True):
        _style_axis(ax, grid_axis="y")
        row = stats_by_attr.loc[attr]
        vals = raw_timings[attr].dropna().astype(float).to_numpy()
        if len(vals) == 0:
            ax.set_title(ATTR_LABELS.get(attr, attr))
            ax.text(0.5, 0.5, "No data", ha="center", va="center", transform=ax.transAxes)
            continue

        low_clip = float(np.percentile(vals, 0.5)) if attr == "sla_delta_days" else 0.0
        high_clip = float(np.percentile(vals, 99.0))
        if high_clip <= low_clip:
            high_clip = float(np.max(vals)) + 1.0
        clipped = vals[(vals >= low_clip) & (vals <= high_clip)]

        bins = min(32, max(8, len(np.unique(clipped))))
        ax.hist(clipped, bins=bins, color=FILL_LIGHT, edgecolor=SLATE, linewidth=0.45, zorder=2)

        med = float(row["median_val"])
        mean = float(row["mean_val"])
        ax.axvline(med, color=INK, linestyle="-", linewidth=1.35, label="Median", zorder=4)
        ax.axvline(mean, color=SLATE, linestyle="--", linewidth=1.15, label="Mean", zorder=4)

        if attr == "sla_delta_days":
            ax.axvline(0.0, color=BREACH, linestyle="-", linewidth=1.3, zorder=5)
            ax.axvspan(0.0, high_clip, color=BREACH_SOFT, alpha=0.35, zorder=1)
            ax.text(
                1.2,
                0.56,
                "Late (>0d)",
                color=BREACH,
                fontsize=7.0,
                fontweight="bold",
                ha="left",
                va="center",
                transform=ax.get_xaxis_transform(),
                zorder=5,
            )

        skew_str = f"{row['skewness']:.2f}" if pd.notna(row["skewness"]) else "n/a"
        ax.set_title(ATTR_LABELS.get(attr, attr), loc="left", pad=5)
        ax.text(
            0.98,
            0.94,
            (
                f"Med {med:.1f} | Mean {mean:.1f}\n"
                f"P99 {row['p99']:.1f} | Max {row['max_val']:.1f}\n"
                f"Skew {skew_str}"
            ),
            transform=ax.transAxes,
            ha="right",
            va="top",
            fontsize=6.9,
            color=CHARCOAL,
            bbox={"facecolor": "white", "edgecolor": GRID, "alpha": 0.9, "pad": 2.4},
            zorder=6,
        )
        ax.set_ylabel("Orders", fontsize=7.4)

    handles, labels = axes.flat[0].get_legend_handles_labels()
    fig.legend(
        handles,
        labels,
        loc="upper center",
        bbox_to_anchor=(0.5, 1.075),
        ncol=2,
        frameon=False,
        fontsize=7.8,
    )
    return _fig_to_inline_svg(fig)


def render_theme_a_boxplots_svg(
    raw_timings: pd.DataFrame,
    theme_a_stats: pd.DataFrame,
) -> str:
    """Fig 2 (Ch. 20.2.3.3): Horizontal IQR boxplots with 1.5xIQR upper outlier fences."""
    _apply_editorial_rc()
    fig, (ax_hr, ax_day) = plt.subplots(
        2,
        1,
        figsize=(10.2, 3.85),
        gridspec_kw={"height_ratios": [1.0, 3.4]},
        constrained_layout=True,
    )

    stats_by_attr = theme_a_stats.set_index("attribute_name")

    def _draw_group(ax: plt.Axes, attrs: list[str], xlabel: str) -> None:
        _style_axis(ax, grid_axis="x")
        series_list = [raw_timings[a].dropna().astype(float).to_numpy() for a in attrs]
        positions = np.arange(1, len(attrs) + 1)

        bp = ax.boxplot(
            series_list,
            positions=positions,
            orientation="horizontal",
            widths=0.52,
            whis=1.5,
            showfliers=False,
            patch_artist=True,
            medianprops={"color": INK, "linewidth": 1.6},
            whiskerprops={"color": SLATE, "linewidth": 1.0},
            capprops={"color": SLATE, "linewidth": 1.0},
            boxprops={"facecolor": FILL_LIGHT, "edgecolor": CHARCOAL, "linewidth": 0.9},
        )
        _ = bp  # styling applied in-place

        # Determine clean x-range covering Q1..upper_fence cleanly plus room for text annotations
        upper_fences = [float(stats_by_attr.loc[a, "upper_fence"]) for a in attrs]
        max_fence = max(upper_fences) if upper_fences else 10.0
        min_x = min(
            min(float(stats_by_attr.loc[a, "lower_fence"]) for a in attrs),
            0.0,
        )
        if attrs == ["approval_delay_hours"]:
            min_x = -2.0
            x_right = max(max_fence * 2.25, 12.0)
        else:
            min_x = max(min_x, -42.0)
            x_right = max(max_fence * 1.95, 12.0)
        ax.set_xlim(min_x, x_right)

        for idx, attr in enumerate(attrs, start=1):
            row = stats_by_attr.loc[attr]
            uf = float(row["upper_fence"])
            hi_cnt = int(row["high_outlier_count"])
            hi_pct = float(row["high_outlier_pct"])
            max_v = float(row["max_val"])
            ax.plot(uf, idx, marker="D", markersize=4.5, color=BREACH, zorder=5)
            label_x = uf + (x_right - min_x) * 0.015
            ax.text(
                label_x,
                idx,
                (
                    f"Upper fence {uf:.1f}  |  {hi_cnt:,} high outliers "
                    f"({hi_pct:.1f}%, max {max_v:.1f})"
                ),
                va="center",
                ha="left",
                fontsize=7.2,
                color=BREACH if hi_cnt > 0 else SLATE,
            )

        if "sla_delta_days" in attrs:
            ax.axvline(0.0, color=BREACH, linestyle=":", linewidth=1.0, zorder=2)

        ax.set_yticks(positions)
        ax.set_yticklabels([ATTR_LABELS.get(a, a) for a in attrs], fontsize=7.8, color=INK)
        ax.invert_yaxis()
        ax.set_xlabel(xlabel, fontsize=7.8)

    _draw_group(
        ax_hr,
        ["approval_delay_hours"],
        "Hours (trimmed to IQR fence region; flier dots summarized)",
    )
    _draw_group(
        ax_day,
        [
            "seller_handoff_days",
            "carrier_transit_days",
            "total_delivery_days",
            "promised_lead_days",
            "sla_delta_days",
        ],
        "Days (diamond = Tukey Q3 + 1.5 x IQR upper fence; dotted vertical = 0d SLA deadline)",
    )
    return _fig_to_inline_svg(fig)


def render_sla_vs_reviews_svg(sla_reviews: pd.DataFrame) -> str:
    """Fig 3 (Ch. 20.2.5): 1-star review cliff & mean review score across lateness buckets."""
    _apply_editorial_rc()
    fig, (ax_left, ax_right) = plt.subplots(
        1,
        2,
        figsize=(10.2, 3.45),
        gridspec_kw={"width_ratios": [1.55, 1.0]},
        constrained_layout=True,
    )

    labels = sla_reviews["lateness_bucket"].tolist()
    x = np.arange(len(labels))
    pct_1_star = sla_reviews["pct_1_star"].astype(float).to_numpy()
    mean_score = sla_reviews["mean_review_score"].astype(float).to_numpy()
    orders = sla_reviews["order_count"].astype(int).to_numpy()

    # Neutral fills for early/same-day, dark crimson for late buckets (bucket_order >= 4)
    bucket_orders = sla_reviews["bucket_order"].astype(int).to_numpy()
    colors = [
        BREACH if bo >= 4 else (CHARCOAL if bo == 3 else FILL_LIGHT)
        for bo in bucket_orders
    ]
    edge_colors = [BREACH if bo >= 4 else CHARCOAL for bo in bucket_orders]

    _style_axis(ax_left, grid_axis="y")
    bars = ax_left.bar(
        x,
        pct_1_star,
        width=0.58,
        color=colors,
        edgecolor=edge_colors,
        linewidth=0.8,
        zorder=2,
        label="% 1-Star Reviews",
    )
    for bar, val in zip(bars, pct_1_star, strict=True):
        ax_left.text(
            bar.get_x() + bar.get_width() / 2.0,
            val + 1.4,
            f"{val:.1f}%",
            ha="center",
            va="bottom",
            fontsize=7.3,
            fontweight="bold",
            color=BREACH if val >= 20 else CHARCOAL,
        )

    ax_left.set_ylim(0, max(float(np.max(pct_1_star)) * 1.18, 15.0))
    ax_left.set_ylabel("% 1-Star Reviews", color=CHARCOAL)
    ax_left.set_xticks(x)
    ax_left.set_xticklabels(labels, rotation=18, ha="right", fontsize=7.4)
    ax_left.set_title("1-Star Surge & Mean Score by Delivery Lateness", loc="left", pad=6)

    ax_score = ax_left.twinx()
    ax_score.spines["top"].set_visible(False)
    ax_score.spines["right"].set_color(SLATE)
    ax_score.plot(
        x,
        mean_score,
        color=INK,
        marker="o",
        markersize=4.8,
        linewidth=1.6,
        linestyle="-",
        label="Mean Review Score (1-5)",
        zorder=5,
    )
    for xi, sc in zip(x, mean_score, strict=True):
        ax_score.text(
            xi,
            sc + 0.14,
            f"{sc:.2f}",
            ha="center",
            va="bottom",
            fontsize=7.1,
            color=INK,
            bbox={"facecolor": "white", "edgecolor": "none", "alpha": 0.78, "pad": 0.6},
        )
    ax_score.set_ylim(1.0, 5.45)
    ax_score.set_ylabel("Mean Review Score (1-5)", color=INK)

    # Right panel: Order volume per bucket
    _style_axis(ax_right, grid_axis="x")
    y = np.arange(len(labels))
    ax_right.barh(y, orders, height=0.58, color=colors, edgecolor=edge_colors, linewidth=0.75)
    max_ord = max(int(np.max(orders)), 1)
    ax_right.set_xlim(0, max_ord * 1.28)
    for yi, cnt in zip(y, orders, strict=True):
        ax_right.text(
            cnt + max_ord * 0.02,
            yi,
            f"{cnt:,}",
            va="center",
            ha="left",
            fontsize=7.4,
            color=CHARCOAL,
        )
    ax_right.set_yticks(y)
    ax_right.set_yticklabels(labels, fontsize=7.3)
    ax_right.invert_yaxis()
    ax_right.set_xlabel("Delivered SLA-Valid Orders")
    ax_right.set_title("Order Volume per Lateness Bucket", loc="left", pad=6)

    return _fig_to_inline_svg(fig)


def render_weight_vs_freight_svg(
    raw_weight_freight: pd.DataFrame,
    weight_bins: pd.DataFrame,
    corr_pearson: float,
    corr_spearman: float,
    corr_log_pearson: float,
    n_pairs: int,
) -> str:
    """Fig 4 (Ch. 20.2.5): Log-scale weight vs. freight scatter with binned median & IQR band."""
    _apply_editorial_rc()
    fig, ax = plt.subplots(figsize=(10.2, 3.45), constrained_layout=True)
    _style_axis(ax, grid_axis="both")

    clean = raw_weight_freight.dropna()
    if not clean.empty:
        # Deterministic subsample keeps SVG crisp and lightweight without losing visual density
        if len(clean) > 5000:
            rng = np.random.default_rng(42)
            idx = rng.choice(len(clean), size=5000, replace=False)
            sample = clean.iloc[idx]
        else:
            sample = clean

        y_cap = float(np.percentile(clean["freight_value"], 99.0))
        y_cap = max(y_cap, float(weight_bins["q3_freight"].max()) * 1.25, 25.0)
        visible = sample[sample["freight_value"] <= y_cap]

        ax.scatter(
            visible["product_weight_g"],
            visible["freight_value"],
            s=7,
            color=MUTED,
            alpha=0.22,
            edgecolors="none",
            zorder=2,
            label="Line items (sampled, <= P99 freight)",
        )
        ax.set_ylim(0, y_cap * 1.06)

    if not weight_bins.empty:
        bx = weight_bins["median_weight_g"].astype(float).to_numpy()
        bmed = weight_bins["median_freight"].astype(float).to_numpy()
        bq1 = weight_bins["q1_freight"].astype(float).to_numpy()
        bq3 = weight_bins["q3_freight"].astype(float).to_numpy()

        ax.fill_between(
            bx,
            bq1,
            bq3,
            color=SLATE,
            alpha=0.18,
            zorder=3,
            label="Binned Freight IQR (Q1-Q3)",
        )
        ax.plot(
            bx,
            bmed,
            color=INK,
            marker="o",
            markersize=4.8,
            linewidth=1.8,
            zorder=4,
            label="Binned Median Freight",
        )
        for xi, yi in zip(bx, bmed, strict=True):
            ax.text(
                xi,
                yi + (ax.get_ylim()[1] * 0.03),
                f"R${yi:.0f}",
                ha="center",
                va="bottom",
                fontsize=7.0,
                color=INK,
                fontweight="bold",
            )

    ax.set_xscale("log")
    ax.set_xticks([50, 100, 250, 500, 1000, 2000, 5000, 10000, 30000])
    ax.set_xticklabels(["50g", "100g", "250g", "500g", "1kg", "2kg", "5kg", "10kg", "30kg"])
    ax.set_xlabel("Product Weight (log scale; capped at 30 kg Correios limit for 143 SKUs)")
    ax.set_ylabel("Line-Item Freight Value (BRL)")
    ax.set_title(
        "Product Weight vs. Line-Item Freight Value (Binned Median & IQR)",
        loc="left",
        pad=6,
    )

    p_str = f"{corr_pearson:.3f}" if np.isfinite(corr_pearson) else "n/a"
    s_str = f"{corr_spearman:.3f}" if np.isfinite(corr_spearman) else "n/a"
    lp_str = f"{corr_log_pearson:.3f}" if np.isfinite(corr_log_pearson) else "n/a"
    ax.text(
        0.015,
        0.95,
        f"n = {n_pairs:,} line items\n"
        f"Pearson r = {p_str}\n"
        f"Spearman rho = {s_str}\n"
        f"Pearson r (log10 weight) = {lp_str}",
        transform=ax.transAxes,
        ha="left",
        va="top",
        fontsize=7.5,
        color=CHARCOAL,
        bbox={"facecolor": "white", "edgecolor": "#cbd5e1", "alpha": 0.94, "pad": 4.0},
        zorder=6,
    )
    ax.legend(loc="upper right", frameon=True, facecolor="white", edgecolor=GRID, fontsize=7.5)
    return _fig_to_inline_svg(fig)


def render_lane_comparison_svg(lane_df: pd.DataFrame) -> str:
    """Fig 5 (Ch. 20.2.5): Same-State vs. Interstate vs. Mixed-Lane transit & dual SLA breach."""
    _apply_editorial_rc()
    fig, (ax_t, ax_b) = plt.subplots(1, 2, figsize=(10.2, 3.2), constrained_layout=True)

    lanes = lane_df["lane_type"].tolist()
    y = np.arange(len(lanes))
    med = lane_df["median_carrier_days"].astype(float).to_numpy()
    mean = lane_df["mean_carrier_days"].astype(float).to_numpy()
    p90 = lane_df["p90_carrier_days"].astype(float).to_numpy()

    # Left panel: Median / Mean / P90 carrier transit days dumbbell
    _style_axis(ax_t, grid_axis="x")
    for yi, m_val, p90_val in zip(y, med, p90, strict=True):
        ax_t.plot([m_val, p90_val], [yi, yi], color=SLATE, linewidth=2.4, zorder=2)
    ax_t.scatter(med, y, s=55, color=INK, zorder=4, label="Median (Q2)")
    ax_t.scatter(
        mean,
        y,
        s=45,
        color="white",
        edgecolor=CHARCOAL,
        linewidth=1.3,
        zorder=5,
        label="Mean",
    )
    ax_t.scatter(p90, y, s=55, marker="D", color=BREACH, zorder=4, label="P90 Tail")

    max_day = max(float(np.max(p90)) if len(p90) else 10.0, 5.0)
    ax_t.set_xlim(0, max_day * 1.24)
    for yi, m_val, p90_val in zip(y, med, p90, strict=True):
        ax_t.text(
            m_val, yi - 0.24, f"{m_val:.1f}d", ha="center", va="bottom", fontsize=7.2, color=INK
        )
        ax_t.text(
            p90_val + max_day * 0.03,
            yi,
            f"P90: {p90_val:.1f}d",
            ha="left",
            va="center",
            fontsize=7.3,
            color=BREACH,
            fontweight="bold",
        )
    ax_t.set_yticks(y)
    ax_t.set_yticklabels(
        [
            f"{lt}\n(n={int(cnt):,})"
            for lt, cnt in zip(lanes, lane_df["order_count"], strict=True)
        ],
        fontsize=7.6,
        color=INK,
    )
    ax_t.set_ylim(len(lanes) - 0.35, -0.58)
    ax_t.set_xlabel("Carrier Transit Duration (days)")
    ax_t.set_title("Carrier Transit Time by Lane Type", loc="left", pad=10)
    ax_t.legend(loc="lower right", frameon=True, facecolor="white", edgecolor=GRID, fontsize=7.1)

    # Right panel: Dual SLA Breach Rate (%) comparison
    _style_axis(ax_b, grid_axis="y")
    x = np.arange(len(lanes))
    width = 0.34
    b_cal = lane_df["breach_calendar_pct"].astype(float).to_numpy()
    b_ts = lane_df["breach_timestamp_pct"].astype(float).to_numpy()

    bars1 = ax_b.bar(
        x - width / 2,
        b_cal,
        width=width,
        color=BREACH,
        edgecolor=BREACH,
        label="Calendar-Day Breach",
        zorder=3,
    )
    bars2 = ax_b.bar(
        x + width / 2,
        b_ts,
        width=width,
        color=FILL_LIGHT,
        edgecolor=CHARCOAL,
        linewidth=0.8,
        label="Midnight-TS Breach",
        zorder=3,
    )
    max_pct = max(float(np.max(b_ts)) if len(b_ts) else 10.0, 5.0)
    ax_b.set_ylim(0, max_pct * 1.28)
    for bar, val in zip(bars1, b_cal, strict=True):
        ax_b.text(
            bar.get_x() + bar.get_width() / 2,
            val + max_pct * 0.03,
            f"{val:.1f}%",
            ha="center",
            va="bottom",
            fontsize=7.3,
            color=BREACH,
            fontweight="bold",
        )
    for bar, val in zip(bars2, b_ts, strict=True):
        ax_b.text(
            bar.get_x() + bar.get_width() / 2,
            val + max_pct * 0.03,
            f"{val:.1f}%",
            ha="center",
            va="bottom",
            fontsize=7.3,
            color=CHARCOAL,
        )
    ax_b.set_xticks(x)
    ax_b.set_xticklabels(lanes, fontsize=7.8, color=INK)
    ax_b.set_ylabel("SLA Breach Rate (%)")
    ax_b.set_title("SLA Breach Rate: Calendar-Day vs. Midnight-TS", loc="left", pad=6)
    ax_b.legend(loc="upper left", frameon=True, facecolor="white", edgecolor=GRID, fontsize=7.1)

    return _fig_to_inline_svg(fig)


def render_all_charts(bundle: Stage1EdaBundle) -> Stage1EdaCharts:
    """Build all 5 inline SVG charts from a loaded `Stage1EdaBundle`."""
    return Stage1EdaCharts(
        theme_a_histograms_svg=render_theme_a_histograms_svg(
            bundle.raw_timings,
            bundle.theme_a_stats,
        ),
        theme_a_boxplots_svg=render_theme_a_boxplots_svg(
            bundle.raw_timings,
            bundle.theme_a_stats,
        ),
        sla_vs_reviews_svg=render_sla_vs_reviews_svg(bundle.sla_vs_reviews),
        weight_vs_freight_svg=render_weight_vs_freight_svg(
            bundle.raw_weight_freight,
            bundle.weight_vs_freight_bins,
            bundle.weight_freight_corr.pearson_r,
            bundle.weight_freight_corr.spearman_rho,
            bundle.weight_freight_corr.log10_weight_pearson_r,
            bundle.weight_freight_corr.n_pairs,
        ),
        lane_comparison_svg=render_lane_comparison_svg(bundle.lane_transit_sla),
    )
