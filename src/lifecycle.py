"""Sleeve lifecycle checks, statuses, rotation, and change logging.

This module never defines trading rules. It reads config/signals.py through the
live bot and uses saved test results for kill lines. Human-only files are read
but never written by this module.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "config"))
import settings as S  # noqa: E402
from account_engine import run_account  # noqa: E402
from signals import make_breakout_signals, make_dip_signals, trend_switch_signals  # noqa: E402

LIFECYCLE = ROOT / "config" / "lifecycle.json"
ACCOUNT = ROOT / "config" / "account.json"
REMOVALS = ROOT / "config" / "removal_reasons.json"
CHANGE_LOG = ROOT / "config" / "lifecycle_change_log.json"
FUNNEL = ROOT / "reports" / "sleeve_funnel.csv"
PRICES = ROOT / "data" / "study_prices.csv"
SELECTION = ROOT / "results" / "account_selection.json"
DRY_RESULT = ROOT / "results" / "lifecycle_rotation_dry.json"


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def append_change(event: dict, mode: str = "dry") -> dict:
    record = {
        "time": datetime.now(timezone.utc).isoformat(),
        **event,
        "applied": mode == "real",
    }
    if mode == "real":
        log = load_json(CHANGE_LOG)
        log.setdefault("events", []).append(record)
        write_json(CHANGE_LOG, log)
    return record


def live_sleeves() -> list[dict]:
    account = load_json(ACCOUNT)["account"]
    return [item for item in account["sleeves"] if item.get("enabled", True)]


def all_sleeves() -> list[dict]:
    return load_json(ACCOUNT)["account"]["sleeves"]


def bench() -> list[dict]:
    live = {item["ticker"] for item in all_sleeves()}
    funnel = pd.read_csv(FUNNEL)
    rows = []
    for _, row in funnel.iterrows():
        if not bool(row.get("gate_neighbors", False)):
            continue
        if row["ticker"] in live:
            continue
        rows.append(
            {
                "ticker": row["ticker"],
                "idea": row["idea"],
                "training_return": float(row["training_return"]),
                "trades": int(row["trades"]),
                "profit_factor": float(row["profit_factor"]),
            }
        )
    return rows


def removal_entries() -> list[dict]:
    payload = load_json(REMOVALS)
    return payload.get("entries", [])


def signal_fn(idea: str, ticker: str, frames: dict):
    if idea == "dip_buy":
        return make_dip_signals(ticker, frames)
    return make_breakout_signals(ticker, frames)


def load_frames() -> dict[str, pd.DataFrame]:
    prices = pd.read_csv(PRICES, parse_dates=["date"])
    return {
        field: prices.pivot(index="date", columns="ticker", values=field).sort_index()
        for field in ("open", "high", "low", "close")
    }


def sleeve_statuses(state: dict, snapshot: dict) -> dict:
    """Return lifecycle status without removing anything automatically."""
    lifecycle = load_json(LIFECYCLE)
    status_cfg = lifecycle["statuses"]
    trade_cfg = lifecycle["trade_rate"]
    removed = {entry.get("ticker") for entry in removal_entries()}
    live_counts = state.get("live_trade_counts", {})
    live_days = state.get("live_days", 0)
    statuses = {}
    for sleeve in live_sleeves():
        ticker = sleeve["ticker"]
        line = lifecycle["sleeves"][ticker]["kill_line"]
        drawdown = float(state.get("sleeve_drawdowns", {}).get(ticker, 0.0))
        live_trades = int(live_counts.get(ticker, 0))
        if ticker in removed or drawdown <= line:
            status = "out"
        elif drawdown <= line / 2 or live_trades < 5:
            status = "watch"
        elif live_days >= trade_cfg["minimum_live_days"]:
            tested = lifecycle["sleeves"][ticker]["tested_trades"]
            years = 660 / 252
            expected_low = tested / years * trade_cfg["low_multiple"]
            expected_high = tested / years * trade_cfg["high_multiple"]
            status = "review"
        else:
            status = "keep"
        statuses[ticker] = {
            "status": status,
            "drawdown": round(drawdown, 6),
            "kill_line": line,
            "live_trades": live_trades,
            "reason": status_cfg[status],
        }
    return statuses


def check_lifecycle(
    state: dict, snapshot: dict, as_of: str, mode: str = "dry",
    send_alert=None,
) -> dict:
    """Run immediately after broker reconciliation in the evening routine."""
    lifecycle = load_json(LIFECYCLE)
    if state.get("last_lifecycle_date") != as_of:
        state["live_days"] = int(state.get("live_days", 0)) + 1
        state["last_lifecycle_date"] = as_of
    actions = []
    core_alert = False
    account = load_json(ACCOUNT)
    account_changed = False

    core_drawdown = 0.0
    high_water = float(state.get("equity_high_water", snapshot["equity"]))
    if high_water > 0:
        core_drawdown = float(snapshot["equity"]) / high_water - 1.0
    if core_drawdown <= lifecycle["core"]["alert_line"]:
        core_alert = True
        state["core_alert_active"] = True
        message = (
            f"CORE ALERT: live drawdown {core_drawdown:.2%} crossed "
            f"{lifecycle['core']['alert_line']:.2%}; new sleeve trades are stopped. "
            "Only a human may change the core rule."
        )
        actions.append({"action": "core_alert", "message": message})
        if send_alert is not None:
            send_alert(message, telegram=(mode == "real"))

    frames = load_frames()
    close = frames["close"]
    price_date = pd.Timestamp(as_of)
    if price_date not in close.index:
        candidates = close.index[close.index <= price_date]
        if len(candidates) == 0:
            return {
                "pass": True, "core_drawdown": round(core_drawdown, 6),
                "core_alert": core_alert, "actions": actions,
                "statuses": sleeve_statuses(state, snapshot),
                "note": "no price row available for lifecycle price check",
            }
        price_date = candidates[-1]

    drawdowns = state.setdefault("sleeve_drawdowns", {})
    for sleeve in copy.deepcopy(live_sleeves()):
        ticker = sleeve["ticker"]
        if ticker not in close.columns:
            continue
        price = float(close.loc[price_date, ticker])
        tracking = state.setdefault("sleeve_tracking", {}).setdefault(
            ticker, {"start": str(price_date.date()), "high_water": price}
        )
        tracking["high_water"] = max(float(tracking["high_water"]), price)
        drawdown = price / tracking["high_water"] - 1.0
        drawdowns[ticker] = round(drawdown, 6)
        line = lifecycle["sleeves"][ticker]["kill_line"]
        if drawdown <= line:
            for item in account["account"]["sleeves"]:
                if item["ticker"] == ticker:
                    item["enabled"] = False
            account_changed = True
            current_holding = int(snapshot.get("positions", {}).get(ticker, 0))
            sleeve_price = float(close.loc[price_date, ticker])
            sleeve_qty = 0
            if sleeve_price > 0:
                sleeve_qty = min(
                    current_holding,
                    int((float(snapshot["equity"]) * float(sleeve["size"])) // sleeve_price),
                )
            if sleeve_qty > 0:
                state.setdefault("forced_exits", {})[ticker] = sleeve_qty
            event = append_change(
                {
                    "type": "sleeve_killed",
                    "ticker": ticker,
                    "reason": "crossed kill line",
                    "drawdown": round(drawdown, 6),
                    "kill_line": line,
                    "as_of": as_of,
                    "effect": "disabled in account.json; sell sleeve portion at next open",
                    "forced_exit_qty": sleeve_qty,
                },
                mode,
            )
            message = (
                f"SLEEP KILL LINE: {ticker} drawdown {drawdown:.2%} crossed {line:.2%}; "
                "sleeve disabled and queued for sale at next open."
            ).replace("SLEEP", "SLEEVE")
            actions.append({"action": "sleeve_killed", "ticker": ticker, "message": message, "event": event})
            if send_alert is not None:
                send_alert(message, telegram=(mode == "real"))

    if account_changed and mode == "real":
        write_json(ACCOUNT, account)
        account_hash = hashlib.sha256(ACCOUNT.read_bytes()).hexdigest()
        state.setdefault("source_hashes", {})["account"] = account_hash

    return {
        "pass": True,
        "core_drawdown": round(core_drawdown, 6),
        "core_alert": core_alert,
        "actions": actions,
        "statuses": sleeve_statuses(state, snapshot),
        "changed_rules": account_changed and mode == "real",
    }


def candidate_ratio(ticker: str, idea: str, replace: str) -> dict:
    """Compare account return per drawdown on training data only."""
    frames = load_frames()
    close = frames["close"]
    index = close.loc[S.TRAIN_START:S.TRAIN_END].index
    account = load_json(ACCOUNT)["account"]
    lanes = [
        {
            "name": "core",
            "kind": "core",
            "signals": trend_switch_signals(close).loc[index],
        }
    ]
    for sleeve in account["sleeves"]:
        if not sleeve.get("enabled", True):
            continue
        candidate = (
            {"idea": idea, "ticker": ticker, "size": sleeve["size"]}
            if sleeve["ticker"] == replace
            else sleeve
        )
        signals = signal_fn(candidate["idea"], candidate["ticker"], frames)(close).loc[index]
        lanes.append(
            {
                "name": f"{candidate['idea']}_{candidate['ticker']}",
                "kind": "sleeve",
                "signals": signals,
            }
        )
    result = run_account(frames, lanes, sleeve_size=0.20)
    return result["metrics"]


def rotate(ticker: str, replace: str | None = None, mode: str = "dry") -> dict:
    """Queue a sleeve rotation for the next evening run when all checks pass."""
    account = load_json(ACCOUNT)["account"]
    live = [item for item in account["sleeves"] if item.get("enabled", True)]
    live_tickers = [item["ticker"] for item in live]
    candidate_rows = [item for item in bench() if item["ticker"] == ticker]
    problems = []
    if not candidate_rows:
        problems.append("ticker is not on the passed-gate bench")
    if ticker in live_tickers:
        problems.append("ticker is already live")
    if ticker in {account["core"]["engine"], account["core"]["safe"], S.CASH_TICKER}:
        problems.append("ticker is the core engine, safe asset, or cash")

    correlation = load_json(ROOT / "config" / "labels.json")["correlation"]
    core_tickers = [account["core"]["engine"], account["core"]["safe"]]
    correlations = {
        other: round(correlation[ticker][other], 6)
        for other in core_tickers + live_tickers
        if other in correlation and other != ticker
    }
    for other, value in correlations.items():
        if abs(value) > 0.6:
            problems.append(f"correlation with {other} is {value:.3f}")

    if replace is None:
        replace = live_tickers[-1] if live_tickers else ""
    if replace not in live_tickers:
        problems.append(f"replacement ticker {replace} is not live")

    current_ratio = load_json(SELECTION)["final_training_metrics"]["return_per_drawdown"]
    candidate_metrics = None
    if candidate_rows:
        candidate_metrics = candidate_ratio(ticker, candidate_rows[0]["idea"], replace)
        if candidate_metrics["return_per_drawdown"] < current_ratio:
            problems.append(
                f"candidate return per drawdown {candidate_metrics['return_per_drawdown']} "
                f"is below current {current_ratio}"
            )

    result = {
        "mode": mode,
        "ticker": ticker,
        "replace": replace,
        "correlations": correlations,
        "current_return_per_drawdown": current_ratio,
        "candidate_metrics": candidate_metrics,
        "pass": not problems,
        "problems": problems,
        "effect": "queued for next evening run" if mode == "real" and not problems else "no change",
    }
    if mode == "real" and not problems:
        result["event"] = append_change(
            {
                "type": "rotation_queued",
                "ticker": ticker,
                "replace": replace,
                "correlations": correlations,
                "candidate_metrics": candidate_metrics,
                "effective": "next_evening_run",
            },
            mode,
        )
    return result


def apply_pending(state: dict, mode: str = "dry") -> dict:
    """Apply queued rotations at the start of the next evening lifecycle check."""
    log = load_json(CHANGE_LOG)
    applied = []
    for event in log.get("events", []):
        if event.get("type") != "rotation_queued" or event.get("applied_on"):
            continue
        account = load_json(ACCOUNT)
        for sleeve in account["account"]["sleeves"]:
            if sleeve["ticker"] == event["replace"]:
                sleeve["ticker"] = event["ticker"]
                sleeve["idea"] = next(
                    row["idea"] for row in bench() if row["ticker"] == event["ticker"]
                )
        if mode == "real":
            write_json(ACCOUNT, account)
            event["applied_on"] = datetime.now(timezone.utc).isoformat()
            write_json(CHANGE_LOG, log)
        applied.append(event)
    return {"applied": applied, "mode": mode}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["status", "rotate", "bench"])
    parser.add_argument("--ticker", default=None)
    parser.add_argument("--replace", default=None)
    parser.add_argument("--real", action="store_true")
    args = parser.parse_args()
    mode = "real" if args.real else "dry"
    if args.command == "status":
        payload = {
            "lines": load_json(LIFECYCLE),
            "statuses": sleeve_statuses({}, {"equity": 0, "positions": {}}),
            "bench": bench(),
            "removal_reasons": load_json(REMOVALS),
        }
    elif args.command == "bench":
        payload = {"bench": bench()}
    else:
        if not args.ticker:
            parser.error("--ticker is required for rotate")
        payload = rotate(args.ticker, args.replace, mode)
    print(json.dumps(payload, indent=2, default=str))


if __name__ == "__main__":
    main()
