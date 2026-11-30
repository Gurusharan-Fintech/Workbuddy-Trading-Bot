"""Greedy sleeve selection for the combined account, on training data only."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "config"))
import settings as S  # noqa: E402
from account_engine import run_account  # noqa: E402
from signals import make_breakout_signals, make_dip_signals, trend_switch_signals  # noqa: E402

ACCOUNT = ROOT / "config" / "account.json"
LABELS = ROOT / "config" / "labels.json"
PRICES = ROOT / "data" / "study_prices.csv"
OUTPUT = ROOT / "results" / "account_selection.json"

MAX_SLEEVES = 3
CORRELATION_LIMIT = 0.6
SLEEVE_SIZE = 0.20


def sleeve_signal_fn(idea: str, ticker: str, frames: dict):
    if idea == "dip_buy":
        return make_dip_signals(ticker, frames)
    if idea == "breakout":
        return make_breakout_signals(ticker, frames)
    raise ValueError(f"unknown sleeve idea: {idea}")


def main() -> None:
    account = json.loads(ACCOUNT.read_text(encoding="utf-8"))
    labels = json.loads(LABELS.read_text(encoding="utf-8"))
    correlation = labels["correlation"]
    candidates = account["sleeves"]

    study = pd.read_csv(PRICES, parse_dates=["date"])
    frames = {
        field: study.pivot(index="date", columns="ticker", values=field).sort_index()
        for field in ("open", "high", "low", "close")
    }
    closes = frames["close"]
    train = closes.loc[S.TRAIN_START:S.TRAIN_END].index

    def lane(idea: str, ticker: str) -> dict:
        return {
            "name": f"{idea}_{ticker}",
            "kind": "sleeve",
            "ticker": ticker,
            "signals": sleeve_signal_fn(idea, ticker, frames)(closes).loc[train],
        }

    core_lane = {
        "name": "core",
        "kind": "core",
        "signals": trend_switch_signals(closes).loc[train],
    }

    def evaluate(picked: list[dict]) -> dict:
        result = run_account(frames, [core_lane] + picked, sleeve_size=SLEEVE_SIZE)
        return result["metrics"]

    picked: list[dict] = []
    picked_tickers: list[str] = []
    steps = []
    current = evaluate([])
    steps.append(
        {
            "step": 0,
            "action": "core only",
            "metrics": current,
            "candidates": [],
        }
    )

    while len(picked) < MAX_SLEEVES:
        options = []
        blocked = []
        for candidate in candidates:
            ticker = candidate["ticker"]
            if ticker in picked_tickers:
                continue
            blocked_by = [
                other for other in picked_tickers
                if abs(correlation[ticker][other]) > CORRELATION_LIMIT
            ]
            if blocked_by:
                blocked.append({"ticker": ticker, "correlated_with": blocked_by})
                continue
            trial = evaluate(picked + [lane(candidate["idea"], ticker)])
            options.append(
                {
                    "idea": candidate["idea"],
                    "ticker": ticker,
                    "metrics": trial,
                    "improvement": round(
                        trial["return_per_drawdown"] - current["return_per_drawdown"], 4
                    ),
                }
            )
        if not options:
            steps.append(
                {"step": len(picked) + 1, "action": "stop: no eligible candidates",
                 "candidates": [], "blocked": blocked}
            )
            break
        best = max(options, key=lambda item: item["improvement"])
        if best["improvement"] <= 0:
            steps.append(
                {"step": len(picked) + 1, "action": "stop: no improvement",
                 "candidates": options, "blocked": blocked}
            )
            break
        picked.append(lane(best["idea"], best["ticker"]))
        picked_tickers.append(best["ticker"])
        current = best["metrics"]
        steps.append(
            {
                "step": len(picked),
                "action": f"add {best['idea']} {best['ticker']}",
                "metrics": current,
                "candidates": options,
                "blocked": blocked,
            }
        )

    corr_table = {
        item["ticker"]: {
            other["ticker"]: round(correlation[item["ticker"]][other["ticker"]], 4)
            for other in candidates
        }
        for item in candidates
    }
    chosen = [
        {"idea": lane_data["name"].rsplit("_", 1)[0], "ticker": lane_data["ticker"]}
        for lane_data in picked
    ]
    payload = {
        "selection_window": {"start": S.TRAIN_START, "end": S.TRAIN_END},
        "starting_core": "QQQ/GLD 200-day switch at 100% invested",
        "rules": {
            "max_sleeves": MAX_SLEEVES,
            "one_sleeve_per_ticker": True,
            "correlation_limit": CORRELATION_LIMIT,
            "sleeve_size": SLEEVE_SIZE,
            "margin_allowed": True,
        },
        "steps": steps,
        "chosen_sleeves": chosen,
        "correlation": corr_table,
        "candidate_correlation": corr_table,
        "final_training_metrics": current,
    }
    OUTPUT.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    print(f"core ratio={steps[0]['metrics']['return_per_drawdown']}")
    for step in steps[1:]:
        print(f"  step {step['step']}: {step['action']} ratio={step.get('metrics', {}).get('return_per_drawdown')}")
        for option in step["candidates"]:
            print(f"    option {option['ticker']}: improvement={option['improvement']}")
        for item in step.get("blocked", []):
            print(f"    blocked {item['ticker']}: correlated with {item['correlated_with']}")
    print(f"chosen: {chosen}")
    print(f"final training metrics: {current}")
    print(f"selection: {OUTPUT}")


if __name__ == "__main__":
    main()
