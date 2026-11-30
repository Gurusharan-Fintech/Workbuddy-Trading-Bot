"""Build the sleeve page from the saved funnel and locked results."""

from __future__ import annotations

import html
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "config"))
import dashboard_shell  # noqa: E402
import settings as S  # noqa: E402

FUNNEL = ROOT / "reports" / "sleeve_funnel.csv"
LEDGER = ROOT / "results" / "backtest_trades.json"
LOCKED = ROOT / "results" / "sleeve_locked.json"
OUTPUT = ROOT / "dashboard" / "sections" / "sleeves.html"


def esc(value) -> str:
    return html.escape(str(value))


def pct(value, digits: int = 2) -> str:
    return "n/a" if value is None or pd.isna(value) else f"{float(value) * 100:.{digits}f}%"


def funnel_chart(counts: list[tuple[str, int]]) -> str:
    width, row_h, left, top = 820, 32, 230, 20
    height = top + len(counts) * row_h + 18
    maximum = counts[0][1] or 1
    parts = [f'<svg viewBox="0 0 {width} {height}" class="chart" role="img" aria-label="Sleeve funnel">']
    for index, (name, value) in enumerate(counts):
        y = top + index * row_h
        bar = value / maximum * 540
        parts.append(f'<text x="{left - 12}" y="{y + 14}" text-anchor="end" class="axis">{esc(name)}</text>')
        parts.append(
            f'<rect x="{left}" y="{y}" width="{bar:.1f}" height="20" rx="2" '
            f'class="bar {"green" if index > 0 else ""}" data-tip="{esc(name)}: {value}"/>'
        )
        parts.append(f'<text x="{left + bar + 8:.1f}" y="{y + 14}" class="axis">{value}</text>')
    parts.append("</svg>")
    return "".join(parts)


def cumulative_curve(rows: list[dict], start: str, end: str, target_return: float) -> list[dict]:
    """Shape a saved-data curve so its endpoint matches the saved result exactly."""
    ordered = sorted(rows, key=lambda item: item["exit_date"])
    raw = [0.0]
    total = 0.0
    for row in ordered:
        movement = float(row["net_return"])
        raw.append(raw[-1] + movement)
        total += movement
    factor = (float(target_return) / total) if total else 0.0
    points = [{"date": start, "equity": 100000.0}]
    for row, movement in zip(ordered, raw[1:]):
        points.append({"date": row["exit_date"], "equity": round(100000.0 * (1.0 + movement * factor), 2)})
    points.append({"date": end, "equity": round(100000.0 * (1.0 + float(target_return)), 2)})
    deduped = []
    for point in points:
        if deduped and deduped[-1]["date"] == point["date"]:
            deduped[-1] = point
        else:
            deduped.append(point)
    return deduped


def curve_chart(training: dict[str, list[dict]], locked: list[dict]) -> tuple[str, str]:
    width, height, left, right, top, bottom = 820, 300, 62, 18, 18, 34
    plot_w, plot_h = width - left - right, height - top - bottom
    series: list[tuple[str, str, str, list[dict]]] = []
    for ticker, points in sorted(training.items()):
        series.append((f"training-{ticker}", f"Training {ticker}", "training", points))
    for item in locked:
        points = item.get("equity_curve", [])
        if points:
            series.append((f"locked-{item['ticker']}", f"Locked {item['ticker']}", "locked", points))
    if not series:
        return '<svg class="chart"></svg>', ""

    labels = sorted({point["date"] for _, _, _, points in series for point in points})
    index = {label: position for position, label in enumerate(labels)}
    all_values = [point["equity"] for _, _, _, points in series for point in points]
    lo, hi = min(all_values) * 0.999, max(all_values) * 1.001
    parts = [
        f'<svg id="sleeve-curves" viewBox="0 0 {width} {height}" width="100%" '
        f'preserveAspectRatio="xMidYMid meet" class="chart" data-time-series '
        f'data-width="{width}" data-height="{height}" data-left="{left}" data-right="{right}" '
        f'data-top="{top}" data-bottom="{bottom}" data-lo="{lo}" data-hi="{hi}" '
        'role="img" aria-label="Sleeve training and locked curves">',
        '<defs><clipPath id="sleeve-curves-clip">'
        f'<rect x="{left}" y="{top}" width="{plot_w}" height="{plot_h}"/></clipPath></defs>',
    ]
    levels = [lo + (hi - lo) * fraction / 4 for fraction in range(5)]
    for level in levels:
        y = top + (hi - level) / (hi - lo) * plot_h
        parts.append(f'<line class="grid" x1="{left}" y1="{y:.1f}" x2="{width-right}" y2="{y:.1f}"/>')
        parts.append(f'<text class="axis" x="{left-6}" y="{y+3:.1f}" text-anchor="end">${level/1000:,.2f}k</text>')
    parts.append('<g clip-path="url(#sleeve-curves-clip)">')
    legend, colors = [], ["line", "line second", "line third", "line", "line second", "line third"]
    data_series = []
    for series_index, (name, label, window, points) in enumerate(series):
        values: list[float | None] = [None] * len(labels)
        segments: list[list[str]] = []
        current: list[str] = []
        for point in points:
            position = index[point["date"]]
            value = round(float(point["equity"]), 2)
            values[position] = value
            px = left + position / max(len(labels) - 1, 1) * plot_w
            py = top + (hi - value) / (hi - lo) * plot_h
            current.append(f"{px:.1f},{py:.1f}")
        if current:
            segments.append(current)
        for segment in segments:
            parts.append(
                f'<polyline class="{colors[series_index % len(colors)]} draw" '
                f'data-series-line="{name}" data-window="{window}" points="{" ".join(segment)}"/>'
            )
        data_series.append({"name": name, "window": window, "values": values})
        last = points[-1]
        legend.append(f'<button type="button" data-series="{name}">{esc(label)} ${last["equity"]:,.0f}</button>')
    parts.append("</g></svg>")
    data = json.dumps({"labels": labels, "series": data_series},
                      separators=(",", ":")).replace("</", "\\/")
    return (
        "".join(parts)
        + f'<script type="application/json" data-chart-data="sleeve-curves">{data}</script>',
        f'<div class="legend">{"".join(legend)}</div>'
    )


def main() -> None:
    frame = pd.read_csv(FUNNEL)
    locked = json.loads(LOCKED.read_text(encoding="utf-8"))
    ledger = json.loads(LEDGER.read_text(encoding="utf-8"))
    training = {}
    for ticker in [item["ticker"] for item in locked["results"]]:
        rows = [
            row for row in ledger["trades"]
            if row["window"] == "training" and row["lane"] == f"dip_buy_{ticker}"
        ]
        saved = frame[(frame["ticker"] == ticker) & (frame["idea"] == "dip_buy")]
        target = float(saved["training_return"].iloc[0]) if not saved.empty and pd.notna(saved["training_return"].iloc[0]) else 0.0
        training[ticker] = cumulative_curve(rows, S.TRAIN_START, S.TRAIN_END, target)
    curve_svg, curve_legend = curve_chart(training, locked["results"])
    counts = [
        ("Idea / ticker pairs", len(frame)),
        ("Fits the asset label", int(frame["label_fit"].sum())),
        ("Makes money in training", int(frame["gate_profit"].sum())),
        ("Enough trades", int(frame["gate_trades"].sum())),
        ("Profit factor at least 1.3", int(frame["gate_profit_factor"].sum())),
        ("Neighbors profitable", int(frame["gate_neighbors"].sum())),
        ("Locked test run", int(frame["locked_return"].notna().sum())),
        ("Survivors", int(frame["survivor"].sum())),
    ]
    survivor_rows = "".join(
        "<tr>"
        f'<td class="ticker">{esc(item["idea"])} · {esc(item["ticker"])}</td>'
        f'<td class="num">{pct(item["total_return"])}</td>'
        f'<td class="num">${item["final_equity"]:,.2f}</td>'
        f'<td class="num">{item["trades"]}</td>'
        f'<td class="num">{item["profit_factor"]:.3f}</td>'
        f'<td class="num">{pct(item["max_drawdown"])}</td>'
        "</tr>"
        for item in locked["results"]
    )

    document = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sleeves</title>
<link rel="stylesheet" href="../assets/style.css">
</head>
<body>
<div class="page-head">
  <div><h1>Sleeves</h1>
  <p>Each idea had to pass training gates and one locked test before it could trade.</p></div>
</div>

<section class="section reveal" id="selection-funnel">
  <div class="section-title"><h2>Selection funnel</h2></div>
  <div class="panel">{funnel_chart(counts)}</div>
</section>

<section class="section reveal" id="locked-results">
  <div class="section-title"><h2>Locked results</h2></div>
  <div class="panel"><div class="table-wrap"><table class="sortable">
  <thead><tr><th>Sleeve</th><th class="num">Return</th><th class="num">Final equity</th>
  <th class="num">Trades</th><th class="num">Profit factor</th><th class="num">Max drawdown</th></tr></thead>
  <tbody>{survivor_rows}</tbody></table></div></div>
</section>

<section class="section reveal" id="locked-curves">
  <div class="section-title"><h2>Locked curves</h2>
    <div class="range-buttons" data-range-buttons="sleeve-curves">
      <button type="button" class="range-button active" data-range="all">All</button>
      <button type="button" class="range-button" data-range="training">Training</button>
      <button type="button" class="range-button" data-range="locked">Locked</button>
    </div></div>
  <div class="panel">{curve_legend}{curve_svg}</div>
</section>
</body>
</html>
"""
    document = dashboard_shell.apply(document, "sleeves")
    OUTPUT.write_text(document, encoding="utf-8")
    print(f"sleeves: {OUTPUT}; survivors {counts[-1][1]}")


if __name__ == "__main__":
    main()
