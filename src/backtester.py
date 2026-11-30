"""Backtest engine: close-decision, next-open fill, 0.05% per side.

Rules come from config/signals.py only. The engine supports fractional position
sizing and broker-style stop / take-profit levels evaluated on each bar's OHLC.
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
from signals import trend_switch_signals  # noqa: E402


class LookAheadError(RuntimeError):
    """Raised when a signal changes after future bars are hidden."""


@dataclass
class Trade:
    ticker: str
    entry_date: str
    exit_date: str
    entry_price: float
    exit_price: float
    gross_return: float
    net_return: float
    exit_reason: str


def _same(left, right) -> bool:
    if left is None or right is None:
        return left is right
    try:
        if pd.isna(left) and pd.isna(right):
            return True
    except (TypeError, ValueError):
        pass
    try:
        return bool(left == right)
    except Exception:
        return False


def look_ahead_guard(
    signal_fn,
    prices: pd.DataFrame,
    sample_dates: list,
    columns: list[str] | None = None,
) -> dict:
    """Recompute signals with data cut at each sampled date and compare.

    Any changed signal (or a computation that cannot run without future bars)
    aborts with LookAheadError.
    """
    full = signal_fn(prices, as_of=None)
    for date in sample_dates:
        date = pd.Timestamp(date)
        try:
            cut = signal_fn(prices, as_of=date)
            if date not in full.index or date not in cut.index:
                raise LookAheadError(f"date {date.date()} missing from signal output")
            before = full.loc[date]
            after = cut.loc[date]
            compare = columns or [c for c in full.columns if c in cut.columns]
            differences = {
                column: (before.get(column), after.get(column))
                for column in compare
                if not _same(before.get(column), after.get(column))
            }
            if differences:
                raise LookAheadError(
                    f"look-ahead at {date.date()}: {differences}"
                )
        except LookAheadError:
            raise
        except Exception as exc:
            raise LookAheadError(
                f"signal failed when data was cut at {date.date()}: {exc}"
            ) from exc
    return {"dates_checked": len(sample_dates), "signals_changed": 0}


def run_backtest(
    opens: pd.DataFrame,
    closes: pd.DataFrame,
    highs: pd.DataFrame,
    lows: pd.DataFrame,
    signals: pd.DataFrame,
    starting_capital: float | None = None,
    cost_rate: float | None = None,
) -> dict:
    """Decide at bar close, fill at the next bar open, charge both sides.

    ``signals`` must be indexed by the same dates as the price frames and carry
    target, size, stop_loss and take_profit columns.
    """
    capital = S.STARTING_CAPITAL if starting_capital is None else starting_capital
    cost = S.COST_RATE if cost_rate is None else cost_rate
    index = closes.index
    equity = pd.Series(index=index, dtype=float)
    holding = pd.Series(index=index, dtype=bool)
    cash = float(capital)
    position: dict | None = None
    trades: list[Trade] = []
    pending: dict | None = None
    last_close_equity = float(capital)

    def sell(price: float, date: str, reason: str) -> None:
        nonlocal cash, position
        shares = position["shares"]
        proceeds = shares * price
        cash += proceeds - proceeds * cost
        entry = position["entry_price"]
        trades.append(
            Trade(
                ticker=position["ticker"],
                entry_date=position["entry_date"],
                exit_date=date,
                entry_price=entry,
                exit_price=price,
                gross_return=price / entry - 1.0,
                net_return=(price * (1 - cost)) / (entry * (1 + cost)) - 1.0,
                exit_reason=reason,
            )
        )
        position = None

    def buy(ticker: str, price: float, date: str, size: float, stop, take, budget: float) -> None:
        nonlocal cash, position
        notional = budget * size
        if notional <= 0 or price <= 0:
            return
        shares = notional / price
        cash -= notional + notional * cost
        position = {
            "ticker": ticker,
            "shares": shares,
            "entry_price": price,
            "entry_date": date,
            "stop": price * (1 - stop) if stop is not None else None,
            "take": price * (1 + take) if take is not None else None,
        }

    for i, date in enumerate(index):
        label = str(date.date()) if hasattr(date, "date") else str(date)

        if pending is not None and i > 0:
            target = pending["target"]
            current = position["ticker"] if position else None
            if target != current:
                if position is not None:
                    sell(float(opens.iloc[i][current]), label, "signal")
                if target in opens.columns and np.isfinite(opens.iloc[i][target]):
                    buy(
                        target,
                        float(opens.iloc[i][target]),
                        label,
                        pending["size"],
                        pending["stop_loss"],
                        pending["take_profit"],
                        last_close_equity,
                    )
            pending = None

        if position is not None:
            ticker = position["ticker"]
            bar_open = float(opens.iloc[i][ticker])
            bar_high = float(highs.iloc[i][ticker])
            bar_low = float(lows.iloc[i][ticker])
            stop, take = position["stop"], position["take"]
            exit_price, reason = None, None
            if stop is not None and bar_open <= stop:
                exit_price, reason = bar_open, "stop_gap"
            elif stop is not None and bar_low <= stop:
                exit_price, reason = stop, "stop"
            elif take is not None and bar_open >= take:
                exit_price, reason = bar_open, "take_gap"
            elif take is not None and bar_high >= take:
                exit_price, reason = take, "take"
            if exit_price is not None:
                sell(exit_price, label, reason)

        mark = cash + (
            position["shares"] * float(closes.iloc[i][position["ticker"]])
            if position is not None
            else 0.0
        )
        equity.iloc[i] = mark
        holding.iloc[i] = position is not None
        last_close_equity = mark

        if date in signals.index:
            row = signals.loc[date]
            size = row.get("size")
            stop = row.get("stop_loss")
            take = row.get("take_profit")
            pending = {
                "target": row.get("target"),
                "size": 1.0 if size is None or pd.isna(size) else float(size),
                "stop_loss": None if stop is None or pd.isna(stop) else float(stop),
                "take_profit": None if take is None or pd.isna(take) else float(take),
            }

    return {
        "equity": equity,
        "holding": holding,
        "trades": trades,
        "final_equity": last_close_equity,
    }


def mean_trade(trades: list[Trade]) -> float | None:
    if not trades:
        return None
    return float(np.mean([trade.net_return for trade in trades]))


def default_signal_fn(prices: pd.DataFrame, as_of: str | None = None) -> pd.DataFrame:
    """Canonical rule set the backtester and live bot both consume."""
    return trend_switch_signals(prices, as_of=as_of)
