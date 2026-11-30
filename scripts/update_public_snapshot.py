"""Write a sanitized, read-only paper-account snapshot for the public dashboard.

This script only reads from the Alpaca paper API. It never places, cancels,
replaces, or modifies an order or position. It writes only docs/live_data.json.
Credentials are read from environment variables supplied by GitHub Actions
Secrets. They are never written to the repository or the browser.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from alpaca.trading.client import TradingClient
from alpaca.trading.enums import QueryOrderStatus
from alpaca.trading.requests import GetOrdersRequest, GetPortfolioHistoryRequest

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs" / "live_data.json"
STARTING_BALANCE = 100_000.0


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def value(obj, name, default=0.0):
    return float(getattr(obj, name, default) or default)


def enum_name(obj) -> str:
    return str(getattr(obj, "value", obj) or "")


def empty_payload(status: str, detail: str) -> dict:
    return {
        "ok": False,
        "status": status,
        "detail": detail,
        "generated_at": iso_now(),
        "paper": True,
        "starting_balance": STARTING_BALANCE,
        "account": {"equity": STARTING_BALANCE, "cash": 0.0, "buying_power": 0.0},
        "summary": {"pnl_vs_start": 0.0, "daily_change": 0.0},
        "positions": [],
        "open_orders": [],
        "recent_orders": [],
        "portfolio_history": [],
    }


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
        equity = value(account, "equity")

        positions = []
        for p in client.get_all_positions():
            positions.append(
                {
                    "symbol": p.symbol,
                    "qty": int(p.qty),
                    "avg_entry_price": value(p, "avg_entry_price"),
                    "current_price": value(p, "current_price"),
                    "market_value": value(p, "market_value"),
                    "unrealized_pl": value(p, "unrealized_pl"),
                    "unrealized_plpc": value(p, "unrealized_plpc"),
                }
            )

        def order_rows(status: QueryOrderStatus, limit: int) -> list[dict]:
            orders = client.get_orders(
                filter=GetOrdersRequest(status=status, limit=limit)
            )
            rows = []
            for o in orders:
                rows.append(
                    {
                        "symbol": o.symbol,
                        "side": enum_name(o.side),
                        "qty": int(o.qty or 0),
                        "filled_qty": int(o.filled_qty or 0),
                        "filled_avg_price": None
                        if o.filled_avg_price is None
                        else float(o.filled_avg_price),
                        "type": enum_name(o.type),
                        "status": enum_name(o.status),
                        "created_at": str(o.created_at) if o.created_at else "",
                        "filled_at": str(o.filled_at) if o.filled_at else "",
                    }
                )
            return rows

        open_orders = order_rows(QueryOrderStatus.OPEN, 100)
        recent_orders = order_rows(QueryOrderStatus.CLOSED, 40)

        history = client.get_portfolio_history(
            GetPortfolioHistoryRequest(period="1M", timeframe="1D")
        )
        series = []
        for timestamp, point in zip(history.timestamp, history.equity):
            if not point or float(point) <= 0:
                continue
            dt = datetime.fromtimestamp(timestamp, timezone.utc).date().isoformat()
            series.append({"date": dt, "value": round(float(point), 2)})

        daily_change = 0.0
        if len(series) >= 2:
            daily_change = round(series[-1]["value"] - series[-2]["value"], 2)

        return {
            "ok": True,
            "status": "live paper account",
            "detail": "Read-only snapshot. Refreshed by GitHub Actions.",
            "generated_at": iso_now(),
            "paper": True,
            "starting_balance": STARTING_BALANCE,
            "account": {
                "equity": round(equity, 2),
                "cash": round(value(account, "cash"), 2),
                "buying_power": round(value(account, "buying_power"), 2),
            },
            "summary": {
                "pnl_vs_start": round(equity - STARTING_BALANCE, 2),
                "daily_change": daily_change,
            },
            "positions": positions,
            "open_orders": open_orders,
            "recent_orders": recent_orders,
            "portfolio_history": series,
        }
    except Exception as exc:
        return empty_payload(
            "snapshot error",
            f"{type(exc).__name__}: {str(exc)[:240]}",
        )


def main() -> None:
    payload = build_payload()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUTPUT}; status={payload['status']}; ok={payload['ok']}")


if __name__ == "__main__":
    main()
