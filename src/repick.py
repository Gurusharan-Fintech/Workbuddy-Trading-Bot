"""Repick sleeves as of any date, using only data available on that date.

The routine relabels assets on a two-year window, reruns the Stage 4 gates with
shorter trade minimums, requires profit on the most recent one-year window,
ranks survivors by return per drawdown, and fills up to three slots. Failed
candidates never backfill an empty slot.
"""

from __future__ import annotations

import argparse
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
from label_engine import compute_labels  # noqa: E402
from signals import make_breakout_signals, make_dip_signals  # noqa: E402

PRICES = ROOT / "data" / "study_prices.csv"
LINEUPS = ROOT / "results" / "repick_lineups.json"
PROOF = ROOT / "results" / "repick_proof.json"

PICK_YEARS = 2
CHECK_YEARS = 1
MAX_SLOTS = 3
CORRELATION_LIMIT = 0.6
MIN_TRADES = {"dip_buy": 10, "breakout": 4}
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


def load_frames(path: Path = PRICES) -> dict[str, pd.DataFrame]:
    study = pd.read_csv(path, parse_dates=["date"])
    return {
        field: study.pivot(index="date", columns="ticker", values=field).sort_index()
        for field in ("open", "high", "low", "close")
    }


def signal_factory(idea: str, ticker: str, frames: dict, overrides: dict | None = None):
    params = overrides or {}
    if idea == "dip_buy":
        return make_dip_signals(ticker, frames, **params)
    if idea == "breakout":
        return make_breakout_signals(ticker, frames, **params)
    raise ValueError(f"unknown idea: {idea}")


def profit_factor(trades) -> float:
    wins = sum(trade.net_return for trade in trades if trade.net_return > 0)
    losses = sum(trade.net_return for trade in trades if trade.net_return < 0)
    return wins / abs(losses) if losses < 0 else (float("inf") if wins > 0 else 0.0)


def window_metrics(frames: dict, end, index, signal_fn) -> dict:
    signals = signal_fn(frames["close"].loc[:end]).loc[index]
    result = run_backtest(
        frames["open"].loc[index],
        frames["close"].loc[index],
        frames["high"].loc[index],
        frames["low"].loc[index],
        signals,
    )
    equity = result["equity"]
    drawdown = float((equity / equity.cummax() - 1.0).min())
    total_return = result["final_equity"] / S.STARTING_CAPITAL - 1.0
    return {
        "return": total_return,
        "max_drawdown": drawdown,
        "return_per_drawdown": (
            total_return / abs(drawdown) if drawdown < 0 else (total_return if total_return > 0 else 0.0)
        ),
        "trades": len(result["trades"]),
        "profit_factor": profit_factor(result["trades"]),
    }


def pick_lineup(as_of, frames: dict) -> dict:
    """Choose a lineup using only bars at or before ``as_of``."""
    cutoff = pd.Timestamp(as_of)
    visible_index = frames["close"].index[frames["close"].index <= cutoff]
    if len(visible_index) == 0:
        raise ValueError(f"no data at or before {as_of}")
    end = visible_index[-1]

    pick_start = end - pd.DateOffset(years=PICK_YEARS)
    check_start = end - pd.DateOffset(years=CHECK_YEARS)
    pick_index = visible_index[visible_index >= pick_start]
    check_index = visible_index[visible_index >= check_start]
    if len(pick_index) < 220 or len(check_index) < 30:
        raise ValueError(f"not enough history for pick at {end.date()}")

    labelled = compute_labels(frames["close"], pick_index[0], end)
    correlation = labelled["correlation"]
    gate_counts = {
        "pairs": 0, "label_fit": 0, "pick_profit": 0, "enough_trades": 0,
        "profit_factor": 0, "neighbors": 0, "check_profit": 0,
    }
    survivors = []

    for ticker in S.SLEEVE_TICKERS:
        for idea in ("dip_buy", "breakout"):
            gate_counts["pairs"] += 1
            if not labelled["tickers"][ticker][FIT_LABEL[idea]]:
                continue
            gate_counts["label_fit"] += 1
            base = window_metrics(frames, end, pick_index, signal_factory(idea, ticker, frames))
            if base["return"] <= 0:
                continue
            gate_counts["pick_profit"] += 1
            if base["trades"] < MIN_TRADES[idea]:
                continue
            gate_counts["enough_trades"] += 1
            if base["profit_factor"] < 1.3:
                continue
            gate_counts["profit_factor"] += 1
            neighbor_returns = {
                name: window_metrics(
                    frames, end, pick_index, signal_factory(idea, ticker, frames, overrides)
                )["return"]
                for name, overrides in NEIGHBORS[idea]
            }
            if not all(value > 0 for value in neighbor_returns.values()):
                continue
            gate_counts["neighbors"] += 1
            check = window_metrics(frames, end, check_index, signal_factory(idea, ticker, frames))
            if check["return"] <= 0:
                continue
            gate_counts["check_profit"] += 1
            survivors.append(
                {
                    "idea": idea,
                    "ticker": ticker,
                    "pick_return": round(base["return"], 6),
                    "pick_trades": base["trades"],
                    "pick_profit_factor": (
                        round(base["profit_factor"], 4)
                        if np.isfinite(base["profit_factor"]) else "inf"
                    ),
                    "check_return": round(check["return"], 6),
                    "check_max_drawdown": round(check["max_drawdown"], 6),
                    "rank": round(check["return_per_drawdown"], 6),
                    "neighbor_returns": {k: round(v, 6) for k, v in neighbor_returns.items()},
                }
            )

    survivors.sort(key=lambda item: (-item["rank"], item["ticker"], item["idea"]))
    picks = []
    used_tickers = set()
    skipped = []
    for item in survivors:
        if len(picks) >= MAX_SLOTS:
            break
        ticker = item["ticker"]
        if ticker in used_tickers:
            skipped.append({"ticker": ticker, "idea": item["idea"], "reason": "duplicate_ticker"})
            continue
        conflicts = [
            other["ticker"] for other in picks
            if abs(correlation[ticker][other["ticker"]]) > CORRELATION_LIMIT
        ]
        if conflicts:
            skipped.append(
                {"ticker": ticker, "idea": item["idea"], "reason": "correlation", "with": conflicts}
            )
            continue
        picks.append({key: item[key] for key in (
            "idea", "ticker", "rank", "check_return", "check_max_drawdown",
            "pick_return", "pick_trades", "pick_profit_factor",
        )})
        used_tickers.add(ticker)

    return {
        "as_of_requested": str(pd.Timestamp(as_of).date()),
        "as_of_used": str(end.date()),
        "pick_window": [str(pick_index[0].date()), str(end.date())],
        "check_window": [str(check_index[0].date()), str(end.date())],
        "picks": picks,
        "survivors": survivors,
        "gate_counts": gate_counts,
        "skipped": skipped,
        "slots": MAX_SLOTS,
        "empty_slots": MAX_SLOTS - len(picks),
    }


def prove_no_lookahead(frames: dict, as_of="2024-03-31") -> dict:
    full = pick_lineup(as_of, frames)
    cut_frames = {key: frame.loc[:as_of] for key, frame in frames.items()}
    cut = pick_lineup(as_of, cut_frames)
    match = full["picks"] == cut["picks"] and full["as_of_used"] == cut["as_of_used"]
    return {
        "as_of": as_of,
        "as_of_used": full["as_of_used"],
        "full_data_lineup": full["picks"],
        "cut_data_lineup": cut["picks"],
        "match": match,
    }


def quarter_ends(start="2024-03-31", end="2026-09-30") -> list[pd.Timestamp]:
    return list(pd.date_range(start, end, freq="QE"))


def save_lineups(frames: dict) -> dict:
    lineups = []
    for quarter_end in quarter_ends():
        result = pick_lineup(quarter_end, frames)
        lineups.append(
            {
                "quarter_end": str(pd.Timestamp(quarter_end).date()),
                "as_of_used": result["as_of_used"],
                "picks": result["picks"],
                "gate_counts": result["gate_counts"],
                "empty_slots": result["empty_slots"],
            }
        )
    payload = {
        "method": {
            "pick_window_years": PICK_YEARS,
            "check_window_years": CHECK_YEARS,
            "min_trades": MIN_TRADES,
            "correlation_limit": CORRELATION_LIMIT,
            "max_slots": MAX_SLOTS,
            "empty_slots_never_backfilled": True,
        },
        "lineups": lineups,
    }
    LINEUPS.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return payload


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--as-of", default=None)
    parser.add_argument("--prove", action="store_true")
    parser.add_argument("--lineups", action="store_true")
    args = parser.parse_args()
    frames = load_frames()

    if args.prove:
        proof = prove_no_lookahead(frames)
        PROOF.write_text(json.dumps(proof, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(proof, indent=2))
        if not proof["match"]:
            raise SystemExit("look-ahead detected: lineups differ")
        return
    if args.lineups:
        payload = save_lineups(frames)
        for item in payload["lineups"]:
            print(item["quarter_end"], [p["ticker"] for p in item["picks"]], "empty", item["empty_slots"])
        return
    if args.as_of:
        result = pick_lineup(args.as_of, frames)
        print(json.dumps(result, indent=2))
        return
    parser.print_help()


if __name__ == "__main__":
    main()
