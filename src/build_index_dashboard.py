"""Build the overview broker summary from saved account data and live cache."""

from __future__ import annotations

import html
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import dashboard_shell  # noqa: E402
import live_bot as lb  # noqa: E402

OUTPUT = ROOT / "dashboard" / "index.html"
SNAPSHOT = ROOT / "results" / "live_snapshot.json"
STARTING_CASH = 100_000.0


def esc(value) -> str:
    return html.escape(str(value))


def portfolio_chart(history: list[dict]) -> str:
    width, height = 900, 300
    left, right, top, bottom = 72, 18, 18, 56
    plot_w, plot_h = width - left - right, height - top - bottom
    values = [float(item["value"]) for item in history]
    if not values:
        values = [STARTING_CASH]
    lo = min(values + [STARTING_CASH]) * 0.97
    hi = max(values + [STARTING_CASH]) * 1.03
    count = max(len(values) - 1, 1)

    def x(index: int) -> float:
        return left + index / count * plot_w

    def y(value: float) -> float:
        return top + (hi - value) / max(hi - lo, 1e-12) * plot_h

    parts = [
        f'<svg id="portfolio-chart" class="chart" data-time-series data-width="{width}" '
        f'data-height="{height}" data-left="{left}" data-right="{right}" data-top="{top}" '
        f'data-bottom="{bottom}" data-lo="{lo}" data-hi="{hi}" data-value-format="balance" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label="Portfolio value from inception to today">',
        '<g class="portfolio-static">',
    ]
    for fraction in range(5):
        value = lo + (hi - lo) * fraction / 4
        parts.append(
            f'<line class="grid" x1="{left}" y1="{y(value):.1f}" '
            f'x2="{width - right}" y2="{y(value):.1f}"/>'
        )
        parts.append(
            f'<text class="axis" x="{left - 8}" y="{y(value) + 3:.1f}" '
            f'text-anchor="end">${value / 1000:,.0f}k</text>'
        )
    parts.append(
        f'<line class="baseline" x1="{left}" y1="{y(STARTING_CASH):.1f}" '
        f'x2="{width - right}" y2="{y(STARTING_CASH):.1f}"/>'
    )
    coords = [f"{x(index):.1f},{y(value):.1f}" for index, value in enumerate(values)]
    parts.append(
        f'<polygon class="area" points="{left},{height - bottom} '
        + " ".join(coords)
        + f' {x(len(values) - 1):.1f},{height - bottom}"/>'
    )
    parts.append(
        f'<polyline class="line draw" data-series-line="account" data-window="all" '
        f'points="{" ".join(coords)}"/>'
    )
    label_count = min(6, len(history))
    label_indices = sorted(
        {
            round(index * max(len(history) - 1, 0) / max(label_count - 1, 1))
            for index in range(label_count)
        }
    )
    for index in label_indices:
        anchor = "start" if index == 0 else "end" if index == len(history) - 1 else "middle"
        parts.append(
            f'<text class="axis" x="{x(index):.1f}" y="{height - 16}" '
            f'text-anchor="{anchor}">{esc(history[index]["date"])}</text>'
        )
    for index in ({0, len(history) - 1} if history else set()):
        item = history[index]
        parts.append(
            f'<circle class="point" cx="{x(index):.1f}" cy="{y(float(item["value"])):.1f}" '
            f'r="4" data-tip="{esc(item["date"])}: ${float(item["value"]):,.2f}"/>'
        )
    parts.append("</g></svg>")
    payload = {
        "labels": [item["date"] for item in history],
        "series": [{"name": "account", "window": "all", "values": values}],
    }
    data = json.dumps(payload, separators=(",", ":")).replace("</", "<\\/")
    return "".join(parts) + f'<script type="application/json" data-chart-data="portfolio-chart">{data}</script>'


def main() -> None:
    live_payload = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    account = live_payload.get("account", {})
    summary = live_payload.get("summary", {})
    equity = float(account.get("equity", STARTING_CASH))
    pnl = float(summary.get("pnl_vs_start", equity - STARTING_CASH))
    pnl_class = "positive" if pnl > 0 else "negative" if pnl < 0 else "neutral"
    state = lb.load_json(ROOT / lb.load_json(lb.CONFIG)["state"])
    live = lb.load_json(ROOT / "results" / "live_next_orders.json")
    history = json.loads((ROOT / "results" / "portfolio_history.json").read_text(encoding="utf-8")) if (ROOT / "results" / "portfolio_history.json").exists() else []
    if isinstance(history, dict):
        history = history.get("series", [])

    regime = str(live.get("targets", {}).get("regime", "defensive")).lower()
    regime_label = "Healthy Regime" if regime in {"risk_on", "healthy"} else "Defensive Regime"
    positions = live_payload.get("positions", [])
    position_count = len(positions)
    exposure_value = sum(
        float(item.get("qty", 0)) * float(item.get("price", 0))
        for item in positions
    )
    exposure_pct = min(exposure_value / max(equity, 1), 1.0)
    last_run = str(state.get("last_evening_run_date", ""))
    if last_run:
        parsed = datetime.strptime(last_run, "%Y-%m-%d")
        last_run_label = f"{parsed.day} {parsed.strftime('%B')}"
    else:
        last_run_label = "none"
    position_text = "one position" if position_count == 1 else f"{position_count} positions"

    document = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Overview</title>
</head>
<body>
<div class="hero">
  <div class="hero-texture"></div>
  <h1>Overview</h1>
  <p class="lead">A paper account testing a rules-based exchange-traded fund strategy.</p>
  <div class="kpi-grid">
    <div class="glass kpi"><div class="label">Starting balance</div>
      <div class="figure">${STARTING_CASH:,.2f}</div></div>
    <div class="glass kpi"><div class="label">Current account balance</div>
      <div class="figure" data-live="equity">${equity:,.2f}</div></div>
    <div class="glass kpi"><div class="label">Profit or loss</div>
      <div class="figure {pnl_class}" data-live="pnl">{'+' if pnl > 0 else ''}${pnl:,.2f}</div></div>
  </div>
</div>

<section class="section reveal" id="portfolio">
  <div class="section-title">
    <h2>Portfolio</h2>
    <div class="range-buttons" data-portfolio-range-buttons="portfolio-chart">
      <button type="button" class="range-button" data-portfolio-range="1d">1D</button>
      <button type="button" class="range-button" data-portfolio-range="1m">1M</button>
      <button type="button" class="range-button" data-portfolio-range="1y">1Y</button>
      <button type="button" class="range-button active" data-portfolio-range="all">All</button>
    </div>
  </div>
  <div class="glass portfolio-panel">{portfolio_chart(history)}</div>
  <div class="status-strip">
    <span class="status-label">{esc(regime_label)}</span>
    <span class="status-label">{exposure_pct:.0%} exposure</span>
    <span class="status-label">{esc(position_text)}</span>
    <span class="status-label">Last trading run {esc(last_run_label)}</span>
  </div>
</section>
</body>
</html>
"""
    document = dashboard_shell.apply(document, "index")
    OUTPUT.write_text(document, encoding="utf-8")
    print(f"index: {OUTPUT}; equity ${equity:,.2f}; history {len(history)}; run {last_run_label}")


if __name__ == "__main__":
    main()
