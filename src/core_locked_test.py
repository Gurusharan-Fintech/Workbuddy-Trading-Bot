"""Run the locked test exactly once, with a double-cost comparison.

The result file is write-once: if it already exists this script refuses to run.
Settings are taken from results/core_selection.json, finalized on training data.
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
from backtester import run_backtest  # noqa: E402
from signals import make_switch_signals  # noqa: E402

SELECTION = ROOT / "results" / "core_selection.json"
PRICES = ROOT / "data" / "study_prices.csv"
OUTPUT = ROOT / "results" / "locked_test.json"


def summarize(result: dict, index: pd.DatetimeIndex) -> dict:
    equity = result["equity"]
    drawdown = equity / equity.cummax() - 1.0
    years = (index[-1] - index[0]).days / 365.25
    final = float(result["final_equity"])
    trades = result["trades"]
    return {
        "start": str(index[0].date()),
        "end": str(index[-1].date()),
        "sessions": len(index),
        "years": round(years, 4),
        "final_equity": round(final, 2),
        "total_return": round(final / S.STARTING_CAPITAL - 1.0, 6),
        "cagr": round((final / S.STARTING_CAPITAL) ** (1.0 / years) - 1.0, 6),
        "max_drawdown": round(float(drawdown.min()), 6),
        "trades": len(trades),
        "win_rate": round(float(np.mean([t.net_return > 0 for t in trades])), 6) if trades else None,
        "mean_trade": round(float(np.mean([t.net_return for t in trades])), 6) if trades else None,
        "time_in_market": round(float(result["holding"].mean()), 6),
    }


def main() -> None:
    if OUTPUT.exists():
        raise RuntimeError(
            f"locked test already ran; result exists at {OUTPUT} and will not be overwritten"
        )
    selection = json.loads(SELECTION.read_text(encoding="utf-8"))
    if not selection["all_training_checks_pass"]:
        raise RuntimeError("training checks did not pass; locked test is not allowed")

    study = pd.read_csv(PRICES, parse_dates=["date"])
    frames = {
        field: study.pivot(index="date", columns="ticker", values=field).sort_index()
        for field in ("open", "high", "low", "close")
    }
    closes = frames["close"]
    window = closes.loc[S.TEST_START:S.TEST_END].index
    if len(window) == 0:
        raise RuntimeError("locked test window has no sessions")

    signal_fn = make_switch_signals(
        selection["engine"], selection["safe"], selection["rule"]
    )
    signals = signal_fn(closes).loc[window]

    base = run_backtest(
        frames["open"].loc[window], closes.loc[window], frames["high"].loc[window],
        frames["low"].loc[window], signals, cost_rate=S.COST_RATE,
    )
    doubled = run_backtest(
        frames["open"].loc[window], closes.loc[window], frames["high"].loc[window],
        frames["low"].loc[window], signals, cost_rate=2 * S.COST_RATE,
    )

    base_summary = summarize(base, window)
    double_summary = summarize(doubled, window)
    payload = {
        "run_once": True,
        "settings_source": "results/core_selection.json",
        "engine": selection["engine"],
        "safe": selection["safe"],
        "rule": selection["rule"],
        "cost_rate": S.COST_RATE,
        "double_cost_rate": 2 * S.COST_RATE,
        "base": base_summary,
        "double_cost": double_summary,
        "impact": {
            "final_equity_difference": round(
                double_summary["final_equity"] - base_summary["final_equity"], 2
            ),
            "total_return_difference": round(
                double_summary["total_return"] - base_summary["total_return"], 6
            ),
            "cagr_difference": round(
                double_summary["cagr"] - base_summary["cagr"], 6
            ),
        },
        "equity_curve": [
            {"date": str(date.date()), "equity": round(float(value), 2)}
            for date, value in base["equity"].items()
        ],
    }
    temp = OUTPUT.with_suffix(".tmp")
    temp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    temp.replace(OUTPUT)

    print(f"engine={payload['engine']} safe={payload['safe']} rule={payload['rule']}")
    print(f"base: {base_summary}")
    print(f"double_cost: {double_summary}")
    print(f"impact: {payload['impact']}")
    print(f"locked result written once: {OUTPUT}")


if __name__ == "__main__":
    main()
