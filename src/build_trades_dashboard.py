"""Build the Trading Desk page from the shared read-only live snapshot."""

from __future__ import annotations

import html
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import dashboard_shell  # noqa: E402

OUTPUT = ROOT / "dashboard" / "sections" / "trades.html"
SNAPSHOT = ROOT / "results" / "live_snapshot.json"


def esc(value) -> str:
    return html.escape(str(value))


def money(value) -> str:
    value = float(value or 0.0)
    return ("+" if value > 0 else "-" if value < 0 else "") + f"${abs(value):,.2f}"


def sign(value) -> str:
    value = float(value or 0.0)
    return "positive" if value > 0 else "negative" if value < 0 else "neutral"


def status_text(value) -> str:
    text = str(value).replace("_", " ").strip()
    return text[:1].upper() + text[1:] if text else ""


def main() -> None:
    payload = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    account = payload.get("account", {})
    summary = payload.get("summary", {})
    positions = payload.get("positions", [])
    trades = payload.get("trades", [])
    daily = payload.get("daily_pnl", [])
    equity = float(account.get("equity", 0.0))
    pnl = float(summary.get("pnl_vs_start", 0.0))
    daily_change = float(summary.get("daily_change", 0.0))

    trade_rows = "".join(
        "<tr>"
        f'<td>{esc(row["date"])}</td><td class="ticker">{esc(row["ticker"])}</td>'
        f'<td>{esc(row["side"])}</td><td class="num">{row["shares"]}</td>'
        f'<td class="num">{esc(row["price"] if row["price"] is not None else "—")}</td>'
        f'<td>{esc(status_text(row["status"]))}</td>'
        f'<td class="num {sign(row.get("realized_pnl"))}">{esc(money(row.get("realized_pnl")))}</td>'
        "</tr>"
        for row in sorted(trades, key=lambda item: (item["date"], item["ticker"], item["id"]))
    ) or '<tr><td colspan="7">No trades recorded</td></tr>'

    daily_rows = "".join(
        f'<tr><td>{esc(row["date"])}</td>'
        f'<td class="num {sign(row["pnl"])}">{money(row["pnl"])}</td></tr>'
        for row in daily
    ) or '<tr><td colspan="2">No realized P&amp;L</td></tr>'

    position_rows = "".join(
        "<tr>"
        f'<td class="ticker">{esc(row["symbol"])}</td><td class="num">{row["qty"]}</td>'
        f'<td class="num">{row["avg_entry_price"]:.2f}</td>'
        f'<td class="num">{row["bid"]:.2f}</td><td class="num">{row["last"]:.2f}</td>'
        f'<td class="num {sign(row["unrealized_pnl"])}">{money(row["unrealized_pnl"])}</td>'
        "</tr>"
        for row in positions
    ) or '<tr><td colspan="6">No open positions</td></tr>'

    document = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Trading Desk</title>
</head>
<body>
<div class="page-head">
  <div><h1>Trading desk</h1>
  <p>Read-only paper account activity, open risk, and profit and loss.</p></div>
  <span id="live-status" class="live-status delayed">DELAYED</span>
</div>

<section class="section reveal">
  <div class="kpi-grid">
    <div class="glass kpi"><div class="label">Account balance</div>
      <div class="figure" data-live="equity">${equity:,.2f}</div></div>
    <div class="glass kpi"><div class="label">Profit or loss</div>
      <div class="figure {sign(pnl)}" data-live="pnl">{money(pnl)}</div></div>
    <div class="glass kpi"><div class="label">Daily change</div>
      <div class="figure {sign(daily_change)}" data-live="daily-change">{money(daily_change)}</div></div>
  </div>
</section>

<div class="panel-grid desk-top">
<section class="section reveal" id="positions">
  <div class="section-title"><h2>Open positions</h2></div>
  <div class="glass panel"><div class="table-wrap"><table data-live-positions>
  <thead><tr><th>Ticker</th><th class="num">Quantity</th><th class="num">Entry</th>
  <th class="num">Bid</th><th class="num">Last</th><th class="num">Unrealized</th></tr></thead>
  <tbody>{position_rows}</tbody></table></div></div>
</section>

<section class="section reveal" id="account-figures">
  <div class="section-title"><h2>Account figures</h2></div>
  <div class="glass panel"><div class="metric-list">
    <div class="metric-row"><strong>Starting balance</strong><span>${payload['starting_balance']:,.2f}</span></div>
    <div class="metric-row"><strong>Cash</strong><span data-live="cash">${account.get('cash', 0):,.2f}</span></div>
    <div class="metric-row"><strong>Buying power</strong><span data-live="buying-power">${account.get('buying_power', 0):,.2f}</span></div>
    <div class="metric-row"><strong>Unrealized P&amp;L</strong><span class="{sign(summary.get('unrealized_pnl'))}" data-live="unrealized">{money(summary.get('unrealized_pnl'))}</span></div>
    <div class="metric-row"><strong>Realized P&amp;L</strong><span class="{sign(summary.get('realized_pnl'))}">{money(summary.get('realized_pnl'))}</span></div>
  </div></div>
</section>
</div>

<div class="panel-grid desk-bottom">
<section class="section reveal" id="every-trade">
  <div class="section-title"><h2>Every trade</h2></div>
  <div class="glass panel"><div class="table-wrap"><table id="every-trade-table" class="sortable">
  <thead><tr><th>Date</th><th>Ticker</th><th>Side</th><th class="num">Shares</th>
  <th class="num">Price</th><th>Status</th><th class="num">Realized P&amp;L</th></tr></thead>
  <tbody>{trade_rows}</tbody></table></div></div>
</section>

<section class="section reveal" id="daily-pnl">
  <div class="section-title"><h2>Daily realized P&amp;L</h2></div>
  <div class="glass panel"><div class="table-wrap"><table id="daily-pnl-table" class="sortable">
  <thead><tr><th>Date</th><th class="num">Realized P&amp;L</th></tr></thead><tbody>{daily_rows}</tbody></table></div></div>
</section>
</div>
</body>
</html>
"""
    document = dashboard_shell.apply(document, "trades")
    OUTPUT.write_text(document, encoding="utf-8")
    print(f"trading desk: {OUTPUT}; equity ${equity:,.2f}; positions {len(positions)}")


if __name__ == "__main__":
    main()
