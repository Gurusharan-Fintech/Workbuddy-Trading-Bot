"""Sleeve testing funnel: labels, training gates, then locked-test candidates.

This stage never touches the locked test window. It writes every idea/ticker
pair to reports/sleeve_funnel.csv and the gate-6 candidates to a separate file.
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
from backtester import LookAheadError, look_ahead_guard, run_backtest  # noqa: E402
from signals import make_breakout_signals, make_dip_signals  # noqa: E402

LABELS = ROOT / "config" / "labels.json"
PRICES = ROOT / "data" / "study_prices.csv"
REPORT = ROOT / "reports" / "sleeve_funnel.csv"
CANDIDATES = ROOT / "results" / "sleeve_locked_candidates.json"

MIN_TRADES = {"dip_buy": 15, "breakout": 6}
FIT_LABEL = {"dip_buy": "snaps_back", "breakout": "keeps_going"}
NEIGHBORS = {
    "dip_buy": [
        ("rsi_under_5", {"rsi_entry": 5}),
        ("rsi_under_15", {"rsi_entry": 15}),
        ("exit_above_3d", {"exit_average": 3}),
        ("exit_above_10d", {"exit_average": 10}),
    ],
    "breakout": [
        ("20d_high", {"high_window": 20}),
        ("100d_high", {"high_window": 100}),
    ],
}


def profit_factor(trades) -> float:
    wins = sum(t.net_return for t in trades if t.net_return > 0)
    losses = sum(t.net_return for t in trades if t.net_return < 0)
    if losses < 0:
        return wins / abs(losses)
    return float("inf") if wins > 0 else 0.0


def main() -> None:
    labels = json.loads(LABELS.read_text(encoding="utf-8"))["tickers"]
    study = pd.read_csv(PRICES, parse_dates=["date"])
    frames = {
        field: study.pivot(index="date", columns="ticker", values=field).sort_index()
        for field in ("open", "high", "low", "close")
    }
    closes = frames["close"]
    train = closes.loc[S.TRAIN_START:S.TRAIN_END].index
    guard_dates = list(
        np.random.default_rng(S.LOCKED_TEST_RUNS).choice(np.asarray(train), 10, replace=False)
    )

    def factory(idea: str, ticker: str, overrides: dict | None = None):
        params = overrides or {}
        if idea == "dip_buy":
            return make_dip_signals(ticker, frames, **params)
        return make_breakout_signals(ticker, frames, **params)

    def backtest(idea: str, ticker: str, overrides: dict | None = None) -> dict:
        signal_fn = factory(idea, ticker, overrides)
        signals = signal_fn(closes).loc[train]
        result = run_backtest(
            frames["open"].loc[train], closes.loc[train],
            frames["high"].loc[train], frames["low"].loc[train], signals,
        )
        return {
            "return": result["final_equity"] / S.STARTING_CAPITAL - 1.0,
            "trades": len(result["trades"]),
            "profit_factor": profit_factor(result["trades"]),
            "final_equity": result["final_equity"],
        }

    rows = []
    candidates = []
    for ticker in S.SLEEVE_TICKERS:
        for idea in ("dip_buy", "breakout"):
            info = labels[ticker]
            row = {
                "ticker": ticker,
                "idea": idea,
                "keeps_going": info["keeps_going"],
                "snaps_back": info["snaps_back"],
                "holds_up": info["holds_up"],
                "trend_gap": info["trend_gap"],
                "label_fit": False,
                "training_return": None,
                "trades": None,
                "gate_profit": False,
                "gate_trades": False,
                "profit_factor": None,
                "gate_profit_factor": False,
                "neighbor_returns": None,
                "gate_neighbors": False,
                "gate_reached": "label_fit",
                "locked_pending": False,
            }
            rows.append(row)
            if not info[FIT_LABEL[idea]]:
                continue
            row["label_fit"] = True

            try:
                look_ahead_guard(factory(idea, ticker), closes, guard_dates)
            except LookAheadError as exc:
                raise RuntimeError(f"look-ahead in {idea} on {ticker}: {exc}") from exc

            base = backtest(idea, ticker)
            row["training_return"] = round(base["return"], 6)
            row["trades"] = base["trades"]
            row["profit_factor"] = (
                round(base["profit_factor"], 4) if np.isfinite(base["profit_factor"]) else "inf"
            )
            if base["return"] <= 0:
                continue
            row["gate_profit"] = True
            if base["trades"] < MIN_TRADES[idea]:
                continue
            row["gate_trades"] = True
            if base["profit_factor"] < 1.3:
                continue
            row["gate_profit_factor"] = True

            neighbor_returns = {}
            for name, overrides in NEIGHBORS[idea]:
                neighbor_returns[name] = round(backtest(idea, ticker, overrides)["return"], 6)
            row["neighbor_returns"] = json.dumps(neighbor_returns)
            if not all(value > 0 for value in neighbor_returns.values()):
                continue
            row["gate_neighbors"] = True
            row["gate_reached"] = "locked_test"
            row["locked_pending"] = True
            candidates.append({"idea": idea, "ticker": ticker})

    pd.DataFrame(rows).to_csv(REPORT, index=False)
    CANDIDATES.write_text(json.dumps(candidates, indent=2) + "\n", encoding="utf-8")

    gates = [
        ("pairs", len(rows)),
        ("label_fit", sum(r["label_fit"] for r in rows)),
        ("training_profit", sum(r["gate_profit"] for r in rows)),
        ("enough_trades", sum(r["gate_trades"] for r in rows)),
        ("profit_factor", sum(r["gate_profit_factor"] for r in rows)),
        ("neighbors", sum(r["gate_neighbors"] for r in rows)),
    ]
    print("funnel counts:", gates)
    print("locked-test candidates:", candidates)
    print(f"report: {REPORT}")


if __name__ == "__main__":
    main()
