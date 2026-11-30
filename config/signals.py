"""Shared signal rules. Both the backtester and the live bot read this file.

Every signal function accepts a wide close-price frame and an optional
``as_of`` date. Supplying ``as_of`` hides all later bars, which is what the
look-ahead guard uses to prove a rule is causal.

The selected core rule is stored in config/account.json. Until that file
exists, the switch falls back to the first candidate of each group in settings.
"""

from __future__ import annotations

import json
import sys
from functools import partial
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "config"))
import settings as S  # noqa: E402

SMA_WINDOW = 200
ACCOUNT_PATH = ROOT / "config" / "account.json"
SIGNAL_COLUMNS = ["target", "size", "stop_loss", "take_profit", "regime"]

# Saved core rule. account.json is authoritative when present; these constants
# keep the selected rule in this shared file as well.
CORE_ENGINE = "QQQ"
CORE_SAFE = "GLD"
CORE_RULE = {"indicator": "sma", "window": 200}

# Sleeve defaults. Both ideas risk the same slice of the account.
SLEEVE_SIZE = 0.10
DIP_RSI_PERIOD = 2
DIP_RSI_ENTRY = 10
DIP_EXIT_AVERAGE = 5
DIP_MAX_BARS = 10
DIP_STOP = 0.08
BREAKOUT_HIGH = 50
BREAKOUT_LOW_EXIT = 20
TREND_LINE = 200


def visible_prices(prices: pd.DataFrame, as_of: str | None = None) -> pd.DataFrame:
    """Return only the bars identifiable on or before ``as_of``."""
    if as_of is None:
        return prices
    return prices.loc[:as_of]


def empty_signals(index: pd.Index) -> pd.DataFrame:
    frame = pd.DataFrame(index=index, columns=SIGNAL_COLUMNS, dtype=object)
    frame["target"] = None
    frame["size"] = None
    frame["stop_loss"] = None
    frame["take_profit"] = None
    frame["regime"] = None
    return frame


def load_account() -> dict | None:
    if not ACCOUNT_PATH.exists():
        return None
    return json.loads(ACCOUNT_PATH.read_text(encoding="utf-8"))


def switch_signals(
    prices: pd.DataFrame,
    engine: str,
    safe: str,
    indicator: str = "sma",
    window: int = SMA_WINDOW,
    fast: int = 50,
    slow: int = 200,
    as_of: str | None = None,
) -> pd.DataFrame:
    """One causal switch rule, shared by the core strategy and all neighbors.

    ``indicator`` is one of sma, ema, or cross (SMA fast vs SMA slow). The
    regime always comes from settings.MARKET_TICKER.
    """
    visible = visible_prices(prices, as_of)
    signals = empty_signals(visible.index)
    market = S.MARKET_TICKER
    if market not in visible.columns:
        return signals

    close = visible[market]
    if indicator == "sma":
        line = close.rolling(window, min_periods=window).mean()
        ready = line.notna()
        above = close > line
    elif indicator == "ema":
        line = close.ewm(span=window, adjust=False).mean()
        ready = close.notna() & (pd.Series(range(len(close)), index=close.index) >= window - 1)
        above = close > line
    elif indicator == "cross":
        fast_line = close.rolling(fast, min_periods=fast).mean()
        slow_line = close.rolling(slow, min_periods=slow).mean()
        ready = fast_line.notna() & slow_line.notna()
        above = fast_line > slow_line
    else:
        raise ValueError(f"unknown indicator: {indicator}")

    signals.loc[ready & above, "regime"] = "risk_on"
    signals.loc[ready & ~above, "regime"] = "risk_off"
    signals.loc[ready & above, "target"] = engine
    signals.loc[ready & ~above, "target"] = safe
    signals.loc[ready, "size"] = 1.0
    return signals


def make_switch_signals(engine: str, safe: str, rule: dict):
    """Bind a rule dictionary to the shared switch implementation."""
    return partial(
        switch_signals,
        engine=engine,
        safe=safe,
        indicator=rule.get("indicator", "sma"),
        window=rule.get("window", SMA_WINDOW),
        fast=rule.get("fast", 50),
        slow=rule.get("slow", 200),
    )


def trend_switch_signals(prices: pd.DataFrame, as_of: str | None = None) -> pd.DataFrame:
    """Canonical core rule: engine above the line, safe asset below it."""
    account = load_account()
    engine = account["engine"] if account else CORE_ENGINE
    safe = account["safe"] if account else CORE_SAFE
    rule = account["rule"] if account else CORE_RULE
    fn = make_switch_signals(engine, safe, rule)
    return fn(prices, as_of=as_of)


def wilder_rsi(close: pd.Series, period: int = DIP_RSI_PERIOD) -> pd.Series:
    """Wilder RSI using only bars up to each point."""
    change = close.diff()
    gain = change.clip(lower=0)
    loss = -change.clip(upper=0)
    alpha = 1.0 / period
    average_gain = gain.ewm(alpha=alpha, adjust=False, min_periods=period).mean()
    average_loss = loss.ewm(alpha=alpha, adjust=False, min_periods=period).mean()
    relative = average_gain / average_loss.replace(0, np.nan)
    result = 100.0 - 100.0 / (1.0 + relative)
    return result.fillna(100.0).where(average_gain.notna())


def _stateful_sleeve(
    prices: pd.DataFrame,
    ticker: str,
    entry: pd.Series,
    exit_flag: pd.Series,
    ohlc: dict | None,
    stop_loss: float | None,
    max_bars: int | None,
    size: float,
) -> pd.DataFrame:
    """Turn causal entry/exit flags into next-open orders.

    The internal state also tracks a broker stop at the next bar's open, so a
    stopped-out position can be re-entered later. Nothing beyond the current
    bar is ever read.
    """
    signals = empty_signals(prices.index)
    opens = ohlc["open"][ticker].loc[:prices.index[-1]] if ohlc else None
    lows = ohlc["low"][ticker].loc[:prices.index[-1]] if ohlc else None
    active = False
    decision_bar = -1
    stop_price = None

    for position, date in enumerate(prices.index):
        if active and stop_price is not None and lows is not None and position > decision_bar:
            if lows.iloc[position] <= stop_price:
                active = False
                stop_price = None
        if active:
            timed_out = max_bars is not None and (position - decision_bar) >= max_bars
            if bool(exit_flag.iloc[position]) or timed_out:
                signals.loc[date, "target"] = None
                signals.loc[date, "regime"] = "sleeve_exit"
                active = False
                stop_price = None
        elif bool(entry.iloc[position]):
            signals.loc[date, "target"] = ticker
            signals.loc[date, "size"] = size
            signals.loc[date, "stop_loss"] = stop_loss
            signals.loc[date, "regime"] = "sleeve_entry"
            active = True
            decision_bar = position
            if stop_loss is not None and opens is not None and position + 1 < len(prices):
                stop_price = float(opens.iloc[position + 1]) * (1.0 - stop_loss)
            else:
                stop_price = None
    return signals


def dip_buy_signals(
    prices: pd.DataFrame,
    ticker: str,
    as_of: str | None = None,
    ohlc: dict | None = None,
    rsi_entry: int = DIP_RSI_ENTRY,
    exit_average: int = DIP_EXIT_AVERAGE,
    max_bars: int | None = DIP_MAX_BARS,
    stop_loss: float | None = DIP_STOP,
    size: float = SLEEVE_SIZE,
) -> pd.DataFrame:
    """RSI(2) under 10 above the 200-day line; exit above the 5-day average
    or after 10 sessions. An 8% broker stop is attached at entry."""
    visible = visible_prices(prices, as_of)
    if ticker not in visible.columns:
        return empty_signals(visible.index)
    close = visible[ticker]
    line = close.rolling(TREND_LINE, min_periods=TREND_LINE).mean()
    rsi = wilder_rsi(close)
    average = close.rolling(exit_average, min_periods=exit_average).mean()
    above_line = line.notna() & (close > line)
    entry = above_line & rsi.notna() & (rsi < rsi_entry)
    exit_flag = average.notna() & (close > average)
    return _stateful_sleeve(visible, ticker, entry, exit_flag, ohlc, stop_loss, max_bars, size)


def breakout_signals(
    prices: pd.DataFrame,
    ticker: str,
    as_of: str | None = None,
    ohlc: dict | None = None,
    high_window: int = BREAKOUT_HIGH,
    low_exit: int = BREAKOUT_LOW_EXIT,
    size: float = SLEEVE_SIZE,
) -> pd.DataFrame:
    """Buy the next open after a 50-day high above the 200-day line; exit on
    a 20-day low or a close back below the 200-day line."""
    visible = visible_prices(prices, as_of)
    if ticker not in visible.columns:
        return empty_signals(visible.index)
    close = visible[ticker]
    line = close.rolling(TREND_LINE, min_periods=TREND_LINE).mean()
    high = close.rolling(high_window, min_periods=high_window).max()
    low = close.rolling(low_exit, min_periods=low_exit).min()
    entry = line.notna() & high.notna() & (close >= high) & (close > line)
    exit_flag = (low.notna() & (close <= low)) | (line.notna() & (close < line))
    return _stateful_sleeve(visible, ticker, entry, exit_flag, ohlc, None, None, size)


def make_dip_signals(ticker: str, ohlc: dict | None = None, **overrides):
    options = {
        "rsi_entry": DIP_RSI_ENTRY,
        "exit_average": DIP_EXIT_AVERAGE,
        "max_bars": DIP_MAX_BARS,
        "stop_loss": DIP_STOP,
        "size": SLEEVE_SIZE,
    }
    options.update(overrides)
    return partial(dip_buy_signals, ticker=ticker, ohlc=ohlc, **options)


def make_breakout_signals(ticker: str, ohlc: dict | None = None, **overrides):
    options = {
        "high_window": BREAKOUT_HIGH,
        "low_exit": BREAKOUT_LOW_EXIT,
        "size": SLEEVE_SIZE,
    }
    options.update(overrides)
    return partial(breakout_signals, ticker=ticker, ohlc=ohlc, **options)
