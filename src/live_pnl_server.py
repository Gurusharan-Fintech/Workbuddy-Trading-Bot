"""Read-only local JSON service for the Trades & P&L dashboard.

Runs on 127.0.0.1:8765. Every request reads the paper broker and local files,
computes P&L, and returns one JSON object. The service never uses a broker
write endpoint and never changes a config, order, or position.
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockLatestQuoteRequest
from alpaca.trading.enums import QueryOrderStatus
from alpaca.trading.requests import GetOrdersRequest, GetPortfolioHistoryRequest
from dotenv import dotenv_values
from pandas.tseries.holiday import USFederalHolidayCalendar

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "config"))
import settings as S  # noqa: E402
import live_bot as lb  # noqa: E402

HOST = "127.0.0.1"
PORT = 8765
LEGACY_ORDERS = ROOT / "archive" / "legacy_account" / "legacy_order_ids.json"
PORTFOLIO_HISTORY = ROOT / "results" / "portfolio_history.json"
STARTING_BALANCE = float(S.STARTING_CAPITAL)
OPEN_STATUSES = {"new", "accepted", "pending_new", "partially_filled"}


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return {} if default is None else default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {} if default is None else default


def legacy_keys() -> set[str]:
    payload = load_json(LEGACY_ORDERS)
    return set(payload.get("order_ids", [])) | set(payload.get("client_order_ids", []))


def date_text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    if hasattr(value, "date"):
        return str(value.date())
    return str(value)[:10]


def enum_value(value: Any) -> str:
    return str(getattr(value, "value", value))


def market_open_now() -> bool:
    now = datetime.now(ZoneInfo("America/New_York"))
    if now.weekday() >= 5:
        return False
    minutes = now.hour * 60 + now.minute
    if not (9 * 60 + 30 <= minutes < 16 * 60):
        return False
    holidays = USFederalHolidayCalendar().holidays(
        start=now.date() - pd.Timedelta(days=1),
        end=now.date() + pd.Timedelta(days=1),
    )
    return pd.Timestamp(now.date()) not in holidays


def data_client() -> StockHistoricalDataClient:
    env = dotenv_values(ROOT / ".env")
    return StockHistoricalDataClient(
        env["ALPACA_API_KEY"], env["ALPACA_SECRET_KEY"]
    )


def order_row(order: Any, source: str = "alpaca_order") -> dict:
    filled_qty = float(getattr(order, "filled_qty", 0) or 0)
    qty = float(getattr(order, "qty", 0) or 0)
    price = getattr(order, "filled_avg_price", None)
    client_id = str(getattr(order, "client_order_id", "") or "")
    order_type = enum_value(getattr(order, "type", None))
    intent_type = order_type
    for row in log_rows():
        if row["client_order_id"] == client_id and row.get("type"):
            intent_type = str(row["type"])
            break
    return {
        "id": str(order.id),
        "client_order_id": client_id,
        "date": date_text(getattr(order, "filled_at", None))
        or date_text(getattr(order, "created_at", None)),
        "ticker": str(order.symbol),
        "side": enum_value(order.side),
        "shares": int(filled_qty) if filled_qty else int(qty),
        "price": float(price) if price else None,
        "source": source,
        "status": enum_value(order.status),
        "type": intent_type,
        "broker_type": order_type,
        "realized_pnl": None,
    }


def log_rows() -> list[dict]:
    rows = []
    for path in sorted((ROOT / "logs").glob("live_evening_*.log")):
        payload = load_json(path)
        date = str(payload.get("as_of", path.stem.replace("live_evening_", "")))
        for order in payload.get("queued_orders", []):
            rows.append(
                {
                    "id": str(order.get("id", "")),
                    "client_order_id": str(order.get("id", "")),
                    "date": str(order.get("date", date)),
                    "ticker": str(order.get("ticker", "")),
                    "side": str(order.get("side", "")),
                    "shares": int(order.get("qty", 0)),
                    "price": None,
                    "source": "bot_log",
                    "status": "queued_for_next_open",
                    "type": str(order.get("type", "")),
                    "realized_pnl": None,
                }
            )
    for order in load_json(ROOT / "config" / "state.json").get("queued_orders", []):
        rows.append(
            {
                "id": str(order.get("id", "")),
                "client_order_id": str(order.get("id", "")),
                "date": str(order.get("date", "")),
                "ticker": str(order.get("ticker", "")),
                "side": str(order.get("side", "")),
                "shares": int(order.get("qty", 0)),
                "price": None,
                "source": "queued",
                "status": "queued_in_state",
                "type": str(order.get("type", "")),
                "realized_pnl": None,
            }
        )
    return rows


def fifo_realized(rows: list[dict]) -> tuple[dict[str, float], dict[str, float]]:
    lots: dict[str, list[list[float]]] = defaultdict(list)
    realized_by_order: dict[str, float] = {}
    realized_by_date: dict[str, float] = defaultdict(float)
    buys = [
        row for row in rows
        if row["source"] == "alpaca_fill" and row["side"] == "buy" and row["price"]
    ]
    sells = [
        row for row in rows
        if row["source"] == "alpaca_fill" and row["side"] == "sell" and row["price"]
    ]
    for buy in sorted(buys, key=lambda row: (row["date"], row["id"])):
        lots[buy["ticker"]].append([float(buy["shares"]), float(buy["price"]), buy["id"]])
    for sell in sorted(sells, key=lambda row: (row["date"], row["id"])):
        remaining = float(sell["shares"])
        pnl = 0.0
        while remaining > 0 and lots[sell["ticker"]]:
            lot = lots[sell["ticker"]][0]
            qty = min(remaining, lot[0])
            pnl += (float(sell["price"]) - lot[1]) * qty
            lot[0] -= qty
            remaining -= qty
            if lot[0] <= 0:
                lots[sell["ticker"]].pop(0)
        realized_by_order[sell["id"]] = round(pnl, 2)
        realized_by_date[sell["date"]] += pnl
    return realized_by_order, dict(realized_by_date)


def latest_prices(positions: list[Any]) -> tuple[dict[str, dict], list[str]]:
    symbols = sorted({str(position.symbol) for position in positions})
    if not symbols:
        return {}, []
    try:
        quotes = data_client().get_stock_latest_quote(
            StockLatestQuoteRequest(symbol_or_symbols=symbols)
        )
    except Exception as exc:
        quotes = {}
    broker_prices = {
        str(position.symbol): float(getattr(position, "current_price", 0) or 0)
        for position in positions
    }
    prices: dict[str, dict] = {}
    problems: list[str] = []
    for symbol in symbols:
        quote = quotes.get(symbol) if isinstance(quotes, dict) else None
        bid = float(getattr(quote, "bid_price", 0) or 0) if quote else 0.0
        last = float(getattr(quote, "last_price", 0) or 0) if quote else 0.0
        quote_price = bid if bid > 0 else last
        broker_price = broker_prices.get(symbol, 0.0)
        if quote_price <= 0 and broker_price <= 0:
            problems.append(f"{symbol}: no quote or broker price")
        prices[symbol] = {
            "bid": bid if bid > 0 else broker_price,
            "last": last if last > 0 else broker_price,
            "price": broker_price if broker_price > 0 else quote_price,
        }
    return prices, problems


def portfolio_history(client: Any, current_equity: float) -> list[dict]:
    """Build a dated equity series from the read-only all-history endpoint."""
    try:
        history = client.get_portfolio_history(
            GetPortfolioHistoryRequest(period="all", timeframe="1D")
        )
        rows = []
        for timestamp, equity in zip(history.timestamp, history.equity):
            value = float(equity)
            if value <= 0:
                continue
            stamp = datetime.fromtimestamp(float(timestamp), timezone.utc).astimezone(
                ZoneInfo("America/New_York")
            )
            rows.append({"date": stamp.date().isoformat(), "value": round(value, 2)})
    except Exception:
        rows = []
    if not rows:
        today = datetime.now(ZoneInfo("America/New_York")).date().isoformat()
        return [{"date": today, "value": round(float(current_equity), 2)}]
    rows.sort(key=lambda row: row["date"])
    if rows[0]["date"] != datetime.now(ZoneInfo("America/New_York")).date().isoformat() and rows[0]["value"] != STARTING_BALANCE:
        start = datetime.fromisoformat(rows[0]["date"]).date() - timedelta(days=1)
        rows.insert(0, {"date": start.isoformat(), "value": STARTING_BALANCE})
    today = datetime.now(ZoneInfo("America/New_York")).date().isoformat()
    if rows[-1]["date"] == today:
        rows[-1]["value"] = round(float(current_equity), 2)
    else:
        rows.append({"date": today, "value": round(float(current_equity), 2)})
    return rows


def previous_session_close(client: Any) -> tuple[str | None, float | None]:
    """Read the latest completed session close from 15-minute portfolio history."""
    try:
        history = client.get_portfolio_history(
            GetPortfolioHistoryRequest(period="5D", timeframe="15Min")
        )
        today = datetime.now(ZoneInfo("America/New_York")).date()
        completed = []
        for timestamp, equity in zip(history.timestamp, history.equity):
            stamp = datetime.fromtimestamp(float(timestamp), timezone.utc).astimezone(
                ZoneInfo("America/New_York")
            )
            if stamp.date() < today:
                completed.append((stamp.date().isoformat(), float(equity)))
        return completed[-1] if completed else (None, None)
    except Exception:
        return None, None


def bot_status_payload(open_order_count: int) -> dict:
    """Current bot gate, control state and sleeve lifecycle for the Live Bot page."""
    now = datetime.now(ZoneInfo("America/New_York"))
    state = load_json(ROOT / "config" / "state.json")
    queued = load_json(ROOT / "results" / "live_next_orders.json")
    lifecycle = load_json(ROOT / "results" / "lifecycle_rotation_dry.json")
    env = dotenv_values(ROOT / ".env")
    start_hour, end_hour = load_json(ROOT / "config" / "live.json")["real_run_hours_et"]
    paper = bool(env.get("ALPACA_PAPER", ""))
    gate_open = paper and start_hour <= now.hour < end_hour
    sleeves = []
    for ticker, item in sorted(lifecycle.get("statuses", {}).items()):
        sleeves.append({
            "ticker": ticker,
            "status": str(item.get("status", "watch")),
            "drawdown": round(float(item.get("drawdown", 0) or 0), 4),
            "kill_line": round(float(item.get("kill_line", 0) or 0), 4),
        })
    return {
        "ny_time": now.isoformat(),
        "trading_gate": "open" if gate_open else "closed",
        "market_open": market_open_now(),
        "paper_account": paper,
        "last_evening_run": str(state.get("last_evening_run_date", "none")),
        "last_morning_run": str(state.get("last_morning_run_date", "none")),
        "broker_open_orders": open_order_count,
        "saved_dry_run_orders": len(queued.get("queued_orders", [])),
        "pause_file": (ROOT / "config" / "pause.flag").exists(),
        "sell_everything": (ROOT / "config" / "sell_everything.flag").exists(),
        "borrowing_stop": bool(state.get("borrowing_stop_active", False)),
        "sleeves": sleeves,
    }


def collect_payload() -> dict:
    generated_at = iso_now()
    base = {
        "ok": False,
        "generated_at": generated_at,
        "market_open": market_open_now(),
        "starting_balance": STARTING_BALANCE,
        "account": {"equity": 0.0, "cash": 0.0, "buying_power": 0.0},
        "summary": {
            "realized_pnl": 0.0, "unrealized_pnl": 0.0,
            "pnl_vs_start": -STARTING_BALANCE, "daily_change": 0.0,
        },
        "positions": [],
        "open_orders": [],
        "trades": [],
        "daily_pnl": [],
        "portfolio_history": [],
        "tracked_positions": [],
        "bot": bot_status_payload(0),
        "warnings": [],
        "error": None,
    }
    try:
        client = lb.client()
        account = client.get_account()
        orders = client.get_orders(GetOrdersRequest(status=QueryOrderStatus.ALL, limit=500))
        legacy = legacy_keys()
        orders = [
            order for order in orders
            if str(order.id) not in legacy
            and str(getattr(order, "client_order_id", "") or "") not in legacy
        ]
        positions = client.get_all_positions()

        equity = float(account.equity)
        cash = float(account.cash)
        buying_power = float(account.buying_power)

        order_rows = [order_row(order, "alpaca_fill") for order in orders]
        trade_rows = order_rows + log_rows()
        realized_by_order, realized_by_date = fifo_realized(trade_rows)
        for row in trade_rows:
            if row["id"] in realized_by_order:
                row["realized_pnl"] = realized_by_order[row["id"]]
        trade_rows.sort(key=lambda row: (row["date"], row["ticker"], row["id"]))

        quotes, warnings = latest_prices(positions)
        position_rows = []
        unrealized_total = 0.0
        for position in positions:
            symbol = str(position.symbol)
            qty = float(position.qty)
            avg = float(getattr(position, "avg_entry_price", 0) or 0)
            quote = quotes.get(symbol, {"bid": 0.0, "last": 0.0, "price": 0.0})
            price = quote["price"] or float(getattr(position, "current_price", 0) or 0)
            pnl = qty * (price - avg)
            unrealized_total += pnl
            position_rows.append(
                {
                    "symbol": symbol,
                    "qty": int(qty),
                    "avg_entry_price": round(avg, 4),
                    "bid": round(quote["bid"], 4),
                    "last": round(quote["last"], 4),
                    "price": round(price, 4),
                    "unrealized_pnl": round(pnl, 2),
                }
            )
        position_rows.sort(key=lambda row: row["symbol"])

        open_rows = [
            row for row in order_rows
            if row["status"].lower() in OPEN_STATUSES
        ]
        tracked = load_json(ROOT / "config" / "state.json").get("holdings", {})
        tracked_rows = [
            {"ticker": ticker, "qty": int(item.get("qty", 0))}
            for ticker, item in sorted(tracked.items())
        ]
        realized_total = sum(realized_by_order.values())
        history = portfolio_history(client, equity)
        try:
            PORTFOLIO_HISTORY.write_text(
                json.dumps(history, indent=2) + "\n", encoding="utf-8"
            )
        except Exception:
            pass
        baseline_date, baseline_equity = previous_session_close(client)
        daily_change = (
            round(equity - float(baseline_equity), 2)
            if baseline_equity is not None else 0.0
        )
        if baseline_equity is None:
            warnings.append("daily change baseline unavailable")

        base.update(
            {
                "ok": True,
                "account": {
                    "equity": round(equity, 2),
                    "cash": round(cash, 2),
                    "buying_power": round(buying_power, 2),
                },
                "summary": {
                    "realized_pnl": round(realized_total, 2),
                    "unrealized_pnl": round(unrealized_total, 2),
                    "pnl_vs_start": round(equity - STARTING_BALANCE, 2),
                    "daily_change": daily_change,
                    "daily_baseline_date": baseline_date,
                    "daily_baseline_equity": (
                        round(float(baseline_equity), 2)
                        if baseline_equity is not None else None
                    ),
                },
                "positions": position_rows,
                "open_orders": open_rows,
                "trades": trade_rows,
                "daily_pnl": [
                    {"date": date, "pnl": round(value, 2)}
                    for date, value in sorted(realized_by_date.items())
                ],
                "portfolio_history": history,
                "tracked_positions": tracked_rows,
                "bot": bot_status_payload(len(open_rows)),
                "warnings": warnings,
            }
        )
        return base
    except Exception as exc:
        base["error"] = {"type": type(exc).__name__, "message": str(exc)[:300]}
        return base


class Handler(BaseHTTPRequestHandler):
    server_version = "LivePnL/1.0"

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        payload = collect_payload()
        self._send(200 if payload["ok"] else 200, payload)

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._send(200, {"ok": True, "generated_at": iso_now()})

    def do_POST(self) -> None:  # noqa: N802
        self._send(
            405,
            {
                "ok": False,
                "generated_at": iso_now(),
                "error": {"type": "MethodNotAllowed", "message": "GET only"},
            },
        )


def main() -> None:
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Read-only P&L service: http://{HOST}:{PORT}/api (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
