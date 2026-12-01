"""Build the live bot page from saved checks and dry-run outputs."""

from __future__ import annotations

import html
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def slug(text: str) -> str:
    return text.lower().replace(" ", "-")
sys.path.insert(0, str(ROOT / "src"))
import dashboard_shell  # noqa: E402
import live_bot as lb  # noqa: E402

CHECKS = ROOT / "reports" / "live_checks.csv"
ORDERS = ROOT / "results" / "live_next_orders.json"
SNAPSHOT = ROOT / "results" / "live_snapshot.json"
LIMITS = ROOT / "results" / "live_limit_dry_runs.json"
LIFECYCLE = ROOT / "results" / "lifecycle_rotation_dry.json"
OUTPUT = ROOT / "dashboard" / "sections" / "live.html"

TEST_LABELS = {
    "signal_parity_60d": "Signals match the backtest",
    "double_run_sends_nothing": "Running twice sends no duplicate order",
    "fed_call_coverage": "Fed statement call applies on its date",
    "first_run_unrecognized_stop": "Unknown broker position blocks the first run",
    "send_orders_stop_cancel": "Stop cancellation uses the current broker method",
    "bad_day_baseline": "Stale equity does not trigger a bad day",
    "reconciliation_hard_stop": "Position mismatch blocks trading",
    "tick_state_persistence": "Tick saves the state it changes",
    "sleeve_lifecycle": "Sleeve lifecycle rules pass",
    "paper_order_place_cancel": "Broker access check passed",
    "evening_eleven_steps": "Evening routine completes every step",
}


def esc(value) -> str:
    return html.escape(str(value))


def badge(status: str) -> str:
    value = str(status).lower()
    return f'<span class="badge {value}">{esc(value)}</span>'


def status_text(value) -> str:
    text = str(value).replace("_", " ").strip()
    return text[:1].upper() + text[1:] if text else ""


def main() -> None:
    checks = pd.read_csv(CHECKS)
    queued = json.loads(ORDERS.read_text(encoding="utf-8"))
    snapshot = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    broker_orders = snapshot.get("open_orders", [])
    limit_runs = json.loads(LIMITS.read_text(encoding="utf-8"))
    lifecycle = json.loads(LIFECYCLE.read_text(encoding="utf-8"))

    state = lb.load_json(ROOT / lb.load_json(lb.CONFIG)["state"])
    gate = lb.real_run_allowed(lb.client())
    pause = lb.risk_paths()["pause"].exists()
    sell_all = lb.risk_paths()["sell_all"].exists()

    test_rows = []
    for _, row in checks.iterrows():
        name = str(row["check"])
        status = str(row["status"]).lower()
        detail = str(row["detail"])
        if "skipped" in detail.lower():
            note = "Simulated in read-only mode"
        elif "mismatch" in detail.lower() or "stop" in detail.lower():
            note = "Broker position checks passed"
        elif "filters" in detail.lower():
            note = "Filter and order checks passed"
        else:
            note = "Saved check report"
        test_rows.append(
            "<tr>"
            f'<td>{esc(TEST_LABELS.get(name, name.replace("_", " ")))}</td>'
            f'<td>{badge(status)}</td>'
            "</tr>"
        )
    test_body = "".join(test_rows)

    order_rows = "".join(
        "<tr>"
        f'<td class="ticker">{esc(order["ticker"])}</td><td>{esc(order["side"])}</td>'
        f'<td class="num">{order["qty"]}</td><td>{esc(order["sleeve"])}</td>'
        f'<td>{esc(order["type"])}</td><td class="num">{order.get("stop_pct", "")}</td>'
        "</tr>"
        for order in queued.get("queued_orders", [])
    ) or '<tr><td colspan="6">No orders queued in the saved dry run</td></tr>'

    def order_label(row: dict) -> str:
        return str(row.get("type") or "market").replace("_", "-")

    broker_order_rows = "".join(
        "<tr>"
        f'<td class="ticker">{esc(row["ticker"])}</td><td>{esc(row["side"])}</td>'
        f'<td class="num">{row["shares"]}</td><td>{esc(order_label(row))}</td>'
        f'<td>{esc(status_text(row["status"]))}</td>'
        f'<td>{esc(row.get("client_order_id", ""))}</td>'
        "</tr>"
        for row in broker_orders
    ) or '<tr><td colspan="6">No broker open orders</td></tr>'

    risk_rows = []
    for name, item in limit_runs["scenarios"].items():
        risk_rows.append(
            "<tr>"
            f'<td>{esc(name.replace("_", " "))}</td>'
            f'<td class="num">{len(item["orders"])}</td>'
            f'<td>{badge("PASS" if not item["aborted"] else "FAIL")}</td>'
            f'<td>{"active" if item.get("pause_active") else "clear"}</td>'
            "</tr>"
        )
    risk_body = "".join(risk_rows)

    life_rows = "".join(
        "<tr>"
        f'<td class="ticker">{esc(ticker)}</td><td>{esc(item["status"])}</td>'
        f'<td class="num">{item["drawdown"]:.2%}</td>'
        f'<td class="num">{item["kill_line"]:.2%}</td>'
        "</tr>"
        for ticker, item in lifecycle.get("statuses", {}).items()
    ) or '<tr><td colspan="4">No sleeve status saved</td></tr>'

    gate_label = "open" if gate.get("allowed") else "closed"
    active = [
        ("Pause file", pause), ("Sell everything", sell_all),
        ("Borrowing stop", bool(state.get("borrowing_stop_active", False))),
    ]
    active_rows = "".join(
        f'<div class="metric-row"><strong>{esc(name)}</strong><span data-live="{slug(name)}">{"active" if value else "clear"}</span></div>'
        for name, value in active
    )

    document = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Live Bot</title>
<link rel="stylesheet" href="../assets/style.css">
</head>
<body>
<div class="page-head">
  <div><h1>Live bot</h1>
  <p>Current gate, broker open orders, saved dry runs, risk limits, sleeve lifecycle, and bot checks.</p></div>
</div>

<section class="section reveal" id="bot-status">
  <div class="section-title"><h2>Bot status</h2><p>New York time <span data-live="ny-time">{esc(gate.get("ny_time", "unknown")[:16])}</span></p></div>
  <div class="split">
    <div class="panel"><div class="metric-list">
      <div class="metric-row"><strong>Trading gate</strong><span data-live="trading-gate">{esc(gate_label)}</span></div>
      <div class="metric-row"><strong>Paper account</strong><span data-live="paper-account">{"yes" if gate.get("paper") else "no"}</span></div>
      <div class="metric-row"><strong>Last evening run</strong><span data-live="last-evening-run">{esc(state.get("last_evening_run_date", "none"))}</span></div>
      <div class="metric-row"><strong>Broker open orders</strong><span data-live="broker-open-orders">{len(broker_orders)}</span></div>
      <div class="metric-row"><strong>Saved dry-run orders</strong><span data-live="saved-dry-run-orders">{len(queued.get("queued_orders", []))} not sent</span></div>
    </div></div>
    <div class="panel">{active_rows}</div>
  </div>
</section>

<div class="panel-grid two live-grid">
<div class="live-column">
<section class="section reveal" id="orders">
  <div class="section-title"><h2>Broker open orders</h2></div>
  <div class="panel"><div class="table-wrap"><table data-live-open-orders>
  <thead><tr><th>Ticker</th><th>Side</th><th class="num">Quantity</th>
  <th>Type</th><th>Status</th><th>Client order id</th></tr></thead>
  <tbody>{broker_order_rows}</tbody></table></div></div>
  <p class="panel-note">Read live from Alpaca. A sell order reduces an existing position; it is not a new buy.</p>
</section>

<section class="section reveal" id="dry-run-orders">
  <div class="section-title"><h2>Saved next-open dry-run orders</h2></div>
  <div class="panel"><div class="table-wrap"><table class="sortable">
  <thead><tr><th>Ticker</th><th>Side</th><th class="num">Quantity</th><th>Lane</th><th>Type</th><th class="num">Stop</th></tr></thead>
  <tbody>{order_rows}</tbody></table></div></div>
  <p class="panel-note">Dry run only. These orders were not sent to the broker.</p>
</section>

<section class="section reveal" id="sleeve-lifecycle">
  <div class="section-title"><h2>Sleeve lifecycle</h2></div>
  <div class="panel"><table class="sortable" data-live-sleeves>
  <thead><tr><th>Sleeve</th><th>Status</th><th class="num">Drawdown</th><th class="num">Kill line</th></tr></thead>
  <tbody>{life_rows}</tbody></table></div>
  <div class="glass rotation-panel">
  <h3>Rotation check</h3>
  <div class="metric-list">
  <div class="metric-row"><strong>Candidate</strong><span>{esc(lifecycle['rotation']['ticker'])} replacing {esc(lifecycle['rotation']['replace'])}</span></div>
  <div class="metric-row"><strong>Result</strong><span>{esc(lifecycle['rotation']['effect'])}</span></div>
  </div></div>
</section>
</div>

<div class="live-column">
<section class="section reveal" id="risk-limits">
  <div class="section-title"><h2>Risk limits</h2></div>
  <div class="panel"><table class="sortable">
  <thead><tr><th>Scenario</th><th class="num">Orders</th><th>Result</th><th>Pause</th></tr></thead>
  <tbody>{risk_body}</tbody></table></div>
</section>

<section class="section reveal" id="checks">
  <div class="section-title"><h2>Checks</h2></div>
  <div class="filters" data-filter-table="bot-checks">
    <label>Result <select data-filter-column="1"><option value="all">All results</option>
    <option value="pass">pass</option><option value="fail">fail</option></select></label>
    <span data-filter-count></span>
  </div>
  <div class="panel"><table id="bot-checks" class="sortable">
  <thead><tr><th>Check</th><th>Result</th></tr></thead><tbody>{test_body}</tbody></table></div>
</section>
</div>
</div>
</body>
</html>
"""
    document = dashboard_shell.apply(document, "live")
    OUTPUT.write_text(document, encoding="utf-8")
    print(f"live: {OUTPUT}; checks {len(checks)}; gate {gate_label}")


if __name__ == "__main__":
    main()
