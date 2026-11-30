"""Download adjusted daily bars and build the clean study price file.

House rules applied:
- All prices come from yfinance with auto_adjust=True.
- yfinance end dates are exclusive: pass DATA_END + 1 day.
- Raw downloads are cached in data/raw and are never rewritten once present.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import yfinance as yf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "config"))
import settings as S  # noqa: E402

RAW_DIR = ROOT / "data" / "raw"
CLEAN_PATH = ROOT / "data" / "study_prices.csv"
FIELDS = ["Open", "High", "Low", "Close", "Volume"]


def cache_path(ticker: str) -> Path:
    return RAW_DIR / f"{ticker}.csv"


def load_cached(ticker: str) -> pd.DataFrame | None:
    path = cache_path(ticker)
    if not path.exists():
        return None
    frame = pd.read_csv(path, index_col="Date", parse_dates=True)
    return frame


def save_cached(ticker: str, frame: pd.DataFrame) -> None:
    frame.to_csv(cache_path(ticker))


def download_one(ticker: str, start: str, end: str) -> pd.DataFrame:
    frame = yf.download(
        ticker, start=start, end=end, auto_adjust=True, progress=False
    )
    if isinstance(frame.columns, pd.MultiIndex):
        frame = frame.xs(ticker, axis=1, level=0)
    frame = frame.reindex(columns=FIELDS)
    frame = frame.loc[(frame.index >= start) & (frame.index < end)]
    if frame.empty or frame["Close"].isna().all():
        raise RuntimeError(f"empty download for {ticker}")
    return frame


def main() -> None:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    end = S.yfinance_end_date()
    todo = [t for t in S.STUDY_TICKERS if load_cached(t) is None]
    print(f"data: start={S.DATA_START} requested_end={S.DATA_END} yfinance_end={end}")
    print(f"data: already_cached={len(S.STUDY_TICKERS) - len(todo)} to_download={len(todo)}")

    if todo:
        batch = yf.download(
            todo,
            start=S.DATA_START,
            end=end,
            auto_adjust=True,
            group_by="ticker",
            threads=True,
            progress=False,
        )
        for ticker in todo:
            try:
                if len(todo) == 1:
                    frame = batch
                else:
                    frame = batch.xs(ticker, axis=1, level=0)
                frame = frame.reindex(columns=FIELDS)
                frame = frame.loc[(frame.index >= S.DATA_START) & (frame.index < end)]
                if frame.empty or frame["Close"].isna().all():
                    raise ValueError("batch returned no usable rows")
            except (KeyError, ValueError):
                frame = download_one(ticker, S.DATA_START, end)
            save_cached(ticker, frame)
            print(f"  cached {ticker}: {len(frame)} bars")

    frames = {}
    for ticker in S.STUDY_TICKERS:
        frame = load_cached(ticker)
        if frame is None:
            raise RuntimeError(f"missing raw cache for {ticker}")
        frames[ticker] = frame

    # The market ticker defines the master trading calendar. BTC-USD trades on
    # weekends too; those extra bars are excluded so every ticker shares one
    # "day" definition, as required by the house rules.
    calendar = frames[S.MARKET_TICKER].index
    rows = []
    for ticker in S.STUDY_TICKERS:
        frame = frames[ticker].reindex(calendar)
        frame[["Open", "High", "Low", "Close"]] = frame[
            ["Open", "High", "Low", "Close"]
        ].ffill()
        frame["Volume"] = frame["Volume"].fillna(0)
        frame = frame.dropna(subset=["Close"])
        part = frame.rename(columns={column: column.lower() for column in FIELDS}).reset_index()
        part = part.rename(columns={"Date": "date"})
        part.insert(1, "ticker", ticker)
        rows.append(part)

    clean = pd.concat(rows, ignore_index=True).sort_values(["date", "ticker"])
    clean["date"] = clean["date"].dt.strftime("%Y-%m-%d")
    clean.to_csv(CLEAN_PATH, index=False)
    print(
        f"clean: {CLEAN_PATH} rows={len(clean)} "
        f"tickers={clean['ticker'].nunique()} dates={clean['date'].nunique()}"
    )


if __name__ == "__main__":
    main()
