"""Asset-level study labels. No strategy is selected here.

The label definitions live in src/label_engine.py so the study and the repick
routine share one implementation. This saved study keeps its original event
warm-up from the start of the price history.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "config"))
sys.path.insert(0, str(ROOT / "src"))
import settings as S  # noqa: E402
from label_engine import compute_labels  # noqa: E402

PRICES = ROOT / "data" / "study_prices.csv"
LABELS_PATH = ROOT / "config" / "labels.json"
TABLE_PATH = ROOT / "reports" / "asset_study.csv"

HIGH_WINDOW = 50
SMA_WINDOW = 200
KG_MIN_EVENTS = 6
KG_FORWARD = 20
SB_MIN_EVENTS = 12
SB_FORWARD = 5
QUICK_DROP = -0.02
VOL_WINDOW = 20


def main() -> None:
    prices = pd.read_csv(PRICES, parse_dates=["date"])
    close = prices.pivot(index="date", columns="ticker", values="close").sort_index()
    close = close[S.STUDY_TICKERS]
    result = compute_labels(close, S.TRAIN_START, S.TRAIN_END, include_warmup=True)
    labels = result["tickers"]
    corr_json = result["correlation"]
    rows = [{"ticker": ticker, **labels[ticker]} for ticker in S.STUDY_TICKERS]
    train_index = close.loc[S.TRAIN_START:S.TRAIN_END].index

    definitions = {
        "keeps_going": (
            f"At least {KG_MIN_EVENTS} sessions where close equals the highest close of "
            f"the trailing {HIGH_WINDOW} sessions (including that session) while close "
            f"is above its {SMA_WINDOW}-day average. Label is true when the mean forward "
            f"{KG_FORWARD}-session return after those sessions exceeds the asset's mean "
            f"forward {KG_FORWARD}-session return over the whole training window."
        ),
        "snaps_back": (
            f"At least {SB_MIN_EVENTS} sessions with a daily close drop of {QUICK_DROP:.0%} "
            f"or worse while close is above its {SMA_WINDOW}-day average. Label is true "
            f"when the mean forward {SB_FORWARD}-session return after those sessions "
            f"exceeds the asset's mean forward {SB_FORWARD}-session return over the whole "
            f"training window."
        ),
        "holds_up": (
            f"Mean daily return of the asset on days when {S.MARKET_TICKER} closes below "
            f"its {SMA_WINDOW}-day average is greater than zero."
        ),
        "trend_gap": (
            f"Mean daily return on {S.MARKET_TICKER} uptrend days minus mean daily return "
            f"on {S.MARKET_TICKER} downtrend days, using close versus its {SMA_WINDOW}-day "
            "average as the regime."
        ),
        "calm_vs_volatile": (
            f"Mean absolute daily return on calm days versus volatile days. Calm and "
            f"volatile are the bottom and top halves of {S.MARKET_TICKER}'s rolling "
            f"{VOL_WINDOW}-session standard deviation of daily returns, split at its "
            "training-window median."
        ),
        "dip_above_vs_below": (
            f"Mean forward {SB_FORWARD}-session return after {QUICK_DROP:.0%} or worse daily "
            f"drops above the {SMA_WINDOW}-day average versus below it."
        ),
        "correlation": (
            f"Pearson correlation of daily returns over the training window across all "
            f"{len(S.STUDY_TICKERS)} study tickers."
        ),
    }
    payload = {
        "definitions": definitions,
        "windows": {
            "data_start": S.DATA_START,
            "data_end": S.DATA_END,
            "indicator_warmup_from": S.DATA_START,
            "label_start": S.TRAIN_START,
            "label_end": S.TRAIN_END,
            "forward_returns_bounded_by": S.TRAIN_END,
            "locked_test_start": S.TEST_START,
            "locked_test_end": S.TEST_END,
            "locked_test_used": False,
        },
        "tickers": labels,
        "correlation": corr_json,
    }
    LABELS_PATH.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    pd.DataFrame(rows).to_csv(TABLE_PATH, index=False)

    print(f"labels: {LABELS_PATH} tickers={len(labels)}")
    print(f"table:  {TABLE_PATH} rows={len(rows)}")
    print(f"training sessions={len(train_index)} correlation={len(corr_json)}x{len(corr_json[S.STUDY_TICKERS[0]])}")
    print(
        f"counts: keeps_going={sum(r['keeps_going'] for r in rows)} "
        f"snaps_back={sum(r['snaps_back'] for r in rows)} "
        f"holds_up={sum(r['holds_up'] for r in rows)}"
    )


if __name__ == "__main__":
    main()
