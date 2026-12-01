"""Write a sanitized, read-only paper-account snapshot for the public dashboard.

This script only reads from the Alpaca paper API. It never places, cancels,
replaces, or modifies an order or position. It writes only docs/live_data.json.
Credentials are read from environment variables supplied by GitHub Actions
Secrets. They are never written to the repository, logs, or browser.
"""

from __future__ import annotations

import json
import os
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from alpaca.trading.client import TradingClient
from alpaca.trading.enums import QueryOrderStatus
from alpaca.trading.requests import GetOrdersRequest, GetPortfolioHistoryRequest

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs" / "live_data.json"
STARTING_BALANCE = 100_000.0
OPEN_STATUSES = {"new", "accepted", "pending_new", "partially_filled"}


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def iso_date(value: Any) -> str:
    if value is None:
        return ""
    return str(value)[:10]


def enum_name(value: Any) -> str:
    return str(getattr(value, "value", value) or "")


def as_float(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def empty_payload(status: str, detail: str) -> dict:
    return {
        "ok": False,
        "generated_at": iso_now(),
        "market_open": False,
        "starting_balance": STARTING_BALANCE,
        "account": {"equity": STARTING_BALANCE, "cash": 0.0, "buying_power": 0.0},
        "summary": {
            "realized_pnl": 0.0,
            "unrealized_pnl": 0.0,
            "pnl_vs_start": 0.0,
            "daily_change": 0.0,
        },
        "positions": [],
        "open_orders": [],
        "trades": [],
        "daily_pnl": [],
        "portfolio_history": [],
        "tracked_positions": [],
        "warnings": [detail],
        "error": {"status": status, "message": detail},
    }


def order_row(order: Any) -> dict:
    side = enum_name(order.side)
    status = enum_name(order.status)
    filled_qty = as_float(order.filled_qty)
    fill_price = as_float(order.filled_avg_price)
    return {
        "id": str(order.id),
        "client_order_id": str(getattr(order, "client_order_id", "") or ""),
        "date": iso_date(getattr(order, "filled_at", None) or getattr(order, "created_at", None)),
        "ticker": str(order.symbol),
        "side": side,
        "shares": int(filled_qty or as_float(order.qty)),
        "price": round(fill_price, 4) if fill_price else None,
        "source": "alpaca_fill" if status == "filled" else "alpaca_order",
        "status": status,
        "realized_pnl": None,
    }


def fifo_realized(rows: list[dict]) -> tuple[dict[str, float], dict[str, float]]:
    """Compute realized P&L from filled sells against earlier filled buys."""
    lots: dict[str, deque[list[float]]] = defaultdict(deque)
    by_order: dict[str, float] = {}
    by_date: dict[str, float] = defaultdict(float)
    for row in sorted(rows, key=lambda item: (item["date"], item["id"])):
        if row["status"] != "filled" or not row["price"]:
            continue
        ticker = row["ticker"]
        qty = float(row["shares"])
        price = float(row["price"])
        if row["side"] == "buy":
            lots[ticker].append([qty, price])
            continue
        if row["side"] != "sell":
            continue
        remaining = qty
        pnl = 0.0
        while remaining > 0 and lots[ticker]:
            lot_qty, lot_price = lots[ticker][0]
            used = min(lot_qty, remaining)
            pnl += used * (price - lot_price)
            lots[ticker][0][0] -= used
            remaining -= used
            if lots[ticker][0][0] <= 1e-9:
                lots[ticker].popleft()
        by_order[row["id"]] = round(pnl, 2)
        by_date[row["date"]] += pnl
    return by_order, by_date


def portfolio_history(client: TradingClient, equity: float) -> list[dict]:
    try:
        history = client.get_portfolio_history(
            GetPortfolioHistoryRequest(period="all", timeframe="1D")
        )
        rows = []
        for timestamp, point in zip(history.timestamp, history.equity):
            value = float(point)
            if value <= 0:
                continue
            date = datetime.fromtimestamp(float(timestamp), timezone.utc).date().isoformat()
            rows.append({"date": date, "value": round(value, 2)})
    except Exception:
        rows = []
    if not rows:
        today = datetime.now(timezone.utc).date().isoformat()
        return [{"date": today, "value": round(equity, 2)}]
    rows.sort(key=lambda row: row["date"])
    rows[-1]["value"] = round(equity, 2)
    if rows[0]["value"] != STARTING_BALANCE:
        rows.insert(0, {"date": "2026-11-18", "value": STARTING_BALANCE})
    return rows


def previous_session_close(client: TradingClient) -> tuple[str | None, float | None]:
    """Read the latest completed New York session close from 15-minute history."""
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


def build_payload() -> dict:
    api_key = os.environ.get("ALPACA_API_KEY", "").strip()
    secret_key = os.environ.get("ALPACA_SECRET_KEY", "").strip()
    if not api_key or not secret_key:
        return empty_payload(
            "awaiting secrets",
            "Add ALPACA_API_KEY and ALPACA_SECRET_KEY as GitHub Actions Secrets.",
        )

    try:
        client = TradingClient(api_key, secret_key, paper=True)
        account = client.get_account()
        equity = as_float(account.equity)
        cash = as_float(account.cash)
        buying_power = as_float(account.buying_power)

        positions_raw = client.get_all_positions()
        positions = []
        unrealized_total = 0.0
        for p in positions_raw:
            qty = as_float(p.qty)
            avg = as_float(p.avg_entry_price)
            price = as_float(p.current_price)
            pnl = qty * (price - avg)
            unrealized_total += pnl
            positions.append(
                {
                    "symbol": str(p.symbol),
                    "qty": int(qty),
                    "avg_entry_price": round(avg, 4),
                    "bid": round(price, 4),
                    "last": round(price, 4),
                    "price": round(price, 4),
                    "unrealized_pnl": round(pnl, 2),
                }
            )
        positions.sort(key=lambda row: row["symbol"])

        order_rows = []
        for order in client.get_orders(
            filter=GetOrdersRequest(status=QueryOrderStatus.ALL, limit=500)
        ):
            order_rows.append(order_row(order))
        order_rows.sort(key=lambda row: (row["date"], row["ticker"], row["id"]))
        realized_by_order, realized_by_date = fifo_realized(order_rows)
        for row in order_rows:
            if row["id"] in realized_by_order:
                row["realized_pnl"] = realized_by_order[row["id"]]

        open_orders = [row for row in order_rows if row["status"] in OPEN_STATUSES]
        daily_pnl = [
            {"date": date, "pnl": round(value, 2)}
            for date, value in sorted(realized_by_date.items())
        ]
        realized_total = round(sum(realized_by_order.values()), 2)
        history = portfolio_history(client, equity)
        baseline_date, baseline_equity = previous_session_close(client)
        daily_change = (
            round(equity - float(baseline_equity), 2)
            if baseline_equity is not None else 0.0
        )

        return {
            "ok": True,
            "generated_at": iso_now(),
            "market_open": False,
            "starting_balance": STARTING_BALANCE,
            "account": {
                "equity": round(equity, 2),
                "cash": round(cash, 2),
                "buying_power": round(buying_power, 2),
            },
            "summary": {
                "realized_pnl": realized_total,
                "unrealized_pnl": round(unrealized_total, 2),
                "pnl_vs_start": round(equity - STARTING_BALANCE, 2),
                "daily_change": daily_change,
                "daily_baseline_date": baseline_date,
                "daily_baseline_equity": (
                    round(float(baseline_equity), 2)
                    if baseline_equity is not None else None
                ),
            },
            "positions": positions,
            "open_orders": open_orders,
            "trades": order_rows,
            "daily_pnl": daily_pnl,
            "portfolio_history": history,
            "tracked_positions": [
                {"ticker": row["symbol"], "qty": row["qty"]} for row in positions
            ],
            "warnings": [],
            "error": None,
        }
    except Exception as exc:
        return empty_payload("snapshot error", f"{type(exc).__name__}: {str(exc)[:240]}")


def load_last_good() -> dict | None:
    if not OUTPUT.exists():
        return None
    try:
        data = json.loads(OUTPUT.read_text(encoding="utf-8"))
        return data if data.get("ok") else None
    except (OSError, ValueError):
        return None


def main() -> None:
    payload = build_payload()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)

    if not payload.get("ok"):
        last_good = load_last_good()
        if last_good is not None:
            detail = (payload.get("error") or {}).get("message", "snapshot unavailable")
            print(f"kept last good snapshot; {detail}")
            return
        print("no valid snapshot available; writing empty payload")

    OUTPUT.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUTPUT}; ok={payload['ok']}")


if __name__ == "__main__":
    main()
