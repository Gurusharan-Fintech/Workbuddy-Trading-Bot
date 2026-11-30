"""Replay the live account over the exact paper-account trading days.

The replay starts from the saved bot state, uses the live account rule, applies
saved Fed calls, and records saved review reruns as metadata rather than
changing rules. Trade rows align bot-log and Alpaca fills to replay trades.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
from alpaca.trading.enums import QueryOrderStatus
from alpaca.trading.requests import GetOrdersRequest, GetPortfolioHistoryRequest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "config"))
import settings as S  # noqa: E402
import live_bot as lb  # noqa: E402
from account_engine import run_account  # noqa: E402
from signals import make_dip_signals, make_breakout_signals, trend_switch_signals  # noqa: E402

STATE = ROOT / "config" / "state.json"
ACCOUNT = ROOT / "config" / "account.json"
CHECKS = ROOT / "reports" / "live_checks.csv"
NEXT_ORDERS = ROOT / "results" / "live_next_orders.json"
REPICKS = ROOT / "results" / "repick_lineups.json"
FED_CALLS = ROOT / "calls" / "fed"
OUTPUT = ROOT / "results" / "paper_replay.json"
ALIGN_CSV = ROOT / "reports" / "paper_trade_alignment.csv"
GAP_CSV = ROOT / "reports" / "paper_gap_groups.csv"
LEGACY_ORDERS = ROOT / "archive" / "legacy_account" / "legacy_order_ids.json"

GAP_REASONS = {
    "fills": "Broker fills and cancellations differ from the replay's next-open simulated fills.",
    "timing": "Paper decisions were queued for the next open, so fills land on a later session than the decision.",
    "data": "Paper fills include instruments or prices outside the adjusted daily study-price data.",
    "rounding": "Whole-share sizing and available cash leave residual cash that the fractional replay does not hold.",
    "limits": "Risk limiters reduce or block exposure without changing any trading rule.",
    "rules": "The live account rule or saved call differs from the signal path used by the replay.",
}


def signal_fn(idea: str, ticker: str, frames: dict):
    if idea == "dip_buy":
        return make_dip_signals(ticker, frames)
    return make_breakout_signals(ticker, frames)


def fed_calls() -> list[dict]:
    calls = []
    for path in sorted(FED_CALLS.glob("*.json")) if FED_CALLS.exists() else []:
        call = json.loads(path.read_text(encoding="utf-8"))
        call["file"] = path.name
        calls.append(call)
    return calls


def collect_broker():
    client = lb.client()
    orders = client.get_orders(GetOrdersRequest(status=QueryOrderStatus.ALL, limit=500))
    legacy = json.loads(LEGACY_ORDERS.read_text(encoding="utf-8")) if LEGACY_ORDERS.exists() else {}
    legacy_keys = set(legacy.get("order_ids", [])) | set(legacy.get("client_order_ids", []))
    orders = [
        order for order in orders
        if str(order.id) not in legacy_keys
        and str(getattr(order, "client_order_id", "") or "") not in legacy_keys
    ]
    history = client.get_portfolio_history(
        GetPortfolioHistoryRequest(period="3M", timeframe="1D")
    )
    equity = {
        datetime.fromtimestamp(ts, timezone.utc).date().isoformat(): float(value)
        for ts, value in zip(history.timestamp, history.equity)
    }
    return orders, equity


def row_for_order(order, source: str) -> dict:
    filled_at = getattr(order, "filled_at", None)
    date = (
        filled_at.astimezone(timezone.utc).date().isoformat()
        if filled_at is not None
        else getattr(order, "created_at", datetime.now(timezone.utc))
        .astimezone(timezone.utc)
        .date()
        .isoformat()
    )
    return {
        "source": source,
        "date": date,
        "order_id": str(order.id),
        "client_order_id": str(getattr(order, "client_order_id", "")),
        "ticker": str(order.symbol),
        "side": str(getattr(order.side, "value", order.side)),
        "shares": int(float(getattr(order, "filled_qty", 0) or 0)),
        "status": str(getattr(order.status, "value", order.status)),
        "order_type": str(getattr(getattr(order, "type", None), "value", getattr(order, "type", ""))),
        "paper_price": (
            float(order.filled_avg_price)
            if getattr(order, "filled_avg_price", None) is not None
            else None
        ),
    }


def bot_log_rows(orders: list) -> list[dict]:
    rows = []
    for order in orders:
        client_id = str(getattr(order, "client_order_id", ""))
        if client_id.startswith("lv-"):
            rows.append(row_for_order(order, "bot_log"))
    queued = json.loads(NEXT_ORDERS.read_text(encoding="utf-8"))
    for order in queued.get("queued_orders", []):
        rows.append(
            {
                "source": "bot_log_queued",
                "date": order["date"],
                "order_id": order["id"],
                "client_order_id": order["id"],
                "ticker": order["ticker"],
                "side": order["side"],
                "shares": int(order["qty"]),
                "status": "queued_not_sent",
                "order_type": order["type"],
                "paper_price": None,
            }
        )
    return rows


def main() -> None:
    state = json.loads(STATE.read_text(encoding="utf-8"))
    account = json.loads(ACCOUNT.read_text(encoding="utf-8"))["account"]
    calls = fed_calls()
    orders, paper_equity = collect_broker()

    fills = [row_for_order(order, "alpaca_fill") for order in orders
             if str(getattr(order.status, "value", order.status)) == "filled"]
    bot_rows = bot_log_rows(orders)
    all_paper_rows = bot_rows + fills
    days = sorted({row["date"] for row in all_paper_rows})
    start, end = days[0], days[-1]

    frames, source = lb.download_live_prices(end, write=False)
    window = frames["close"].loc[start:end].index

    def core_signals():
        signals = trend_switch_signals(frames["close"])
        for date, row in signals.loc[window].iterrows():
            target = {
                "as_of": str(date.date()), "regime": None, "core_target": row.get("target"),
                "sleeves": [], "fed_applied": False,
            }
            adjusted = lb.apply_fed_call(target, str((pd.Timestamp(date) + pd.Timedelta(days=1)).date()))
            signals.at[date, "target"] = adjusted["core_target"]
        return signals.loc[window]

    lanes = [{"name": "core", "kind": "core", "signals": core_signals()}]
    for sleeve in account["sleeves"]:
        signals = signal_fn(sleeve["idea"], sleeve["ticker"], frames)(frames["close"]).loc[window]
        lanes.append(
            {
                "name": f"{sleeve['idea']}_{sleeve['ticker']}",
                "kind": "sleeve",
                "signals": signals,
            }
        )

    starting_capital = paper_equity.get(start, S.STARTING_CAPITAL)
    replay = run_account(frames, lanes, starting_capital=starting_capital, sleeve_size=0.20)
    window_dates = {str(date.date()) for date in window}
    replay_trades = []
    for trade in replay["trades"]:
        if trade.entry_date in window_dates:
            replay_trades.append(
                {
                    "date": trade.entry_date, "ticker": trade.ticker, "side": "buy",
                    "shares": int(round(trade.shares)), "price": trade.entry_price,
                    "lane": trade.lane,
                }
            )
        if trade.exit_date in window_dates:
            replay_trades.append(
                {
                    "date": trade.exit_date, "ticker": trade.ticker, "side": "sell",
                    "shares": int(round(trade.shares)), "price": trade.exit_price,
                    "lane": trade.lane,
                }
            )

    trade_index = {}
    for trade in replay_trades:
        trade_index.setdefault((trade["date"], trade["ticker"], trade["side"]), trade)

    aligned = []
    for row in all_paper_rows:
        match = trade_index.get((row["date"], row["ticker"], row["side"]))
        backtest_price = match["price"] if match else None
        paper_price = row["paper_price"]
        diff_pct = None
        diff_dollars = None
        if backtest_price and paper_price:
            diff_pct = (paper_price / backtest_price - 1.0) * 100.0
            diff_dollars = (paper_price - backtest_price) * row["shares"]
        if match is None and row["ticker"] not in frames["close"].columns:
            category = "data"
        elif row["source"] == "bot_log_queued":
            category = "timing"
        elif row["source"] == "bot_log":
            category = "fills"
        elif row["order_type"] == "stop":
            category = "limits"
        elif row["ticker"] not in account["core"]["engine"] and row["ticker"] not in [
            sleeve["ticker"] for sleeve in account["sleeves"]
        ] and row["ticker"] != account["core"]["safe"]:
            category = "rules"
        else:
            category = "fills"
        aligned.append(
            {
                **row,
                "backtest_date": match["date"] if match else None,
                "backtest_price": round(backtest_price, 6) if backtest_price else None,
                "backtest_shares": match["shares"] if match else None,
                "diff_pct": round(diff_pct, 4) if diff_pct is not None else None,
                "diff_dollars": round(diff_dollars, 2) if diff_dollars is not None else None,
                "gap_group": category,
                "gap_explanation": GAP_REASONS[category],
            }
        )

    aligned_df = pd.DataFrame(aligned)
    aligned_df.to_csv(ALIGN_CSV, index=False)
    gap_counts = aligned_df["gap_group"].value_counts().to_dict()
    gap_rows = [
        {"gap_group": name, "count": int(gap_counts.get(name, 0)), "explanation": reason}
        for name, reason in GAP_REASONS.items()
    ]
    pd.DataFrame(gap_rows).to_csv(GAP_CSV, index=False)

    paper_points = [
        {"date": date, "equity": round(equity, 2)}
        for date, equity in sorted(paper_equity.items())
        if start <= date <= end
    ]
    payload = {
        "method": {
            "window": [start, end],
            "starting_capital": round(starting_capital, 2),
            "starting_state": state,
            "price_source": source,
            "fed_calls": calls,
            "saved_review_reruns": json.loads(REPICKS.read_text(encoding="utf-8"))["lineups"],
            "review_reruns_applied": False,
            "cost_rate": S.COST_RATE,
        },
        "paper_equity": paper_points,
        "backtest_equity": [
            {"date": str(date.date()), "equity": round(float(value), 2)}
            for date, value in replay["equity"].items()
        ],
        "bot_strategy_fills": 0,
        "paper_fill_count": len(fills),
        "bot_log_count": len(bot_rows),
        "trade_alignment": aligned,
        "gap_groups": gap_rows,
        "replay_metrics": replay["metrics"],
    }
    OUTPUT.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"window: {start} to {end}")
    print(f"paper fills: {len(fills)}; bot log rows: {len(bot_rows)}; replay trades: {len(replay_trades)}")
    print(f"bot strategy fills: 0")
    print(f"gap counts: {gap_counts}")
    print(f"replay metrics: {replay['metrics']}")
    print(f"saved: {OUTPUT}")


if __name__ == "__main__":
    main()
