"""Backtest the rolling repick routine once, with dynamic sleeve lanes.

At each quarter end the new lineup takes effect at the next open. Dropped
sleeves sell then; new sleeves wait for their own buy signal; retained sleeves
keep their existing trades. The comparison uses 2025 onward only.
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
from account_engine import AccountTrade, account_metrics  # noqa: E402
from repick import load_frames, signal_factory  # noqa: E402
from signals import trend_switch_signals  # noqa: E402

LINEUPS = ROOT / "results" / "repick_lineups.json"
OUTPUT = ROOT / "results" / "repick_backtest.json"
CORE_RESULT = ROOT / "results" / "locked_test.json"
STAGE5_RESULT = ROOT / "results" / "account_locked.json"
SLEEVE_SIZE = 0.20


def metrics_from_curve(curve: list[dict], trades: int | None = None) -> dict:
    values = [item.get("value", item.get("equity")) for item in curve]
    equity = pd.Series(values)
    final = float(equity.iloc[-1])
    drawdown = float((equity / equity.cummax() - 1.0).min())
    total_return = final / S.STARTING_CAPITAL - 1.0
    return {
        "final_equity": round(final, 2),
        "total_return": round(total_return, 6),
        "max_drawdown": round(drawdown, 6),
        "return_per_drawdown": round(total_return / abs(drawdown), 4) if drawdown < 0 else None,
        "trades": trades,
    }


def changes_from_lineups(payload: dict) -> list[tuple[pd.Timestamp, list[dict]]]:
    changes = []
    for item in payload["lineups"]:
        changes.append(
            (
                pd.Timestamp(item["as_of_used"]),
                [(pick["idea"], pick["ticker"]) for pick in item["picks"]],
            )
        )
    return sorted(changes)


def run_rolling_account(frames: dict, changes: list, start: str, end: str) -> dict:
    index = frames["close"].loc[start:end].index
    opens, highs, lows, closes = (
        frames["open"].loc[index], frames["high"].loc[index],
        frames["low"].loc[index], frames["close"].loc[index],
    )
    core_signals = trend_switch_signals(frames["close"]).loc[index]

    cash = float(S.STARTING_CAPITAL)
    last_equity = float(cash)
    core = {"position": None, "pending": None}
    sleeve_lanes: dict[tuple[str, str], dict] = {}
    equity = pd.Series(index=index, dtype=float)
    borrowed = pd.Series(index=index, dtype=float)
    holdings = {lane: [] for lane in ["core"]}
    trades: list[AccountTrade] = []

    # Initial lineup is the most recent one already in effect before the start.
    initial = []
    for change_date, lineup in changes:
        if change_date < index[0]:
            initial = lineup
    for idea, ticker in initial:
        signals = signal_factory(idea, ticker, frames)(frames["close"]).loc[index]
        sleeve_lanes[(idea, ticker)] = {
            "position": None, "pending": None, "signals": signals,
            "first_signal": index[0],
        }
    holdings.update({f"{idea}_{ticker}": [] for idea, ticker in sleeve_lanes})

    change_map = {}
    for change_date, lineup in changes:
        if index[0] < change_date < index[-1]:
            following = index[index > change_date]
            if len(following):
                change_map[following[0]] = lineup

    def sell(state: dict, price: float, date: str, reason: str, lane_name: str) -> None:
        nonlocal cash
        position = state["position"]
        proceeds = position["shares"] * price
        cash += proceeds - proceeds * S.COST_RATE
        trades.append(
            AccountTrade(
                lane=lane_name,
                ticker=position["ticker"],
                entry_date=position["entry_date"],
                exit_date=date,
                entry_price=position["entry_price"],
                exit_price=price,
                shares=position["shares"],
                net_return=(price * (1 - S.COST_RATE))
                / (position["entry_price"] * (1 + S.COST_RATE)) - 1.0,
                exit_reason=reason,
            )
        )
        state["position"] = None

    def execute(state: dict, lane_name: str, i: int, label: str) -> None:
        nonlocal cash
        pending = state["pending"]
        if pending is None:
            return
        target = pending["target"]
        current = state["position"]["ticker"] if state["position"] else None
        if target != current:
            if state["position"] is not None:
                sell(state, float(opens.iloc[i][current]), label, "signal", lane_name)
            if target in opens.columns and np.isfinite(opens.iloc[i][target]):
                price = float(opens.iloc[i][target])
                notional = last_equity * pending["size"]
                if notional > 0 and price > 0:
                    shares = notional / price
                    cash -= notional + notional * S.COST_RATE
                    stop = pending["stop_loss"]
                    state["position"] = {
                        "ticker": target, "shares": shares, "entry_price": price,
                        "entry_date": label,
                        "stop": price * (1 - stop) if stop is not None else None,
                    }
        state["pending"] = None

    for i, date in enumerate(index):
        label = str(date.date()) if hasattr(date, "date") else str(date)

        if date in change_map:
            wanted = set(change_map[date])
            existing = set(sleeve_lanes)
            for key in sorted(existing - wanted):
                state = sleeve_lanes[key]
                if state["position"] is not None:
                    ticker = state["position"]["ticker"]
                    sell(state, float(opens.iloc[i][ticker]), label, "lineup_change", f"{key[0]}_{key[1]}")
                del sleeve_lanes[key]
            for key in sorted(wanted - existing):
                signals = signal_factory(key[0], key[1], frames)(frames["close"]).loc[index]
                sleeve_lanes[key] = {
                    "position": None, "pending": None, "signals": signals,
                    "first_signal": index[i + 1] if i + 1 < len(index) else date,
                }
            for key in wanted:
                holdings.setdefault(f"{key[0]}_{key[1]}", [None] * i)

        execute(core, "core", i, label)
        for key, state in sleeve_lanes.items():
            execute(state, f"{key[0]}_{key[1]}", i, label)

        for key, state in sleeve_lanes.items():
            position = state["position"]
            if position is None or position["stop"] is None:
                continue
            ticker = position["ticker"]
            bar_open = float(opens.iloc[i][ticker])
            bar_low = float(lows.iloc[i][ticker])
            if bar_open <= position["stop"]:
                sell(state, bar_open, label, "stop_gap", f"{key[0]}_{key[1]}")
            elif bar_low <= position["stop"]:
                sell(state, position["stop"], label, "stop", f"{key[0]}_{key[1]}")

        total = cash
        if core["position"] is not None:
            total += core["position"]["shares"] * float(closes.iloc[i][core["position"]["ticker"]])
        holdings["core"].append(core["position"]["ticker"] if core["position"] else None)
        for key, state in sleeve_lanes.items():
            name = f"{key[0]}_{key[1]}"
            if state["position"] is not None:
                total += state["position"]["shares"] * float(closes.iloc[i][state["position"]["ticker"]])
            holdings.setdefault(name, [None] * i).append(
                state["position"]["ticker"] if state["position"] else None
            )
        equity.iloc[i] = total
        borrowed.iloc[i] = max(0.0, -cash)
        last_equity = total

        if date in core_signals.index:
            row = core_signals.loc[date]
            core["pending"] = {"target": row.get("target"), "size": 1.0, "stop_loss": None}
        for key, state in sleeve_lanes.items():
            if date < state["first_signal"] or date not in state["signals"].index:
                continue
            row = state["signals"].loc[date]
            stop = row.get("stop_loss")
            state["pending"] = {
                "target": row.get("target"),
                "size": SLEEVE_SIZE,
                "stop_loss": None if stop is None or pd.isna(stop) else float(stop),
            }

    for name in holdings:
        holdings[name] = (holdings[name] + [None] * len(index))[: len(index)]
    return {
        "equity": equity,
        "borrowed": borrowed,
        "holdings": pd.DataFrame(holdings, index=index),
        "trades": trades,
        "metrics": account_metrics(equity, trades, S.STARTING_CAPITAL),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run-2024", action="store_true")
    args = parser.parse_args()
    frames = load_frames()
    lineups = json.loads(LINEUPS.read_text(encoding="utf-8"))
    changes = changes_from_lineups(lineups)

    if args.dry_run_2024:
        result = run_rolling_account(frames, changes, "2024-01-02", "2024-12-31")
        print(f"DRY RUN 2024: {result['metrics']}")
        print(f"lanes: {list(result['holdings'].columns)}")
        return

    if OUTPUT.exists():
        raise RuntimeError(f"rolling repick locked run already exists at {OUTPUT}")

    result = run_rolling_account(frames, changes, S.TEST_START, S.TEST_END)
    core_curve = json.loads(CORE_RESULT.read_text(encoding="utf-8"))["equity_curve"]
    stage5_curve = json.loads(STAGE5_RESULT.read_text(encoding="utf-8"))["base"]["equity_curve"]
    payload = {
        "run_once": True,
        "window": [S.TEST_START, S.TEST_END],
        "sessions": len(result["equity"]),
        "rolling": {
            "metrics": result["metrics"],
            "equity_curve": [
                {"date": str(date.date()), "value": round(float(value), 2)}
                for date, value in result["equity"].items()
            ],
            "borrowed": [
                {"date": str(date.date()), "value": round(float(value), 2)}
                for date, value in result["borrowed"].items()
            ],
            "trades": [
                {
                    "lane": trade.lane, "ticker": trade.ticker,
                    "entry_date": trade.entry_date, "exit_date": trade.exit_date,
                    "net_return": round(trade.net_return, 6), "exit_reason": trade.exit_reason,
                }
                for trade in result["trades"]
            ],
        },
        "core_only": {
            "metrics": metrics_from_curve(core_curve, 8),
            "equity_curve": core_curve,
        },
        "stage5_sleeves": {
            "metrics": metrics_from_curve(stage5_curve),
            "equity_curve": stage5_curve,
        },
    }
    temp = OUTPUT.with_suffix(".tmp")
    temp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    temp.replace(OUTPUT)
    print(f"rolling: {result['metrics']}")
    print(f"core alone: {payload['core_only']['metrics']}")
    print(f"stage 5: {payload['stage5_sleeves']['metrics']}")
    print(f"result written once: {OUTPUT}")


if __name__ == "__main__":
    main()
