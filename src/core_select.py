"""Select the core engine and safe asset using training data only.

This script never touches the locked test window. All choices are written to
results/core_selection.json for inspection before the one locked-test run.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "config"))
import settings as S  # noqa: E402
from backtester import look_ahead_guard, run_backtest  # noqa: E402
from signals import make_switch_signals  # noqa: E402

PRICES = ROOT / "data" / "study_prices.csv"
LABELS = ROOT / "config" / "labels.json"
OUTPUT = ROOT / "results" / "core_selection.json"

NEIGHBORS = [
    ("core_200_sma", {"indicator": "sma", "window": 200}),
    ("sma_100", {"indicator": "sma", "window": 100}),
    ("sma_150", {"indicator": "sma", "window": 150}),
    ("sma_250", {"indicator": "sma", "window": 250}),
    ("ema_200", {"indicator": "ema", "window": 200}),
    ("cross_50_200", {"indicator": "cross", "fast": 50, "slow": 200}),
]


def main() -> None:
    labels = json.loads(LABELS.read_text(encoding="utf-8"))
    study = pd.read_csv(PRICES, parse_dates=["date"])
    frames = {
        field: study.pivot(index="date", columns="ticker", values=field).sort_index()
        for field in ("open", "high", "low", "close")
    }
    closes = frames["close"]
    train = closes.loc[S.TRAIN_START:S.TRAIN_END].index

    # Rule 1: largest trend gap among engine candidates.
    gaps = {t: labels["tickers"][t]["trend_gap"] for t in S.ENGINE_CANDIDATES}
    engine = max(gaps, key=gaps.get)

    # Rule 2: best return on the ENGINE's downtrend days, correlation under
    # 0.5 with the engine, and strictly better than cash (BIL).
    engine_line = closes[engine].rolling(200, min_periods=200).mean()
    down = (closes[engine] <= engine_line) & engine_line.notna()
    down_dates = [date for date in train if down.loc[date]]
    daily = closes.pct_change()
    safe_returns = {
        ticker: float(daily.loc[down_dates, ticker].mean())
        for ticker in S.SAFE_CANDIDATES
    }
    correlations = {t: labels["correlation"][t][engine] for t in S.SAFE_CANDIDATES}
    cash_return = safe_returns[S.CASH_TICKER]
    eligible = [
        ticker
        for ticker in S.SAFE_CANDIDATES
        if abs(correlations[ticker]) < 0.5 and safe_returns[ticker] > cash_return
    ]
    safe = max(eligible, key=safe_returns.get) if eligible else S.CASH_TICKER

    core_rule = {"indicator": "sma", "window": 200}
    core_fn = make_switch_signals(engine, safe, core_rule)
    guard_dates = list(
        np.random.default_rng(S.LOCKED_TEST_RUNS).choice(
            np.asarray(train), size=30, replace=False
        )
    )
    guard = look_ahead_guard(core_fn, closes, guard_dates)

    neighbors = []
    for name, rule in NEIGHBORS:
        signal_fn = make_switch_signals(engine, safe, rule)
        signals = signal_fn(closes).loc[train]
        result = run_backtest(
            frames["open"].loc[train],
            closes.loc[train],
            frames["high"].loc[train],
            frames["low"].loc[train],
            signals,
        )
        total_return = result["final_equity"] / S.STARTING_CAPITAL - 1.0
        neighbors.append(
            {
                "name": name,
                "rule": rule,
                "final_equity": round(result["final_equity"], 2),
                "total_return": round(total_return, 6),
                "trades": len(result["trades"]),
                "pass": bool(total_return > 0),
            }
        )

    payload = {
        "engine": engine,
        "safe": safe,
        "rule": core_rule,
        "training": {
            "start": S.TRAIN_START,
            "end": S.TRAIN_END,
            "sessions": len(train),
            "engine_down_sessions": len(down_dates),
        },
        "engine_candidates": [
            {"ticker": t, "trend_gap": gaps[t]} for t in S.ENGINE_CANDIDATES
        ],
        "safe_candidates": [
            {
                "ticker": t,
                "return_on_engine_down_days": round(safe_returns[t], 8),
                "correlation_with_engine": round(correlations[t], 8),
                "correlation_below_0_5": bool(abs(correlations[t]) < 0.5),
                "beats_bil": bool(safe_returns[t] > cash_return),
            }
            for t in S.SAFE_CANDIDATES
        ],
        "cash_return_on_engine_down_days": round(cash_return, 8),
        "look_ahead_guard": guard,
        "neighbors": neighbors,
        "all_training_checks_pass": bool(
            all(item["pass"] for item in neighbors) and guard["signals_changed"] == 0
        ),
    }
    OUTPUT.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    print(f"engine: {engine} (trend gaps: {gaps})")
    print(f"safe: {safe} (returns on {engine} down days: {safe_returns})")
    print(f"guard: {guard}")
    for item in neighbors:
        print(
            f"  {item['name']}: return={item['total_return']:.6f} "
            f"trades={item['trades']} pass={item['pass']}"
        )
    print(f"all_training_checks_pass: {payload['all_training_checks_pass']}")
    print(f"selection: {OUTPUT}")


if __name__ == "__main__":
    main()
