"""One locked-test run for sleeve candidates that cleared every training gate.

The result file is write-once. This script also records the outcome in the
funnel CSV and writes only survivors into config/account.json.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "config"))
import settings as S  # noqa: E402
from signals import make_breakout_signals, make_dip_signals  # noqa: E402
from backtester import run_backtest  # noqa: E402

CANDIDATES = ROOT / "results" / "sleeve_locked_candidates.json"
PRICES = ROOT / "data" / "study_prices.csv"
FUNNEL = ROOT / "reports" / "sleeve_funnel.csv"
OUTPUT = ROOT / "results" / "sleeve_locked.json"
ACCOUNT = ROOT / "config" / "account.json"


def profit_factor(trades) -> float:
    wins = sum(t.net_return for t in trades if t.net_return > 0)
    losses = sum(t.net_return for t in trades if t.net_return < 0)
    return wins / abs(losses) if losses < 0 else (float("inf") if wins > 0 else 0.0)


def factory(idea: str, ticker: str, frames: dict):
    if idea == "dip_buy":
        return make_dip_signals(ticker, frames)
    return make_breakout_signals(ticker, frames)


def main() -> None:
    if OUTPUT.exists():
        raise RuntimeError(f"sleeve locked test already ran; result exists at {OUTPUT}")

    candidates = json.loads(CANDIDATES.read_text(encoding="utf-8"))
    study = pd.read_csv(PRICES, parse_dates=["date"])
    frames = {
        field: study.pivot(index="date", columns="ticker", values=field).sort_index()
        for field in ("open", "high", "low", "close")
    }
    closes = frames["close"]
    window = closes.loc[S.TEST_START:S.TEST_END].index

    results = []
    for candidate in candidates:
        idea, ticker = candidate["idea"], candidate["ticker"]
        signal_fn = factory(idea, ticker, frames)
        signals = signal_fn(closes).loc[window]
        result = run_backtest(
            frames["open"].loc[window], closes.loc[window],
            frames["high"].loc[window], frames["low"].loc[window], signals,
        )
        equity = result["equity"]
        drawdown = equity / equity.cummax() - 1.0
        total_return = result["final_equity"] / S.STARTING_CAPITAL - 1.0
        results.append(
            {
                "idea": idea,
                "ticker": ticker,
                "final_equity": round(result["final_equity"], 2),
                "total_return": round(total_return, 6),
                "max_drawdown": round(float(drawdown.min()), 6),
                "trades": len(result["trades"]),
                "profit_factor": round(profit_factor(result["trades"]), 4),
                "survivor": bool(total_return > 0),
                "equity_curve": [
                    {"date": str(date.date()), "equity": round(float(value), 2)}
                    for date, value in equity.items()
                ],
            }
        )

    payload = {
        "run_once": True,
        "start": str(window[0].date()),
        "end": str(window[-1].date()),
        "sessions": len(window),
        "cost_rate": S.COST_RATE,
        "results": results,
    }
    temp = OUTPUT.with_suffix(".tmp")
    temp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    temp.replace(OUTPUT)

    funnel = pd.read_csv(FUNNEL)
    lookup = {(item["idea"], item["ticker"]): item for item in results}
    for column in ("locked_return", "locked_trades", "locked_profit_factor", "survivor"):
        funnel[column] = False if column == "survivor" else None
    for index, row in funnel.iterrows():
        item = lookup.get((row["idea"], row["ticker"]))
        if item is None:
            continue
        funnel.at[index, "locked_return"] = item["total_return"]
        funnel.at[index, "locked_trades"] = item["trades"]
        funnel.at[index, "locked_profit_factor"] = item["profit_factor"]
        funnel.at[index, "survivor"] = item["survivor"]
    funnel.to_csv(FUNNEL, index=False)

    survivors = [
        {"idea": item["idea"], "ticker": item["ticker"]}
        for item in results
        if item["survivor"]
    ]
    account = json.loads(ACCOUNT.read_text(encoding="utf-8"))
    account["sleeves"] = survivors
    ACCOUNT.write_text(json.dumps(account, indent=2) + "\n", encoding="utf-8")

    print(f"locked window: {payload['start']} to {payload['end']} ({payload['sessions']} sessions)")
    for item in results:
        print(
            f"  {item['idea']} {item['ticker']}: return={item['total_return']:.6f} "
            f"trades={item['trades']} PF={item['profit_factor']} survivor={item['survivor']}"
        )
    print(f"survivors: {survivors}")
    print(f"locked result written once: {OUTPUT}")


if __name__ == "__main__":
    main()
