"""Build the asset study page with compact label tiles, charts, and a filtered table."""

from __future__ import annotations

import html
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import dashboard_shell  # noqa: E402

LABELS = ROOT / "config" / "labels.json"
OUTPUT = ROOT / "dashboard" / "sections" / "asset_study.html"

TILES = [
    ("keeps_going", "Keeps going", "Up moves tend to follow breakouts.", "momentum"),
    ("snaps_back", "Snaps back", "Dips tend to recover.", "dip"),
    ("holds_up", "Holds up", "The asset earns money in weak markets.", "regime"),
    ("trend_gap", "Trend gap", "Strong and weak markets pay differently.", "momentum"),
    ("calm_vs_volatile", "Calm versus volatile", "Quiet days move less than busy days.", "regime"),
    ("dip_above_vs_below", "Dip location", "A dip behaves differently in each regime.", "dip"),
    ("correlation", "Correlation", "The assets move together to different degrees.", "regime"),
]


def esc(value) -> str:
    return html.escape(str(value))


def pct(value, digits: int = 2) -> str:
    return "n/a" if value is None else f"{float(value) * 100:.{digits}f}%"


def tile_markup(definitions: dict) -> str:
    tiles = []
    for key, name, meaning, group in TILES:
        tiles.append(
            f'<article class="tile" data-tile-category="{group}">'
            f'<h3>{esc(name)}</h3><p>{esc(meaning)}</p>'
            f'<details><summary>Exact rule</summary><div class="disclosure-body"><p>{esc(definitions.get(key, ""))}</p></div></details>'
            "</article>"
        )
    return "".join(tiles)


def build_table(tickers: dict) -> str:
    rows = []
    for ticker, item in tickers.items():
        roles = item.get("roles", [])
        rows.append(
            "<tr>"
            f'<td class="ticker">{esc(ticker)}</td><td>{esc(", ".join(roles))}</td>'
            f'<td class="num">{pct(item["trend_gap"])}</td>'
            f'<td class="num">{pct(item["calm_abs_move"])}</td>'
            f'<td class="num">{pct(item["volatile_abs_move"])}</td></tr>'
        )
    return (
        '<div class="filters" data-filter-table="asset-table">'
        '<label>Role <select data-filter-column="1">'
        '<option value="all">All roles</option><option value="engine">Engine candidate</option>'
        '<option value="sleeve">Sleeve</option><option value="safe">Safe asset</option>'
        '<option value="cash">Cash</option><option value="never">Studied only</option>'
        '</select></label><span data-filter-count></span></div>'
        '<div class="table-wrap"><table id="asset-table" class="sortable" data-table-label="Study table">'
        '<thead><tr><th>Ticker</th><th>Role</th><th class="num">Trend gap</th>'
        '<th class="num">Calm move</th><th class="num">Volatile move</th></tr></thead>'
        '<tbody>' + "".join(rows) + "</tbody></table></div>"
    )


def build_heatmap(correlation: dict, order: list[str]) -> str:
    # Wider label margins stop long tickers clipping; taller rows and larger
    # gaps let the map fill the same height as the move comparison panel.
    cell_w, pitch_x, cell_h, pitch_y, left, top = 21, 24, 24, 29, 104, 104
    width = left + len(order) * pitch_x + 12
    height = top + len(order) * pitch_y + 6
    parts = [f'<svg viewBox="0 0 {width} {height}" class="chart heatmap" role="img" aria-label="Correlation map">']
    for j, ticker in enumerate(order):
        x = left + j * pitch_x + cell_w / 2
        parts.append(f'<text x="{x:.1f}" y="{top-10}" transform="rotate(-90 {x:.1f} {top-10})" text-anchor="start" class="axis heat-label" data-heat-col="{j}">{esc(ticker)}</text>')
    for i, ticker in enumerate(order):
        y = top + i * pitch_y + cell_h / 2 + 3
        parts.append(f'<text x="{left-7}" y="{y:.1f}" text-anchor="end" class="axis heat-label" data-heat-row="{i}">{esc(ticker)}</text>')
    for i, row in enumerate(order):
        for j, col in enumerate(order):
            value = float(correlation[row][col])
            strength = min(abs(value), 1.0)
            target = (62,104,73) if value >= 0 else (156,59,49)
            base = (234,223,208)
            rgb = tuple(int(base[k] + (target[k]-base[k])*strength) for k in range(3))
            label = "moves together" if value > 0 else "moves apart" if value < 0 else "no link"
            parts.append(
                f'<rect x="{left+j*pitch_x}" y="{top+i*pitch_y}" width="{cell_w}" height="{cell_h}" rx="2" '
                f'fill="rgb({rgb[0]},{rgb[1]},{rgb[2]})" class="heat-cell" data-heat-row="{i}" '
                f'data-heat-col="{j}" data-tip="{esc(row)} with {esc(col)}: {value:.3f}, {label}"/>'
            )
    parts.append("</svg>")
    return "".join(parts)


def build_compare(tickers: dict) -> str:
    items = sorted(tickers.items(), key=lambda pair: pair[1]["trend_gap"])
    width, row_h, left, top = 680, 32, 92, 22
    height = top + len(items) * row_h + 34
    plot_w = width - left - 120
    maximum = max(max(abs(v["trend_gap"]), abs(v["calm_abs_move"])) for _, v in items) * 1.1
    zero = left + plot_w / 2
    scale = plot_w / 2 / maximum
    parts = [f'<svg viewBox="0 0 {width} {height}" class="chart compare-chart" role="img" aria-label="Move comparison">',
             f'<line x1="{zero}" y1="{top-8}" x2="{zero}" y2="{height-26}" class="baseline"/>']
    for i, (ticker, item) in enumerate(items):
        y = top + i * row_h
        parts.append(f'<text x="{left-8}" y="{y+10}" text-anchor="end" class="axis">{esc(ticker)}</text>')
        trend = item["trend_gap"] * scale
        calm = item["calm_abs_move"] * scale
        parts.append(f'<rect x="{zero}" y="{y}" width="{abs(trend):.1f}" height="7" class="bar {"green" if item["trend_gap"] >= 0 else "amber"}" data-tip="{esc(ticker)} trend gap {pct(item["trend_gap"])}"/>')
        parts.append(f'<rect x="{zero}" y="{y+10}" width="{calm:.1f}" height="6" class="bar green" data-tip="{esc(ticker)} calm move {pct(item["calm_abs_move"])}"/>')
    parts.append("</svg>")
    return "".join(parts)


def main() -> None:
    payload = json.loads(LABELS.read_text(encoding="utf-8"))
    tickers = payload["tickers"]
    document = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Asset Study</title>
</head>
<body>
<div class="page-head"><div><h1>Asset study</h1>
  <p>Training labels and correlations from 2022 to 2024. The locked window stayed unused.</p></div></div>

<section class="section reveal" id="labels">
  <div class="section-title"><h2>What the labels test</h2></div>
  <div class="filter-chips" data-filter-chips="labels">
    <button type="button" class="active" data-filter="all">All</button>
    <button type="button" data-filter="momentum">Momentum</button>
    <button type="button" data-filter="dip">Dip</button>
    <button type="button" data-filter="regime">Regime</button>
  </div>
  <div class="tile-grid">{tile_markup(payload['definitions'])}</div>
</section>

<div class="panel-grid two">
<section class="section reveal" id="comparison">
  <div class="section-title"><h2>Move comparison</h2></div>
  <div class="panel">{build_compare(tickers)}</div>
</section>

<section class="section reveal" id="correlation">
  <div class="section-title"><h2>Correlation</h2></div>
  <div class="panel">{build_heatmap(payload['correlation'], list(tickers))}</div>
</section>
</div>

<section class="section reveal" id="study-table">
  <div class="section-title"><h2>Study table</h2></div>
  <div class="panel">{build_table(tickers)}</div>
</section>
</body>
</html>
"""
    document = dashboard_shell.apply(document, "asset_study")
    OUTPUT.write_text(document, encoding="utf-8")
    print(f"asset study: {OUTPUT}; tiles {len(TILES)}; tickers {len(tickers)}")


if __name__ == "__main__":
    main()
