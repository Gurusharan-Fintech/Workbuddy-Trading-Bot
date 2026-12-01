"""Single source of truth for market settings.

Every prompt reads its values from this module. RULES.md -> "My settings" is
the human-readable copy; if a value changes, change it in both places.
"""

from __future__ import annotations

# --- Bar / time base -------------------------------------------------------
# A "day" means one bar. With hourly bars, the 200-day line is the 200-bar line.
BAR_SIZE = "daily"

# --- Data ------------------------------------------------------------------
DATA_START = "2020-07-01"
DATA_END = "2026-10-23"          # requested end date; yfinance end is exclusive
DATA_END_EXCLUSIVE = True
YFINANCE_END_OFFSET_DAYS = 1     # pass DATA_END + 1 day to yfinance
DATA_SOURCE = "yfinance"
AUTO_ADJUST = True               # adjusted for splits and dividends

# --- Training / locked test ------------------------------------------------
TRAIN_START = "2022-01-03"
TRAIN_END = "2024-12-31"
TEST_START = "2025-01-02"        # locked test: run ONCE per finished idea
TEST_END = "2026-10-23"
LOCKED_TEST_RUNS = 1

# --- Tickers ---------------------------------------------------------------
STUDY_TICKERS = [
    "SPY", "QQQ", "IWM", "DIA",
    "XLK", "XLF", "XLE", "XLV", "XLY", "XLI", "XLP", "XLU", "XLB", "XLRE",
    "TLT", "IEF", "SHY", "BIL",
    "GLD", "SLV", "USO", "DBC",
    "BTC-USD",
]
MARKET_TICKER = "SPY"            # its up/down days stand for the whole market
ENGINE_CANDIDATES = ["SPY", "QQQ", "IWM", "DIA"]
SAFE_CANDIDATES = ["BIL", "SHY", "IEF", "TLT", "GLD"]
CASH_TICKER = "BIL"              # idle money sits here; safe candidates must beat it
NEVER_TRADED = ["BTC-USD"]

# Every study ticker except the cash ticker and the ones never traded.
SLEEVE_TICKERS = [
    ticker for ticker in STUDY_TICKERS
    if ticker != CASH_TICKER and ticker not in NEVER_TRADED
]

# --- Cost / capital --------------------------------------------------------
STRATEGY_NAME = "SWITCHBACK"
COST_RATE = 0.0005               # 0.05% of traded value on every buy and sell
STARTING_CAPITAL = 100_000.0
LIVE_SIZING_BUFFER = 0.95        # live orders sized on 95% of the live cap

# --- Execution convention --------------------------------------------------
DECIDE_AT = "close"
FILL_AT = "next_open"


def yfinance_end_date(end: str = DATA_END) -> str:
    """Return the exclusive-end workaround: requested end date plus one day."""
    from datetime import date, timedelta

    return (date.fromisoformat(end) + timedelta(days=YFINANCE_END_OFFSET_DAYS)).isoformat()
