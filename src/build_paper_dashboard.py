"""Build the paper-versus-backtest review page from the saved replay result.

Implementation only. This script reads saved results and writes one dashboard
page. It never touches broker orders, config files, or trading rules.
"""

from __future__ import annotations

import html
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "results" / "paper_replay.json"
OUTPUT = ROOT / "dashboard" / "sections" / "paper_vs_backtest.html"


def esc(value) -> str:
    return html.escape(str(value))


def money(value: float) -> str:
    return f"${float(value):,.2f}"


def load() -> dict:
    return json.loads(SOURCE.read_text(encoding="utf-8"))


def equity_chart(paper: list[dict], backtest: list[dict]) -> str:
    if not paper and not backtest:
        return '<p class="note">No saved equity points were available for this window.</p>'
    paper_map = {row["date"]: float(row["equity"]) for row in paper}
    backtest_map = {row["date"]: float(row["equity"]) for row in backtest}
    dates = sorted(set(paper_map) | set(backtest_map))
    values = [value for row in dates for value in (paper_map.get(row), backtest_map.get(row)) if value is not None]
    low, high = min(values), max(values)
    pad = max((high - low) * 0.05, 1.0)
    low, high = low - pad, high + pad

    width, height, left, right, top, bottom = 900, 300, 78, 18, 18, 42
    plot_w, plot_h = width - left - right, height - top - bottom
    count = max(len(dates) - 1, 1)

    def x(index: int) -> float:
        return left + index / count * plot_w

    def y(value: float) -> float:
        return top + (high - value) / (high - low) * plot_h

    parts = [
        '<svg class="chart" viewBox="0 0 900 300" role="img" aria-label="Paper versus backtest equity">'
    ]
    for tick in range(5):
        value = low + (high - low) * tick / 4
        parts.append(
            f'<line class="grid" x1="{left}" y1="{y(value):.1f}" x2="{width-right}" y2="{y(value):.1f}"/>'
        )
        parts.append(
            f'<text class="axis" x="{left-8}" y="{y(value)+4:.1f}" text-anchor="end">{value:,.0f}</text>'
        )
    for index in range(0, len(dates), max(len(dates) // 6, 1)):
        parts.append(
            f'<text class="axis" x="{x(index):.1f}" y="{height-8}" text-anchor="middle">{esc(dates[index])}</text>'
        )
    for name, klass, series in (
        ("Paper account", "line", paper_map),
        ("Backtest replay", "line second", backtest_map),
    ):
        segment = []
        segments = []
        for index, date in enumerate(dates):
            value = series.get(date)
            if value is None:
                if len(segment) > 1:
                    segments.append(segment)
                segment = []
            else:
                segment.append(f"{x(index):.1f},{y(value):.1f}")
        if len(segment) > 1:
            segments.append(segment)
        for points in segments:
            parts.append(
                f'<polyline class="{klass}" data-series="{esc(name)}" points="{" ".join(points)}"/>'
            )
    parts.append("</svg>")
    parts.append(
        '<p class="note"><span class="positive">Backtest replay</span> and '
        '<span class="negative">paper account</span> use the same date axis.</p>'
    )
    return "".join(parts)


def table(headers: list[str], rows: list[list[str]]) -> str:
    head = "".join(f"<th>{esc(name)}</th>" for name in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{esc(cell)}</td>" for cell in row) + "</tr>" for row in rows
    )
    return (
        '<table><thead><tr>' + head + "</tr></thead><tbody>" + body + "</tbody></table>"
    )


def build() -> None:
    payload = load()
    method = payload["method"]
    window = method.get("window", [])
    paper = payload.get("paper_equity", [])
    backtest = payload.get("backtest_equity", [])
    metrics = payload.get("replay_metrics", {})
    paper_last = paper[-1]["equity"] if paper else method.get("starting_capital", 0)
    backtest_last = backtest[-1]["equity"] if backtest else method.get("starting_capital", 0)
    gap_rows = [
        [row["gap_group"], str(row["count"]), row["explanation"]]
        for row in payload.get("gap_groups", [])
    ]
    metric_rows = [[str(key), str(value)] for key, value in metrics.items()]
    document = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Paper versus backtest</title>
<link rel="stylesheet" href="../assets/style.css">
</head>
<body>
<div class="page-head"><div><h1>Paper versus backtest</h1>
<p>Saved comparison from {esc(window[0] if window else 'n/a')} to {esc(window[1] if len(window) > 1 else 'n/a')}.
This page is rebuilt by the weekly system review. No rule is applied or changed here.</p></div></div>

<section class="section reveal" id="headline">
  <div class="kpi-grid">
    <div class="glass kpi"><div class="label">Bot strategy fills</div><div class="figure">{esc(payload.get('bot_strategy_fills', 0))}</div></div>
    <div class="glass kpi"><div class="label">Broker fills</div><div class="figure">{esc(payload.get('paper_fill_count', 0))}</div></div>
    <div class="glass kpi"><div class="label">Paper ending equity</div><div class="figure">{money(paper_last)}</div></div>
    <div class="glass kpi"><div class="label">Replay ending equity</div><div class="figure">{money(backtest_last)}</div></div>
  </div>
</section>

<section class="section reveal" id="equity">
  <div class="section-title"><h2>Equity</h2></div>
  <div class="panel">{equity_chart(paper, backtest)}</div>
</section>

<section class="section reveal" id="gaps">
  <div class="section-title"><h2>Gaps by group</h2></div>
  <div class="panel">{table(['Group', 'Rows', 'Explanation'], gap_rows)}</div>
</section>

<section class="section reveal" id="replay">
  <div class="section-title"><h2>Replay metrics</h2></div>
  <div class="panel">{table(['Metric', 'Value'], metric_rows)}</div>
</section>
<script src="../assets/dashboard.js" defer></script>
</body>
</html>
"""
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(document, encoding="utf-8")
    print(f"dashboard: {OUTPUT} bytes={len(document.encode('utf-8'))}")


if __name__ == "__main__":
    build()
