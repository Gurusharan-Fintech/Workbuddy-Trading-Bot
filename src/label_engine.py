"""Asset labels in one place, shared by the study and the repick routine.

Indicators are warm-started from all bars at or before ``end``; forward returns
are capped at ``end`` so a label never sees a later bar.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "config"))
import settings as S  # noqa: E402

HIGH_WINDOW = 50
SMA_WINDOW = 200
KG_MIN_EVENTS = 6
KG_FORWARD = 20
SB_MIN_EVENTS = 12
SB_FORWARD = 5
QUICK_DROP = -0.02
VOL_WINDOW = 20


def rounded(value: float | None) -> float | None:
    return None if value is None else round(float(value), 8)


def forward_return(close: pd.Series, days: int) -> pd.Series:
    return close.shift(-days) / close - 1.0


def roles(ticker: str) -> list[str]:
    return [
        role for role, condition in (
            ("engine", ticker in S.ENGINE_CANDIDATES),
            ("safe", ticker in S.SAFE_CANDIDATES),
            ("cash", ticker == S.CASH_TICKER),
            ("sleeve", ticker in S.SLEEVE_TICKERS),
            ("never_traded", ticker in S.NEVER_TRADED),
        ) if condition
    ]


def primary_group(ticker: str) -> str:
    if ticker in S.NEVER_TRADED:
        return "Never traded"
    if ticker == S.CASH_TICKER:
        return "Cash"
    if ticker in S.ENGINE_CANDIDATES:
        return "Engine candidates"
    if ticker in S.SAFE_CANDIDATES:
        return "Safe candidates"
    return "Sleeve"


def compute_labels(closes: pd.DataFrame, start, end, include_warmup: bool = False) -> dict:
    """Compute all asset labels over the inclusive window ``start``..``end``.

    ``include_warmup=True`` reproduces the original study, which counted 50-day
    high and quick-drop events from the start of the price history. The repick
    routine uses the default causal form, which counts events inside the window
    only.
    """
    visible = closes.loc[:end]
    window_index = visible.loc[start:end].index
    if len(window_index) < SMA_WINDOW + 1:
        raise ValueError("label window too short for the 200-day average")
    ret = visible.pct_change()
    sma200 = visible.rolling(SMA_WINDOW, min_periods=SMA_WINDOW).mean()
    high50 = visible.rolling(HIGH_WINDOW, min_periods=HIGH_WINDOW).max()

    kg_valid = pd.Series(False, index=visible.index)
    if include_warmup:
        kg_valid.loc[:window_index[-1]] = True
    else:
        kg_valid.loc[window_index] = True
    kg_valid.loc[window_index[-KG_FORWARD:]] = False
    sb_valid = pd.Series(False, index=visible.index)
    if include_warmup:
        sb_valid.loc[:window_index[-1]] = True
    else:
        sb_valid.loc[window_index] = True
    sb_valid.loc[window_index[-SB_FORWARD:]] = False

    market = S.MARKET_TICKER
    market_up = visible[market] > sma200[market]
    market_down = visible[market] < sma200[market]
    market_vol = ret[market].rolling(VOL_WINDOW, min_periods=VOL_WINDOW).std()
    vol_median = market_vol.loc[start:end].median()
    calm_days = market_vol <= vol_median
    volatile_days = market_vol > vol_median

    labels = {}
    for ticker in S.STUDY_TICKERS:
        price = visible[ticker]
        daily = ret[ticker]
        above = price > sma200[ticker]

        new_high = price >= high50[ticker]
        kg_events = new_high & above & kg_valid
        fwd20 = forward_return(price, KG_FORWARD)
        kg_count = int(kg_events.sum())
        kg_event_mean = float(fwd20[kg_events].mean()) if kg_count else None
        kg_normal_mean = float(fwd20[kg_valid].mean())
        keeps_going = bool(
            kg_count >= KG_MIN_EVENTS
            and kg_event_mean is not None
            and kg_event_mean > kg_normal_mean
        )

        quick_drop = daily <= QUICK_DROP
        sb_above = quick_drop & above & sb_valid
        sb_below = quick_drop & (price < sma200[ticker]) & sb_valid
        fwd5 = forward_return(price, SB_FORWARD)
        sb_count = int(sb_above.sum())
        sb_event_mean = float(fwd5[sb_above].mean()) if sb_count else None
        sb_normal_mean = float(fwd5[sb_valid].mean())
        sb_below_mean = float(fwd5[sb_below].mean()) if int(sb_below.sum()) else None
        snaps_back = bool(
            sb_count >= SB_MIN_EVENTS
            and sb_event_mean is not None
            and sb_event_mean > sb_normal_mean
        )

        down_returns = daily[market_down].loc[start:end].dropna()
        up_returns = daily[market_up].loc[start:end].dropna()
        holds_up_mean = float(down_returns.mean()) if len(down_returns) else None
        trend_gap = (
            float(up_returns.mean() - down_returns.mean())
            if len(up_returns) and len(down_returns)
            else None
        )
        calm_move = float(daily[calm_days].loc[start:end].abs().mean())
        volatile_move = float(daily[volatile_days].loc[start:end].abs().mean())

        labels[ticker] = {
            "group": primary_group(ticker),
            "roles": roles(ticker),
            "keeps_going": keeps_going,
            "kg_events": kg_count,
            "kg_event_fwd20": rounded(kg_event_mean),
            "kg_normal_fwd20": rounded(kg_normal_mean),
            "snaps_back": snaps_back,
            "sb_events": sb_count,
            "sb_event_fwd5": rounded(sb_event_mean),
            "sb_normal_fwd5": rounded(sb_normal_mean),
            "sb_below_fwd5": rounded(sb_below_mean),
            "holds_up": bool(holds_up_mean > 0) if holds_up_mean is not None else False,
            "holds_up_down_ret": rounded(holds_up_mean),
            "trend_gap": rounded(trend_gap),
            "calm_abs_move": rounded(calm_move),
            "volatile_abs_move": rounded(volatile_move),
        }

    correlation = ret.loc[start:end, S.STUDY_TICKERS].corr()
    corr_json = {
        ticker: {other: rounded(correlation.loc[ticker, other]) for other in S.STUDY_TICKERS}
        for ticker in S.STUDY_TICKERS
    }
    return {"tickers": labels, "correlation": corr_json}
