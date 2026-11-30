"""Build the frozen Backtest report and the full trade workbook.

Read-only with respect to broker, config, and write-once result files.
All headline numbers come from saved frozen result files.
"""

from __future__ import annotations

import html
import json
import statistics
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "config"))
import dashboard_shell  # noqa: E402
import settings as S  # noqa: E402
from account_engine import run_account, volatile_days  # noqa: E402
from account_select import sleeve_signal_fn  # noqa: E402
from signals import trend_switch_signals  # noqa: E402

ACCOUNT = ROOT / "config" / "account.json"
PRICES = ROOT / "data" / "study_prices.csv"
SELECTION = ROOT / "results" / "account_selection.json"
ACCOUNT_LOCKED = ROOT / "results" / "account_locked.json"
CORE_LOCKED = ROOT / "results" / "locked_test.json"
SLEEVE_LOCKED = ROOT / "results" / "sleeve_locked.json"
LEDGER_JSON = ROOT / "results" / "backtest_trades.json"
LEDGER_CSV = ROOT / "reports" / "backtest_trades.csv"
WORKBOOK = ROOT / "reports" / "backtest_trades.xlsx"
OUTPUT = ROOT / "dashboard" / "sections" / "backtest.html"

COLUMNS = [
    ("window", "Window"), ("lane", "Lane"), ("ticker", "Ticker"),
    ("entry_date", "Entry date"), ("exit_date", "Exit date"),
    ("entry_price", "Entry price"), ("exit_price", "Exit price"),
    ("shares", "Shares"), ("net_return", "Net return"),
    ("pnl_dollars", "Profit or loss"), ("exit_reason", "Exit reason"),
]


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def esc(value) -> str:
    return html.escape(str(value))


def money(value: float) -> str:
    sign = "+" if value > 0 else "-"
    return f"{sign}${abs(value):,.2f}"


def percent(value: float, digits: int = 4) -> str:
    sign = "+" if value > 0 else ""
    return f"{sign}{value * 100:.{digits}f}%"


def frames_from_csv() -> dict[str, pd.DataFrame]:
    study = pd.read_csv(PRICES, parse_dates=["date"])
    return {
        field: study.pivot(index="date", columns="ticker", values=field).sort_index()
        for field in ("open", "high", "low", "close")
    }


def build_lanes(frames: dict, account: dict, window):
    lanes = [{"name": "core", "kind": "core", "signals": trend_switch_signals(frames["close"]).loc[window]}]
    for sleeve in account["account"]["sleeves"]:
        if not sleeve.get("enabled", True):
            continue
        lanes.append({
            "name": f"{sleeve['idea']}_{sleeve['ticker']}",
            "kind": "sleeve", "ticker": sleeve["ticker"],
            "signals": sleeve_signal_fn(sleeve["idea"], sleeve["ticker"], frames)(frames["close"]).loc[window],
        })
    return lanes


def trade_pnl(trade, cost_rate: float) -> float:
    return trade.shares * (trade.exit_price * (1.0 - cost_rate) - trade.entry_price * (1.0 + cost_rate))


def ledger_rows(trades, window: str, cost_rate: float) -> list[dict]:
    return [{
        "window": window, "lane": trade.lane, "ticker": trade.ticker,
        "entry_date": str(trade.entry_date), "exit_date": str(trade.exit_date),
        "entry_price": round(float(trade.entry_price), 4),
        "exit_price": round(float(trade.exit_price), 4),
        "shares": round(float(trade.shares), 6),
        "net_return": round(float(trade.net_return), 6),
        "pnl_dollars": round(trade_pnl(trade, cost_rate), 2),
        "exit_reason": trade.exit_reason,
    } for trade in trades]


def drawdown_series(curve: list[dict]) -> list[dict]:
    peak = -float("inf")
    output = []
    for point in curve:
        value = float(point["value"])
        peak = max(peak, value)
        output.append({
            "date": point["date"],
            "drawdown": round(value / peak - 1.0, 6) if peak > 0 else 0.0,
        })
    return output


def write_workbook(rows: list[dict]) -> None:
    workbook = Workbook()
    all_sheet = workbook.active
    all_sheet.title = "All trades"
    headers = [label for _, label in COLUMNS]
    all_sheet.append(headers)
    for cell in all_sheet[1]:
        cell.font = Font(bold=True, color="FAF7EF")
        cell.fill = PatternFill("solid", fgColor="B65320")
    for row in rows:
        all_sheet.append([row[key] for key, _ in COLUMNS])
    losing = sorted([row for row in rows if row["pnl_dollars"] < 0], key=lambda row: row["pnl_dollars"])
    loss_sheet = workbook.create_sheet("Losing trades")
    loss_sheet.append(headers)
    for cell in loss_sheet[1]:
        cell.font = Font(bold=True, color="FAF7EF")
        cell.fill = PatternFill("solid", fgColor="9C3B31")
    for row in losing:
        loss_sheet.append([row[key] for key, _ in COLUMNS])
    for sheet in (all_sheet, loss_sheet):
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for index, (_, label) in enumerate(COLUMNS, start=1):
            width = max(len(label) + 3, 14)
            sheet.column_dimensions[get_column_letter(index)].width = width
    workbook.save(WORKBOOK)


def chart_payload(chart_id: str, labels: list[str], series: list[dict], lo: float, hi: float) -> str:
    payload = {"labels": labels, "series": series}
    text = json.dumps(payload, separators=(",", ":")).replace("</", "<\\/")
    return (
        f'<script type="application/json" data-chart-data="{chart_id}">{text}</script>'
        f'<svg id="{chart_id}" viewBox="0 0 900 300" class="chart" data-time-series data-width="900" data-height="300" '
        f'data-left="72" data-right="18" data-top="18" data-bottom="42" data-lo="{lo}" data-hi="{hi}"></svg>'
    )


def time_chart(
    chart_id: str,
    labels: list[str],
    series: list[dict],
    lo: float,
    hi: float,
    markers: list[dict] | None = None,
) -> str:
    width, height, left, right, top, bottom = 900, 300, 72, 18, 18, 42
    plot_w, plot_h = width - left - right, height - top - bottom
    count = max(len(labels) - 1, 1)

    def x(index: int) -> float:
        return left + index / count * plot_w

    def y(value: float) -> float:
        return top + (hi - value) / max(hi - lo, 1e-12) * plot_h

    parts = [
        f'<svg id="{chart_id}" viewBox="0 0 {width} {height}" class="chart" data-time-series '
        f'data-width="{width}" data-height="{height}" '
        f'data-left="{left}" data-right="{right}" data-top="{top}" data-bottom="{bottom}" '
        f'data-lo="{lo}" data-hi="{hi}" role="img" aria-label="{esc(chart_id)} chart">'
    ]
    for fraction in range(5):
        value = lo + (hi - lo) * fraction / 4
        parts.append(f'<line class="grid" x1="{left}" y1="{y(value):.1f}" x2="{width-right}" y2="{y(value):.1f}"/>')
        parts.append(f'<text class="axis" x="{left-8}" y="{y(value)+3:.1f}" text-anchor="end">{value:,.0f}</text>')
    for index in range(0, len(labels), max(len(labels) // 6, 1)):
        parts.append(f'<text class="axis" x="{x(index):.1f}" y="{height-8}" text-anchor="middle">{esc(labels[index][:7])}</text>')
    for item in series:
        values = item["values"]
        segments, current = [], []
        for index, value in enumerate(values):
            if value is None:
                if len(current) > 1:
                    segments.append(current)
                current = []
            else:
                current.append(f"{x(index):.1f},{y(float(value)):.1f}")
        if len(current) > 1:
            segments.append(current)
        for segment_index, segment in enumerate(segments):
            klass = item.get("klass", "line")
            parts.append(
                f'<polyline class="{klass} draw" data-series-line="{esc(item["name"])}" '
                f'data-window="{esc(item.get("window", "all"))}" points="{" ".join(segment)}"/>'
            )
    for marker in markers or []:
        index = marker["index"]
        value = marker["value"]
        parts.append(
            f'<circle class="point" cx="{x(index):.1f}" cy="{y(value):.1f}" r="3.5" '
            f'data-tip="{esc(marker["tip"])}"/>'
        )
    parts.append("</svg>")
    legend = "".join(
        f'<button type="button" data-series="{esc(item["name"])}">{esc(item["label"])}</button>'
        for item in series
    )
    data = json.dumps({"labels": labels, "series": [
        {"name": item["name"], "window": item.get("window", "all"), "values": item["values"]}
        for item in series
    ]}, separators=(",", ":")).replace("</", "<\\/")
    return "".join(parts) + f'<script type="application/json" data-chart-data="{chart_id}">{data}</script>' + f'<div class="legend">{legend}</div>'


def bar_chart(items: list[tuple[str, float]], label: str, negative_color: bool = False) -> str:
    if not items:
        return f'<p class="note">No {esc(label)} recorded</p>'
    width, row_h, left, top = 820, 30, 190, 18
    height = top + len(items) * row_h + 20
    maximum = max(abs(value) for _, value in items) or 1
    parts = [f'<svg viewBox="0 0 {width} {height}" class="chart" role="img" aria-label="{esc(label)}">']
    for index, (name, value) in enumerate(items):
        y = top + index * row_h
        bar = abs(value) / maximum * 540
        klass = "bar green" if value >= 0 else "bar amber" if negative_color else "bar"
        text = f"{name}: {money(value)}" if negative_color else f"{name}: {value}"
        parts.append(f'<text x="{left-10}" y="{y+14}" text-anchor="end" class="axis">{esc(name)}</text>')
        parts.append(f'<rect x="{left}" y="{y}" width="{bar:.1f}" height="18" rx="2" class="{klass}" data-tip="{esc(text)}"/>')
        parts.append(f'<text x="{left+bar+8:.1f}" y="{y+14}" class="axis">{esc(text.split(": ")[-1])}</text>')
    parts.append("</svg>")
    return "".join(parts)


def calendar_chart(rows: list[dict], start: str, end: str) -> str:
    by_date: dict[str, float] = defaultdict(float)
    for row in rows:
        by_date[row["exit_date"]] += row["pnl_dollars"]
    months = sorted({row["exit_date"][:7] for row in rows})
    if not months:
        return '<p class="note">No trade exits recorded</p>'
    panels = []
    options = []
    for month in months:
        year, number = (int(part) for part in month.split("-"))
        first = date(year, number, 1)
        next_month = date(year + 1, 1, 1) if number == 12 else date(year, number + 1, 1)
        days = (next_month - first).days
        label = first.strftime("%B %Y")
        selected = month == months[-1]
        options.append(
            f'<option value="{month}"{" selected" if selected else ""}>{esc(label)}</option>'
        )
        cells = [
            f'<div class="calendar-head">{esc(day)}</div>'
            for day in ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
        ]
        cells.extend('<div class="calendar-day blank"></div>' for _ in range(first.weekday()))
        for day in range(1, days + 1):
            stamp = date(year, number, day).isoformat()
            value = round(by_date.get(stamp, 0.0), 2)
            klass = "positive" if value > 0 else "negative" if value < 0 else ""
            detail = f"{day} {label}: {money(value)}" if stamp in by_date else f"{day} {label}: no trade exit"
            cells.append(
                f'<div class="calendar-day {klass}" data-day-detail="{esc(detail)}" '
                f'data-tip="{esc(detail)}">{day}</div>'
            )
        panels.append(
            f'<div class="calendar-month" data-calendar-panel="{month}"'
            + ("" if selected else " hidden")
            + '><div class="calendar">'
            + "".join(cells)
            + "</div></div>"
        )
    return (
        '<div class="calendar-bar">'
        '<label>Month <select data-calendar-month="backtest">'
        + "".join(options)
        + "</select></label>"
        '<div class="calendar-legend">'
        '<span><i class="legend-swatch positive"></i>Profit day</span>'
        '<span><i class="legend-swatch neutral"></i>No trade exit</span>'
        '<span><i class="legend-swatch negative"></i>Loss day</span>'
        "</div></div>"
        '<div data-calendar="backtest">'
        + "".join(panels)
        + "</div>"
    )


def main() -> None:
    frames = frames_from_csv()
    account = load(ACCOUNT)
    selection = load(SELECTION)
    locked = load(ACCOUNT_LOCKED)
    core_locked = load(CORE_LOCKED)
    sleeve_locked = load(SLEEVE_LOCKED)

    closes = frames["close"]
    train_index = closes.loc[S.TRAIN_START:S.TRAIN_END].index
    locked_index = closes.loc[S.TEST_START:S.TEST_END].index
    train = run_account(frames, build_lanes(frames, account, train_index), sleeve_size=0.20)
    base = run_account(frames, build_lanes(frames, account, locked_index), sleeve_size=0.20)
    volatile = volatile_days(closes).loc[locked_index]
    size_check = run_account(frames, build_lanes(frames, account, locked_index), sleeve_size=0.20, volatile_sleeve_size=0.10, volatile=volatile)

    if train["metrics"] != selection["final_training_metrics"]:
        raise SystemExit("training replay does not match saved training metrics")
    if base["metrics"] != locked["base"]["metrics"]:
        raise SystemExit("locked replay does not match saved locked metrics")
    if size_check["metrics"] != locked["size_check"]["metrics"]:
        raise SystemExit("size-check replay does not match saved size-check metrics")

    rows = ledger_rows(train["trades"], "training", S.COST_RATE)
    rows.extend(ledger_rows(base["trades"], "locked", S.COST_RATE))
    rows.sort(key=lambda row: (row["window"], row["exit_date"], row["lane"]))
    write_workbook(rows)

    ledger_payload = {
        "method": {
            "source": "frozen settings and saved study prices",
            "engine": "read-only account replay",
            "training_window": [S.TRAIN_START, S.TRAIN_END],
            "locked_window": [S.TEST_START, S.TEST_END],
            "cost_rate": S.COST_RATE,
            "starting_capital": S.STARTING_CAPITAL,
            "write_once_files_touched": False,
        },
        "verification": {
            "training_metrics_match_saved": True,
            "locked_metrics_match_saved": True,
            "size_check_metrics_match_saved": True,
        },
        "metrics_from_saved_files": {
            "training": selection["final_training_metrics"],
            "locked_base": locked["base"]["metrics"],
            "locked_size_check": locked["size_check"]["metrics"],
            "core_base": core_locked["base"],
            "core_double_cost": core_locked["double_cost"],
            "core_double_cost_impact": core_locked["impact"],
        },
        "ledger_summary": {
            "locked_gross_losses": round(sum(row["pnl_dollars"] for row in rows if row["window"] == "locked" and row["pnl_dollars"] < 0), 2),
            "locked_loss_count": sum(1 for row in rows if row["window"] == "locked" and row["pnl_dollars"] < 0),
            "locked_win_count": sum(1 for row in rows if row["window"] == "locked" and row["net_return"] > 0),
            "locked_win_rate": round(sum(1 for row in rows if row["window"] == "locked" and row["net_return"] > 0) / max(1, sum(1 for row in rows if row["window"] == "locked")), 6),
            "locked_total_trade_pnl": round(sum(row["pnl_dollars"] for row in rows if row["window"] == "locked"), 2),
        },
        "trades": rows,
    }
    LEDGER_JSON.write_text(json.dumps(ledger_payload, indent=2) + "\n", encoding="utf-8")
    pd.DataFrame(rows)[[key for key, _ in COLUMNS]].to_csv(LEDGER_CSV, index=False)

    base_metrics = locked["base"]["metrics"]
    size_metrics = locked["size_check"]["metrics"]
    core_base = core_locked["base"]
    core_double = core_locked["double_cost"]
    impact = core_locked["impact"]
    locked_rows = [row for row in rows if row["window"] == "locked"]
    train_curve = [{"date": str(date.date()), "value": round(float(value), 4)} for date, value in train["equity"].items()]
    locked_curve = locked["base"]["equity_curve"]
    labels = [point["date"] for point in train_curve] + [point["date"] for point in locked_curve]
    split = len(train_curve)
    lo = min(point["value"] for point in train_curve + locked_curve) * 0.97
    hi = max(point["value"] for point in train_curve + locked_curve) * 1.03
    equity_values_train = [point["value"] for point in train_curve] + [None] * len(locked_curve)
    equity_values_locked = [None] * split + [point["value"] for point in locked_curve]
    index_by_date = {value: index for index, value in enumerate(labels)}
    marker_candidates = [
        (0, "Start", equity_values_train[0]),
        (split, "Locked test starts", equity_values_locked[0]),
        (max(range(len(labels)), key=lambda i: equity_values_train[i] if equity_values_train[i] is not None else equity_values_locked[i]), "Highest point", None),
        (len(labels) - 1, "Latest point", equity_values_locked[-1]),
    ]
    markers = []
    seen_markers = set()
    for index, label, value in marker_candidates:
        if index in seen_markers or index < 0 or index >= len(labels):
            continue
        seen_markers.add(index)
        resolved = value
        if resolved is None:
            resolved = equity_values_train[index] if equity_values_train[index] is not None else equity_values_locked[index]
        if resolved is None:
            continue
        markers.append({"index": index, "value": float(resolved), "tip": f"{label}: {labels[index]}, ${float(resolved):,.2f}"})
    equity_svg = time_chart("equity-chart", labels, [
        {"name": "training", "label": "Training", "window": "training", "values": equity_values_train, "klass": "line"},
        {"name": "locked", "label": "Locked", "window": "locked", "values": equity_values_locked, "klass": "line second"},
    ], lo, hi, markers)

    train_dd = drawdown_series(train_curve)
    locked_dd = drawdown_series(locked_curve)
    dd_values = [point["drawdown"] for point in train_dd + locked_dd]
    dd_lo, dd_hi = min(dd_values) * 1.08, 0.0
    dd_svg = time_chart("underwater-chart", labels, [
        {"name": "training", "label": "Training", "window": "training", "values": [p["drawdown"] for p in train_dd] + [None] * len(locked_dd), "klass": "line"},
        {"name": "locked", "label": "Locked", "window": "locked", "values": [None] * len(train_dd) + [p["drawdown"] for p in locked_dd], "klass": "line second"},
    ], dd_lo, dd_hi)

    lane_pnl: dict[str, float] = defaultdict(float)
    monthly_pnl: dict[str, float] = defaultdict(float)
    daily_pnl: dict[str, float] = defaultdict(float)
    cumulative = 0.0
    cumulative_points = []
    returns = []
    for row in sorted(locked_rows, key=lambda item: item["exit_date"]):
        lane_pnl[row["lane"].replace("_", " ")] += row["pnl_dollars"]
        monthly_pnl[row["exit_date"][:7]] += row["pnl_dollars"]
        daily_pnl[row["exit_date"]] += row["pnl_dollars"]
        returns.append(row["net_return"])
        if row["pnl_dollars"] < 0:
            cumulative += row["pnl_dollars"]
            cumulative_points.append((row["exit_date"], cumulative))
    hist_labels, hist_counts = [], []
    for bucket in range(-5, 6):
        low, high = bucket * 0.01, (bucket + 1) * 0.01
        count = sum(1 for value in returns if low <= value < high)
        hist_labels.append(f"{low:.0%} to {high:.0%}")
        hist_counts.append(count)
    worst = sorted(locked_rows, key=lambda row: row["pnl_dollars"])[:10]
    worst_rows = "".join(
        "<tr>"
        f'<td>{esc(row["lane"].replace("_", " "))}</td><td class="ticker">{esc(row["ticker"])}</td>'
        f'<td>{esc(row["exit_date"])}</td><td class="num negative">{money(row["pnl_dollars"])}</td>'
        f'<td>{esc(row["exit_reason"])}</td></tr>'
        for row in worst
    )
    monthly_labels = sorted(monthly_pnl)
    monthly_svg = bar_chart([(label, monthly_pnl[label]) for label in monthly_labels], "monthly P&L", True)
    distribution_svg = bar_chart(list(zip(hist_labels, hist_counts)), "return distribution")
    lane_svg = bar_chart(sorted(lane_pnl.items(), key=lambda item: item[1]), "profit by lane", True)
    cumulative_labels = [label for label, _ in cumulative_points] or labels[:1]
    cumulative_values = [value for _, value in cumulative_points] or [0.0]
    cumulative_svg = time_chart("cumulative-losses-chart", cumulative_labels, [
        {"name": "cumulative losses", "label": "Cumulative losses", "window": "locked", "values": cumulative_values, "klass": "line third"}
    ], min(cumulative_values) * 1.05 or -1, 0)

    document = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Backtest</title>
</head>
<body>
<div class="page-head"><div><h1>Backtest</h1>
  <p>Frozen results from {S.TRAIN_START} to {S.TRAIN_END} and the locked test {S.TEST_START} to {S.TEST_END}.</p></div></div>

<section class="section reveal" id="headline">
  <div class="kpi-grid">
    <div class="glass kpi"><div class="label">Locked profit</div>
      <div class="figure positive">{money(base_metrics['final_equity'] - S.STARTING_CAPITAL)}</div></div>
    <div class="glass kpi"><div class="label">Maximum drawdown</div>
      <div class="figure negative">{percent(base_metrics['max_drawdown'])}</div></div>
    <div class="glass kpi"><div class="label">Profit factor</div>
      <div class="figure">{base_metrics['profit_factor']}</div></div>
  </div>
</section>

<section class="section reveal" id="equity">
  <div class="section-title"><h2>Equity</h2>
    <div class="range-buttons" data-range-buttons="equity-chart">
      <button type="button" class="range-button active" data-range="all">All</button>
      <button type="button" class="range-button" data-range="training">Training</button>
      <button type="button" class="range-button" data-range="locked">Locked</button>
    </div></div>
  <div class="panel">{equity_svg}</div>
</section>

<section class="section reveal" id="underwater">
  <div class="section-title"><h2>Underwater</h2>
    <div class="range-buttons" data-range-buttons="underwater-chart">
      <button type="button" class="range-button active" data-range="all">All</button>
      <button type="button" class="range-button" data-range="training">Training</button>
      <button type="button" class="range-button" data-range="locked">Locked</button>
    </div></div>
  <div class="panel">{dd_svg}</div>
</section>

<section class="section reveal" id="patterns">
  <div class="section-title"><h2>Trade patterns</h2><a class="download-link" href="../../reports/backtest_trades.xlsx">Download workbook</a></div>
  <div class="panel-grid two pattern-grid">
    <div class="lane-stack">
      <div class="panel compact"><h3>Profit by lane</h3>{lane_svg}</div>
      <div class="glass metrics-glass"><div class="metric-list">
        <div class="metric-row"><strong>Gross losses</strong><span class="negative">{money(ledger_payload['ledger_summary']['locked_gross_losses'])}</span></div>
        <div class="metric-row"><strong>Win rate</strong><span>{ledger_payload['ledger_summary']['locked_win_rate']:.2%}</span></div>
        <div class="metric-row"><strong>Size-check profit</strong><span>{money(size_metrics['final_equity'] - S.STARTING_CAPITAL)}</span></div>
      </div></div>
    </div>
    <div class="panel"><h3>Monthly P&amp;L</h3>{monthly_svg}</div>
    <div class="panel tall"><h3>Return distribution</h3>{distribution_svg}</div>
    <div class="panel"><h3>Cumulative losses</h3>
      <p class="range-note">Locked period only</p>{cumulative_svg}</div>
  </div>
</section>

<div class="panel-grid two">
<section class="section reveal" id="calendar">
  <div class="section-title"><h2>Daily P&amp;L</h2></div>
  <div class="panel">{calendar_chart(locked_rows, S.TEST_START, S.TEST_END)}
    <p class="day-detail" data-calendar-detail="backtest"></p></div>
</section>

<section class="section reveal" id="worst">
  <div class="section-title"><h2>Ten worst trades</h2>
    <a class="download-link" href="../../reports/backtest_trades.xlsx">Open all trades</a></div>
  <div class="panel"><table id="worst-trades" class="sortable" data-table-label="Ten worst trades">
  <thead><tr><th>Lane</th><th>Ticker</th><th>Exit date</th><th class="num">P&amp;L</th><th>Reason</th></tr></thead>
  <tbody>{worst_rows}</tbody></table></div>
</section>
</div>

<section class="section reveal" id="provenance">
  <div class="section-title"><h2>Provenance</h2></div>
  <div class="panel"><table data-no-sort="true">
  <thead><tr><th>Source</th><th>Status</th></tr></thead><tbody>
  <tr><td>Training selection <span class="note mono">account selection</span></td><td>Unchanged</td></tr>
  <tr><td>Locked account result <span class="note mono">account locked</span></td><td>Unchanged</td></tr>
  <tr><td>Core locked result <span class="note mono">core locked test</span></td><td>Unchanged</td></tr>
  <tr><td>Sleeve locked result <span class="note mono">sleeve locked</span></td><td>Unchanged</td></tr>
  <tr><td>Trade ledger <span class="note mono">backtest trades</span></td><td>Rebuilt from frozen replay</td></tr>
  </tbody></table></div>
</section>
</body>
</html>
"""
    document = dashboard_shell.apply(document, "backtest")
    OUTPUT.write_text(document, encoding="utf-8")
    print(f"ledger: {LEDGER_JSON} rows={len(rows)}")
    print(f"workbook: {WORKBOOK} sheets=2")
    print(f"dashboard: {OUTPUT} bytes={len(document.encode('utf-8'))}")


if __name__ == "__main__":
    main()
