"""Combined account engine: a fully invested core plus margin sleeve lanes.

All rules come from config/signals.py. Decisions happen at bar close and fill
at the next bar open. Every buy and sell pays 0.05% of traded value. Sleeve
positions may push cash negative, which is the borrowed (margin) amount.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "config"))
import settings as S  # noqa: E402


@dataclass
class AccountTrade:
    lane: str
    ticker: str
    entry_date: str
    exit_date: str
    entry_price: float
    exit_price: float
    shares: float
    net_return: float
    exit_reason: str


def volatile_days(
    closes: pd.DataFrame, window: int = 20,
    start: str = S.TRAIN_START, end: str = S.TRAIN_END,
) -> pd.Series:
    """SPY rolling volatility above the training median marks volatile days."""
    market = closes[S.MARKET_TICKER]
    volatility = market.pct_change().rolling(window, min_periods=window).std()
    median = volatility.loc[start:end].median()
    return volatility > median


def account_metrics(equity: pd.Series, trades: list[AccountTrade], starting_capital: float) -> dict:
    final = float(equity.iloc[-1])
    drawdown = float((equity / equity.cummax() - 1.0).min())
    total_return = final / starting_capital - 1.0
    wins = sum(trade.net_return for trade in trades if trade.net_return > 0)
    losses = sum(trade.net_return for trade in trades if trade.net_return < 0)
    return {
        "final_equity": round(final, 2),
        "total_return": round(total_return, 6),
        "max_drawdown": round(drawdown, 6),
        "return_per_drawdown": (
            round(total_return / abs(drawdown), 4) if drawdown < 0 else None
        ),
        "trades": len(trades),
        "profit_factor": round(wins / abs(losses), 4) if losses < 0 else None,
    }


def run_account(
    frames: dict[str, pd.DataFrame],
    lanes: list[dict],
    starting_capital: float | None = None,
    cost_rate: float | None = None,
    sleeve_size: float = 0.20,
    volatile_sleeve_size: float | None = None,
    volatile: pd.Series | None = None,
) -> dict:
    """Run core and sleeve lanes together against one shared cash pool.

    Each lane supplies ``signals`` from config/signals.py and a ``kind`` of
    core or sleeve. Sleeve entry size comes from this function, not from the
    signal, so the size check can halve it on volatile days.
    """
    capital = S.STARTING_CAPITAL if starting_capital is None else starting_capital
    cost = S.COST_RATE if cost_rate is None else cost_rate
    opens_all, highs_all, lows_all, closes_all = (
        frames["open"], frames["high"], frames["low"], frames["close"]
    )
    index = lanes[0]["signals"].index
    for lane in lanes[1:]:
        index = index.intersection(lane["signals"].index)
    opens, highs, lows, closes = (
        opens_all.loc[index], highs_all.loc[index], lows_all.loc[index], closes_all.loc[index]
    )
    cash = float(capital)
    last_equity = float(capital)
    states = {lane["name"]: {"position": None, "pending": None} for lane in lanes}
    equity = pd.Series(index=index, dtype=float)
    borrowed = pd.Series(index=index, dtype=float)
    holdings = {lane["name"]: [] for lane in lanes}
    trades: list[AccountTrade] = []

    def sell(lane_name: str, state: dict, price: float, date: str, reason: str) -> None:
        nonlocal cash
        position = state["position"]
        proceeds = position["shares"] * price
        cash_add = proceeds - proceeds * cost
        cash += cash_add
        trades.append(
            AccountTrade(
                lane=lane_name,
                ticker=position["ticker"],
                entry_date=position["entry_date"],
                exit_date=date,
                entry_price=position["entry_price"],
                exit_price=price,
                shares=position["shares"],
                net_return=(price * (1 - cost)) / (position["entry_price"] * (1 + cost)) - 1.0,
                exit_reason=reason,
            )
        )
        state["position"] = None

    for i, date in enumerate(index):
        label = str(date.date()) if hasattr(date, "date") else str(date)

        for lane in lanes:
            state = states[lane["name"]]
            pending = state["pending"]
            if pending is None:
                continue
            target = pending["target"]
            current = state["position"]["ticker"] if state["position"] else None
            if target != current:
                if state["position"] is not None:
                    sell(
                        lane["name"], state,
                        float(opens.iloc[i][current]), label, "signal",
                    )
                if target in opens.columns and np.isfinite(opens.iloc[i][target]):
                    price = float(opens.iloc[i][target])
                    notional = last_equity * pending["size"]
                    if notional > 0 and price > 0:
                        shares = notional / price
                        cash -= notional + notional * cost
                        stop = pending["stop_loss"]
                        state["position"] = {
                            "ticker": target,
                            "shares": shares,
                            "entry_price": price,
                            "entry_date": label,
                            "stop": price * (1 - stop) if stop is not None else None,
                        }
            state["pending"] = None

        for lane in lanes:
            if lane["kind"] != "sleeve":
                continue
            state = states[lane["name"]]
            position = state["position"]
            if position is None or position["stop"] is None:
                continue
            ticker = position["ticker"]
            bar_open = float(opens.iloc[i][ticker])
            bar_low = float(lows.iloc[i][ticker])
            if bar_open <= position["stop"]:
                sell(lane["name"], state, bar_open, label, "stop_gap")
            elif bar_low <= position["stop"]:
                sell(lane["name"], state, position["stop"], label, "stop")

        total = cash
        for lane in lanes:
            position = states[lane["name"]]["position"]
            if position is not None:
                total += position["shares"] * float(closes.iloc[i][position["ticker"]])
            holdings[lane["name"]].append(position["ticker"] if position else None)
        equity.iloc[i] = total
        borrowed.iloc[i] = max(0.0, -cash)
        last_equity = total

        for lane in lanes:
            if date not in lane["signals"].index:
                continue
            row = lane["signals"].loc[date]
            if lane["kind"] == "core":
                size = 1.0
            elif volatile_sleeve_size is not None and volatile is not None and bool(volatile.get(date, False)):
                size = volatile_sleeve_size
            else:
                size = sleeve_size
            stop = row.get("stop_loss")
            states[lane["name"]]["pending"] = {
                "target": row.get("target"),
                "size": size,
                "stop_loss": None if stop is None or pd.isna(stop) else float(stop),
            }

    return {
        "equity": equity,
        "borrowed": borrowed,
        "holdings": pd.DataFrame(holdings, index=index),
        "trades": trades,
        "final_equity": float(last_equity),
        "metrics": account_metrics(equity, trades, capital),
    }
