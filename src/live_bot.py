"""Live trading bot for the QQQ/GLD core plus dip-buy sleeves.

Rule logic is never defined here: every signal comes from config/signals.py.
Dry runs never place orders and never write files. Real runs require paper mode
and a New York evening time window.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
from alpaca.trading.client import TradingClient
from alpaca.trading.enums import OrderSide, QueryOrderStatus, TimeInForce
from alpaca.trading.requests import (
    GetOrdersRequest,
    LimitOrderRequest,
    MarketOrderRequest,
    StopOrderRequest,
)
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "config"))
sys.path.insert(0, str(ROOT / "src"))
import settings as S  # noqa: E402
from account_engine import AccountTrade  # noqa: E402
import lifecycle  # noqa: E402
from signals import make_breakout_signals, make_dip_signals, trend_switch_signals  # noqa: E402

CONFIG = ROOT / "config" / "live.json"
ACCOUNT = ROOT / "config" / "account.json"
SIGNALS = ROOT / "config" / "signals.py"
STUDY_PRICES = ROOT / "data" / "study_prices.csv"
STOP_PCT = {"dip_buy": 0.08, "breakout": 0.10}
BACKTEST_RESULT = ROOT / "results" / "account_locked.json"


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def client() -> TradingClient:
    env = dotenv_values(ROOT / ".env")
    return TradingClient(
        env["ALPACA_API_KEY"], env["ALPACA_SECRET_KEY"], paper=True
    )


def broker_snapshot(trading_client: TradingClient) -> dict:
    account = trading_client.get_account()
    position_rows = list(trading_client.get_all_positions())
    positions = {position.symbol: int(position.qty) for position in position_rows}
    position_prices = {
        str(position.symbol): float(getattr(position, "current_price", 0.0) or 0.0)
        for position in position_rows
    }
    orders = [
        {
            "id": str(order.id),
            "symbol": order.symbol,
            "side": str(getattr(order.side, "value", order.side)),
            "status": str(getattr(order.status, "value", order.status)),
            "type": str(getattr(order.order_type, "value", order.order_type)),
        }
        for order in trading_client.get_orders(
            GetOrdersRequest(status=QueryOrderStatus.OPEN, limit=100)
        )
    ]
    borrowing = (
        bool(getattr(account, "shorting_enabled", False))
        or float(account.buying_power) > float(account.cash)
    )
    return {
        "status": str(getattr(account.status, "value", account.status)),
        "equity": float(account.equity),
        "cash": float(account.cash),
        "buying_power": float(account.buying_power),
        "borrowing_allowed": borrowing,
        "positions": positions,
        "position_prices": position_prices,
        "open_orders": orders,
    }


def investable_capital(snapshot: dict) -> float:
    """Live capital ceiling. Alpaca buying power is not permission to borrow."""
    return min(float(snapshot["equity"]), float(S.STARTING_CAPITAL))


def filled_on(order: object, trade_date: str) -> bool:
    """True when a broker fill happened on ``trade_date`` in New York time."""
    if str(getattr(order.status, "value", getattr(order, "status", ""))) != "filled":
        return False
    filled_at = getattr(order, "filled_at", None)
    if filled_at is None or getattr(order, "filled_avg_price", None) is None:
        return False
    if isinstance(filled_at, str):
        stamp = datetime.fromisoformat(filled_at.replace("Z", "+00:00"))
    else:
        stamp = filled_at
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(ZoneInfo("America/New_York")).date().isoformat() == trade_date


def apply_broker_positions(state: dict, broker_positions: dict[str, int]) -> dict:
    """Set tracked quantities to the broker's actual quantities after fills."""
    holdings = state.setdefault("holdings", {})
    for symbol, qty in broker_positions.items():
        item = holdings.get(symbol)
        if not isinstance(item, dict):
            item = {"sleeve": "sleeve"}
            holdings[symbol] = item
        item["qty"] = int(qty)
    for symbol in [symbol for symbol, item in holdings.items() if int(item.get("qty", 0)) <= 0]:
        del holdings[symbol]
    return state


def order_id(trade_date: str, ticker: str, side: str, sleeve: str) -> str:
    key = f"{trade_date}|{ticker}|{side}|{sleeve}"
    return "lv-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]


def stop_order_id(trade_date: str, ticker: str, side: str, sleeve: str, broker_id: str) -> str:
    """Make one stop ID per broker fill so repeated runs never duplicate stops."""
    key = f"{trade_date}|{ticker}|{side}|{sleeve}|{broker_id}"
    return "lv-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]


def whole_shares(notional: float, price: float) -> int:
    if not math.isfinite(price) or price <= 0 or notional <= 0:
        return 0
    return int(math.floor(notional / price))


def load_frames(path: Path) -> dict[str, pd.DataFrame]:
    prices = pd.read_csv(path, parse_dates=["date"])
    return {
        field: prices.pivot(index="date", columns="ticker", values=field).sort_index()
        for field in ("open", "high", "low", "close")
    }


def download_live_prices(as_of: str | None = None, write: bool = False) -> tuple[dict, str]:
    """Download adjusted bars into a separate live copy; return frames and source."""
    import yfinance as yf

    cached = pd.read_csv(STUDY_PRICES, parse_dates=["date"])
    cached["date"] = cached["date"].dt.date.astype(str)
    last_cached = pd.Timestamp(cached["date"].max())
    requested = pd.Timestamp(as_of or datetime.now().date())
    if requested <= last_cached:
        cached["date"] = pd.to_datetime(cached["date"])
        return _frames_from_long(cached), "cached_study_copy"

    end = (requested + timedelta(days=1)).date().isoformat()
    start = (last_cached + timedelta(days=1)).date().isoformat()
    frame = yf.download(
        S.STUDY_TICKERS,
        start=start,
        end=end,
        auto_adjust=True,
        group_by="ticker",
        threads=True,
        progress=False,
    )
    rows = []
    for ticker in S.STUDY_TICKERS:
        try:
            part = frame.xs(ticker, axis=1, level=0).copy()
        except KeyError:
            continue
        part = part.reindex(columns=["Open", "High", "Low", "Close", "Volume"])
        part = part.loc[(part.index >= start) & (part.index < pd.Timestamp(end))]
        part = part.rename(columns={column: column.lower() for column in part.columns})
        part = part.reset_index().rename(columns={"index": "date", "Date": "date"})
        part.insert(1, "ticker", ticker)
        rows.append(part)
    if not rows:
        raise RuntimeError("live price download returned no rows")
    fresh = pd.concat(rows, ignore_index=True)
    fresh["date"] = pd.to_datetime(fresh["date"]).dt.strftime("%Y-%m-%d")
    clean = pd.concat([cached, fresh], ignore_index=True)
    clean = clean.sort_values(["date", "ticker"])
    market_dates = set(
        clean.loc[(clean["ticker"] == S.MARKET_TICKER) & clean["close"].notna(), "date"]
    )
    clean = clean.loc[clean["date"].isin(market_dates)].copy()
    destination = ROOT / load_json(CONFIG)["data_live"]
    if write:
        destination.parent.mkdir(parents=True, exist_ok=True)
        clean.to_csv(destination, index=False)
    clean["date"] = pd.to_datetime(clean["date"])
    return _frames_from_long(clean), "cached_history_plus_fresh_bars"


def _frames_from_long(prices: pd.DataFrame) -> dict[str, pd.DataFrame]:
    return {
        field: prices.pivot(index="date", columns="ticker", values=field).sort_index()
        for field in ("open", "high", "low", "close")
    }


def compute_targets(frames: dict, as_of: str | None = None) -> dict:
    close = frames["close"]
    cutoff = pd.Timestamp(as_of) if as_of else close.index[-1]
    visible = close.loc[close.index <= cutoff]
    end = visible.index[-1]

    core = trend_switch_signals(close).loc[end]
    core_target = core["target"]
    market = visible[S.MARKET_TICKER]
    average = market.rolling(200, min_periods=200).mean().iloc[-1]
    regime = "risk_on" if market.iloc[-1] > average else "risk_off"

    account = load_json(ACCOUNT)["account"]
    sleeves = []
    for sleeve in account["sleeves"]:
        if not sleeve.get("enabled", True):
            continue
        ticker, idea = sleeve["ticker"], sleeve["idea"]
        fn = (
            make_dip_signals(ticker, frames)
            if idea == "dip_buy"
            else make_breakout_signals(ticker, frames)
        )
        signal = fn(close).loc[end]
        sleeves.append(
            {
                "idea": idea,
                "ticker": ticker,
                "size": sleeve["size"],
                "target": signal["target"],
                "state": "long" if signal["target"] == ticker else "flat",
                "stop_pct": STOP_PCT[idea],
            }
        )
    return {
        "as_of": str(end.date()),
        "regime": regime,
        "core_target": core_target,
        "sleeves": sleeves,
    }


def apply_fed_call(targets: dict, covers_date: str, base: Path = ROOT) -> dict:
    """Apply a saved Fed/AI call only when it explicitly covers the date."""
    result = copy.deepcopy(targets)
    result["fed_applied"] = False
    config = load_json(CONFIG)
    layer = config["fed_layer"]
    if not layer["enabled"]:
        return result
    directory = base / layer["calls_dir"]
    if not directory.exists():
        return result
    for path in sorted(directory.glob("*.json")):
        call = load_json(path)
        if covers_date not in call.get("covered_dates", []):
            continue
        action = call.get("action")
        if action == "set_regime":
            wanted = call["value"]
            result["regime_override"] = wanted
            result["core_target"] = (
                load_json(ACCOUNT)["engine"] if wanted == "risk_on"
                else load_json(ACCOUNT)["safe"]
            )
        elif action == "flatten_sleeves":
            for sleeve in result["sleeves"]:
                sleeve["target"] = None
                sleeve["state"] = "flat"
        result["fed_applied"] = True
        result["fed_call"] = path.name
    return result


def trading_day(as_of: str) -> bool:
    date = pd.Timestamp(as_of)
    if date.weekday() >= 5:
        return False
    from pandas.tseries.holiday import USFederalHolidayCalendar

    holidays = USFederalHolidayCalendar().holidays(
        start=date - pd.Timedelta(days=10), end=date + pd.Timedelta(days=10)
    )
    return date not in holidays


def lock_check(state: dict, write: bool = False) -> dict:
    signals_hash = hashlib.sha256(SIGNALS.read_bytes()).hexdigest()
    account_hash = hashlib.sha256(ACCOUNT.read_bytes()).hexdigest()
    stored = state.get("source_hashes", {})
    if not stored:
        if write:
            state["source_hashes"] = {
                "signals": signals_hash, "account": account_hash
            }
        return {"pass": True, "initialized": True}
    ok = (
        stored.get("signals") == signals_hash
        and stored.get("account") == account_hash
    )
    return {
        "pass": ok,
        "initialized": False,
        "message": "signal source changed; rerun the account test" if not ok else "locked",
    }


def telegram_alert(message: str) -> dict:
    """Send a Telegram message if keys are configured. Never logs key values."""
    env = dotenv_values(ROOT / ".env")
    token, chat = env.get("TELEGRAM_BOT_TOKEN"), env.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        return {"configured": False, "sent": False}
    try:
        import requests

        response = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat, "text": message},
            timeout=10,
        )
        payload = response.json() if response.ok else {}
        return {
            "configured": True,
            "sent": bool(payload.get("ok", False)),
            "message_id": payload.get("result", {}).get("message_id"),
        }
    except Exception as exc:
        return {"configured": True, "sent": False, "error": type(exc).__name__}


def immediate_failure_message(stage: str, error: Exception | str) -> str:
    detail = str(error).replace("\n", " ")[:220]
    return (
        "BOT FAILURE\n"
        f"Stage: {stage}\n"
        f"Detail: {type(error).__name__ if isinstance(error, Exception) else 'error'} {detail}\n"
        "No further action was taken by this tick."
    )


def evening_summary_message(result: dict) -> str:
    targets = result.get("targets") or {}
    limits = result.get("limits") or {}
    regime = targets.get("regime", "unknown")
    line = "above" if regime == "risk_on" else "below"
    core = targets.get("core_target") or "none"
    ai_call = targets.get("fed_call") if targets.get("fed_applied") else "none"
    sleeves = targets.get("sleeves", [])
    queued = result.get("queued_orders", [])
    sleeve_lines = [
        f"{item['ticker']} {item['state']} stop {item['stop_pct']:.0%}" for item in sleeves
    ] or ["none"]
    order_lines = [
        f"{order['side']} {order['qty']} {order['ticker']} ({order['sleeve']})"
        for order in queued
    ] or ["none"]
    return (
        "EVENING SUMMARY\n"
        f"Date: {result.get('as_of')}\n"
        f"Engine (SPY) {line} its 200-day line; regime {regime}.\n"
        f"Tomorrow's core holding: {core}.\n"
        f"Active AI call: {ai_call}.\n"
        "Sleeves: " + "; ".join(sleeve_lines) + ".\n"
        "Queued orders: " + "; ".join(order_lines) + ".\n"
        f"Limits: pause {limits.get('pause_active', False)}, "
        f"bad day {limits.get('bad_day_soft', False) or limits.get('bad_day_hard', False)}, "
        f"borrowing stop {limits.get('borrowing_stop_active', False)}."
    )


def morning_summary_message(result: dict) -> str:
    fills = result.get("fills", [])
    stops = result.get("placed_stops", [])
    restored = result.get("restored_stops", [])
    fill_lines = [
        f"{item['side']} {item['qty']} {item['ticker']} at {item['price']}" for item in fills
    ] or ["none"]
    stop_lines = [
        f"{item['symbol']} at {item['stop_price']}" for item in stops
    ] or ["none"]
    return (
        "MORNING SUMMARY\n"
        f"Date: {result.get('as_of')}\n"
        "Fills: " + "; ".join(fill_lines) + ".\n"
        "Stops placed: " + "; ".join(stop_lines) + ".\n"
        "Stops restored: " + (", ".join(restored) if restored else "none") + "."
    )


def missed_run_message(as_of: str) -> str:
    return (
        "MISSED EVENING RUN\n"
        f"Date: {as_of}\n"
        "No completed evening run was recorded by 11:30pm ET. "
        "No next-open orders were prepared."
    )


def send_alert(message: str, telegram: bool = True) -> dict:
    """Clear console alert plus optional Telegram delivery."""
    print(f"ALERT: {message}")
    delivered = telegram_alert(message) if telegram else {"configured": False, "sent": False}
    return {"message": message, "telegram": delivered}


def is_first_real_run(state: dict) -> bool:
    """The first real run starts with no completed real session in state."""
    return not bool(state.get("first_run_complete", False))


def risk_paths() -> dict:
    risk = load_json(CONFIG).get("risk", {})
    return {
        "pause": ROOT / risk.get("pause_file", "config/pause.flag"),
        "sell_all": ROOT / risk.get("sell_all_file", "config/sell_everything.flag"),
    }


def backtest_worst_drawdown() -> float:
    """Worst drawdown of the saved final backtest, as a negative fraction."""
    if BACKTEST_RESULT.exists():
        payload = load_json(BACKTEST_RESULT)
        value = payload.get("base", {}).get("metrics", {}).get("max_drawdown")
        if value is not None:
            return float(value)
    return -0.180083


def previous_trading_day(as_of: str) -> str:
    """Last trading session before ``as_of``, excluding weekends and holidays."""
    candidate = pd.Timestamp(as_of).date() - timedelta(days=1)
    while not trading_day(candidate.isoformat()):
        candidate -= timedelta(days=1)
    return candidate.isoformat()


def read_limits(state: dict, snapshot: dict, as_of: str, mode: str) -> dict:
    """Compute the three limits. No signal is changed here; only exposure caps."""
    config = load_json(CONFIG)["risk"]
    paths = risk_paths()
    pause_exists = paths["pause"].exists()
    sell_all_exists = paths["sell_all"].exists()

    previous_equity = state.get("last_equity")
    previous_date = state.get("last_equity_date")
    expected_previous = previous_trading_day(as_of)
    comparable = bool(
        previous_equity is not None
        and previous_date == expected_previous
    )
    equity = float(snapshot["equity"])
    if comparable:
        day_change = equity / float(previous_equity) - 1.0
    else:
        day_change = 0.0
    hard_drop = comparable and day_change <= float(config["bad_day_hard"])
    soft_drop = comparable and day_change <= float(config["bad_day_soft"])

    high_water = max(float(state.get("equity_high_water", equity)), equity)
    drawdown = equity / high_water - 1.0
    worst = backtest_worst_drawdown()
    borrowing_stop = bool(state.get("borrowing_stop_active", False))
    if drawdown < worst:
        borrowing_stop = True
    resume_level = worst * float(config["borrowing_resume_fraction"])
    if borrowing_stop and drawdown >= resume_level:
        borrowing_stop = False

    alerts = []
    pause_created = False
    hard_date = state.get("bad_day_hard_alert_date")
    soft_date = state.get("bad_day_soft_alert_date")
    if hard_drop and hard_date != as_of:
        message = (
            f"HARD BAD DAY: account fell {day_change:.2%} on {as_of}; "
            "pause file created, no new sleeve trades or borrowing"
        )
        alerts.append(message)
        if mode == "real":
            paths["pause"].parent.mkdir(parents=True, exist_ok=True)
            paths["pause"].write_text(message + "\n", encoding="utf-8")
            pause_created = True
        pause_exists = True

    if soft_drop and not hard_drop and soft_date != as_of:
        alerts.append(
            f"SOFT BAD DAY: account fell {day_change:.2%} on {as_of}; "
            "new sleeve trades blocked tonight only"
        )

    return {
        "pause_active": bool(pause_exists or pause_created),
        "pause_file": str(paths["pause"]),
        "pause_created": pause_created,
        "sell_all_active": bool(sell_all_exists),
        "sell_all_file": str(paths["sell_all"]),
        "bad_day_change": round(day_change, 6),
        "bad_day_hard": hard_drop,
        "bad_day_soft": bool(soft_drop and not hard_drop),
        "equity_high_water": round(high_water, 2),
        "drawdown": round(drawdown, 6),
        "backtest_worst_drawdown": round(worst, 6),
        "borrowing_stop_active": borrowing_stop,
        "core_alert_active": bool(state.get("core_alert_active", False)),
        "borrowing_resume_level": round(resume_level, 6),
        "alerts": alerts,
    }


def plain_english_control(phrase: str, dry_run: bool = False) -> dict:
    """Create or remove control files and describe the next evening run."""
    text = " ".join(str(phrase).strip().lower().split())
    paths = risk_paths()
    if dry_run:
        if text == "pause the bot":
            action = "would create pause file"
        elif text == "sell everything":
            action = "would create sell-everything file"
        else:
            action = "would remove pause and sell-everything files"
    elif text == "pause the bot":
        paths["pause"].parent.mkdir(parents=True, exist_ok=True)
        paths["pause"].write_text("paused by operator\n", encoding="utf-8")
        action = "created pause file"
    elif text == "sell everything":
        paths["sell_all"].parent.mkdir(parents=True, exist_ok=True)
        paths["sell_all"].write_text("sell all tracked holdings\n", encoding="utf-8")
        action = "created sell-everything file"
    elif text == "resume the bot":
        removed = [name for name, path in paths.items() if path.exists()]
        for path in paths.values():
            path.unlink(missing_ok=True)
        action = "removed " + (", ".join(removed) if removed else "no control files")
    else:
        raise ValueError("control phrase must be pause the bot, sell everything, or resume the bot")
    if text == "sell everything":
        next_run = "next evening: sell every tracked holding at the open; no new buys"
    elif paths["pause"].exists() or (dry_run and text == "pause the bot"):
        next_run = (
            "next evening: core follows its rule, no new sleeve trades, "
            "no new borrowing, existing exits and stops stay active"
        )
    else:
        next_run = (
            "next evening: core follows its rule; new sleeve trades allowed unless "
            "a bad-day or borrowing limit applies"
        )
    return {"command": text, "action": action, "next_run": next_run}


def reconcile(state: dict, snapshot: dict, as_of: str, first_run: bool = False) -> dict:
    """Classify every broker position as bot-placed or unrecognized.

    No position is silently exempt. An unrecognized position is a hard stop on
    the first real run and a mismatch stop on later runs.
    """
    tracked = {
        symbol: int(item["qty"])
        for symbol, item in state.get("holdings", {}).items()
        if isinstance(item, dict) and "qty" in item
    }
    actual = {symbol: int(qty) for symbol, qty in snapshot["positions"].items()}
    unrecognized = sorted(set(actual) - set(tracked))
    missing = sorted(set(tracked) - set(actual))
    quantity_mismatch = sorted(
        symbol for symbol in set(tracked) & set(actual)
        if tracked[symbol] != actual[symbol]
    )
    stop_today = any(
        item.get("exit_date") == as_of for item in state.get("today_fills", [])
    )
    result = {
        "pass": True,
        "first_run": first_run,
        "tracked": tracked,
        "broker_positions": actual,
        "unrecognized": unrecognized,
        "missing": missing,
        "quantity_mismatch": quantity_mismatch,
        "mismatch_stop": False,
        "hard_stop": False,
    }
    if unrecognized:
        result["pass"] = False
        result["hard_stop"] = first_run
        result["mismatch_stop"] = not first_run
        result["alert"] = (
            ("FIRST RUN HARD STOP: " if first_run else "MISMATCH STOP: ")
            + f"unrecognized broker position(s) {unrecognized}; "
            + "no orders sent; resolve positions or add them to bot state deliberately"
        )
        return result
    if missing or quantity_mismatch:
        if missing and stop_today and not quantity_mismatch:
            result["exception"] = "stop_filled_today"
            return result
        result["pass"] = False
        result["mismatch_stop"] = True
        result["alert"] = (
            f"MISMATCH STOP: missing={missing}, quantity_mismatch={quantity_mismatch}; no orders sent"
        )
    return result


def _reduce_buy_orders_for_capital(
    orders: list[dict], current: dict[str, int], price_at: dict[str, float],
    snapshot: dict, cap: float,
) -> list[dict]:
    """Shrink buys, sleeves first, until gross and cash fit the live cap."""
    cash = float(snapshot.get("cash", 0.0))
    prices = {order["ticker"]: float(order["ref_price"]) for order in orders}
    projected = dict(current)
    for order in orders:
        delta = int(order["qty"]) if order["side"] == "buy" else -int(order["qty"])
        projected[order["ticker"]] = projected.get(order["ticker"], 0) + delta
    gross = sum(
        qty * prices.get(ticker, price_at.get(ticker, 0.0))
        for ticker, qty in projected.items() if qty > 0
    )
    for order in orders:
        price = float(order["ref_price"])
        notional = int(order["qty"]) * price
        cash += notional if order["side"] == "sell" else -notional

    def buy_priority(order: dict) -> tuple:
        return ("core" in order["sleeve"], order["ticker"])

    while (gross > cap + 0.01 or cash < -0.01):
        buys = sorted(
            [order for order in orders if order["side"] == "buy" and order["qty"] > 0],
            key=buy_priority,
        )
        if not buys:
            break
        order = buys[0]
        price = float(order["ref_price"])
        needed = max(gross - cap, -cash, 0.0)
        if needed <= 0:
            break
        reduce = min(order["qty"], int(math.ceil(needed / max(price, 0.01))))
        reduce = max(1, reduce)
        order["qty"] -= reduce
        gross -= reduce * price
        cash += reduce * price
        if order["qty"] <= 0:
            orders.remove(order)
    return orders


def desired_orders(
    targets: dict, frames: dict, snapshot: dict, state: dict, as_of: str,
    limits: dict | None = None,
) -> list[dict]:
    close = frames["close"]
    end = pd.Timestamp(as_of)
    if end not in close.index:
        end = close.index[close.index <= end][-1]
    cap = investable_capital(snapshot)
    sizing_cap = cap * float(S.LIVE_SIZING_BUFFER)
    limits = limits or {}
    sell_all = bool(limits.get("sell_all_active", False))
    pause = bool(limits.get("pause_active", False))
    no_new_sleeves = bool(
        sell_all or pause or limits.get("bad_day_soft", False)
        or limits.get("bad_day_hard", False)
        or limits.get("core_alert_active", False)
    )
    forced_exits = {
        ticker: int(qty)
        for ticker, qty in state.get("forced_exits", {}).items()
        if int(qty) > 0
    }
    current = {
        symbol: max(0, int(item["qty"]) - forced_exits.get(symbol, 0))
        for symbol, item in state.get("holdings", {}).items()
        if isinstance(item, dict) and "qty" in item
    }
    price_at = {
        ticker: float(close.loc[end, ticker])
        for ticker in set(current) | set(S.STUDY_TICKERS)
        if ticker in close.columns
    }
    wanted: dict[str, dict] = {}

    def add(ticker: str, sleeve: str, qty: int, price: float, stop_pct: float | None) -> None:
        if qty <= 0:
            return
        if ticker not in wanted:
            wanted[ticker] = {"sleeves": [], "qty": 0, "price": price, "stop_pct": stop_pct}
        item = wanted[ticker]
        item["qty"] += qty
        item["sleeves"].append(sleeve)
        if stop_pct is not None:
            item["stop_pct"] = stop_pct

    if not sell_all:
        core_ticker = targets.get("core_target")
        if core_ticker and core_ticker in price_at:
            add(core_ticker, "core", whole_shares(sizing_cap, price_at[core_ticker]),
                price_at[core_ticker], None)

        sleeve_notional = 0.0
        for sleeve in targets.get("sleeves", []):
            ticker = sleeve["ticker"]
            if ticker not in price_at:
                continue
            wanted_qty = whole_shares(sizing_cap * sleeve["size"], price_at[ticker])
            held = current.get(ticker, 0)
            if sleeve["state"] != "long":
                continue
            if no_new_sleeves and wanted_qty > held:
                wanted_qty = held
            if wanted_qty > 0:
                sleeve_notional += wanted_qty * price_at[ticker]
                add(ticker, f"{sleeve['idea']}_{ticker}", wanted_qty,
                    price_at[ticker], sleeve["stop_pct"])

        # The live cap is always binding. Sleeves are fitted first, then the
        # core is reduced so sleeve exposure is funded by a smaller core.
        if sleeve_notional > sizing_cap:
            for ticker, item in sorted(
                [(key, value) for key, value in wanted.items() if "core" not in value["sleeves"]],
                key=lambda pair: pair[0],
            ):
                if sleeve_notional <= sizing_cap:
                    break
                remove = min(
                    item["qty"],
                    int(math.ceil((sleeve_notional - cap) / max(item["price"], 0.01))),
                )
                item["qty"] -= remove
                sleeve_notional -= remove * item["price"]
                if item["qty"] <= 0:
                    del wanted[ticker]
        core_reduced = False
        core_limit = max(0.0, sizing_cap - sleeve_notional)
        for ticker, item in list(wanted.items()):
            if "core" in item["sleeves"]:
                reduced = min(item["qty"], whole_shares(core_limit, item["price"]))
                core_reduced = core_reduced or reduced < item["qty"]
                item["qty"] = reduced
                if item["qty"] <= 0:
                    del wanted[ticker]
        limits["sleeve_funded_from_core"] = core_reduced or sleeve_notional == 0
    else:
        limits["sleeve_funded_from_core"] = True

    orders = []
    for ticker, item in wanted.items():
        label = "+".join(item["sleeves"])
        held = current.get(ticker, 0)
        delta = item["qty"] - held
        if delta == 0:
            continue
        side = "buy" if delta > 0 else "sell"
        orders.append(
            {
                "id": order_id(str(end.date()), ticker, side, label),
                "date": str(end.date()),
                "ticker": ticker,
                "side": side,
                "qty": abs(delta),
                "sleeve": label,
                "type": "market_on_open",
                "stop_pct": item["stop_pct"],
                "cancel_stop_before": side == "sell",
                "ref_price": round(float(item["price"]), 4),
            }
        )
    for ticker, qty in forced_exits.items():
        orders.append(
            {
                "id": order_id(str(end.date()), ticker, "sell", "sleeve_kill_exit"),
                "date": str(end.date()),
                "ticker": ticker,
                "side": "sell",
                "qty": qty,
                "sleeve": "sleeve_kill_exit",
                "type": "market_on_open",
                "stop_pct": None,
                "cancel_stop_before": True,
                "ref_price": round(price_at.get(ticker, 0.0), 4),
            }
        )
    for ticker, held in current.items():
        if ticker not in wanted and held > 0:
            orders.append(
                {
                    "id": order_id(str(end.date()), ticker, "sell", "exit"),
                    "date": str(end.date()),
                    "ticker": ticker,
                    "side": "sell",
                    "qty": held,
                    "sleeve": "exit",
                    "type": "market_on_open",
                    "stop_pct": None,
                    "cancel_stop_before": True,
                    "ref_price": round(price_at.get(ticker, 0.0), 4),
                }
            )
    orders = _reduce_buy_orders_for_capital(orders, current, price_at, snapshot, cap)
    limits["capital_cap"] = round(cap, 2)
    limits["investable_capital"] = round(cap, 2)
    limits["sizing_buffer"] = float(S.LIVE_SIZING_BUFFER)
    limits["sizing_cap"] = round(sizing_cap, 2)
    return orders


def risk_checks(
    orders: list[dict], snapshot: dict, state: dict, limits: dict | None = None
) -> dict:
    problems = []
    limits = limits or {}
    ids = [order["id"] for order in orders]
    if len(ids) != len(set(ids)):
        problems.append("duplicate order id")
    existing = set(state.get("placed_order_ids", []))
    if existing.intersection(ids):
        problems.append("order id already placed")
    if any(order["qty"] <= 0 or float(order["qty"]) != int(order["qty"]) for order in orders):
        problems.append("non-whole share quantity")
    sleeves = {order["sleeve"] for order in orders if order["sleeve"] != "core"}
    if len(sleeves) > 3:
        problems.append("too many sleeves")
    tickers = [order["ticker"] for order in orders if order["side"] == "buy"]
    if len(tickers) != len(set(tickers)):
        problems.append("duplicate buy ticker")
    for order in orders:
        if float(order.get("ref_price", 0.0)) <= 0:
            problems.append("order missing ref price")
    if limits.get("pause_active") or limits.get("bad_day_soft") or limits.get("bad_day_hard") or limits.get("core_alert_active"):
        sleeve_buys = [
            order for order in orders
            if order["side"] == "buy" and "core" not in order["sleeve"]
        ]
        if sleeve_buys:
            problems.append("new sleeve buy while sleeve trading is limited")

    cap = investable_capital(snapshot)
    cash = float(snapshot.get("cash", 0.0))
    prices = {
        order["ticker"]: float(order.get("ref_price", 0.0))
        for order in orders
    }
    projected = {
        symbol: int(item["qty"])
        for symbol, item in state.get("holdings", {}).items()
        if isinstance(item, dict) and "qty" in item
    }
    for order in orders:
        delta = int(order["qty"]) if order["side"] == "buy" else -int(order["qty"])
        projected[order["ticker"]] = projected.get(order["ticker"], 0) + delta
        if projected[order["ticker"]] < 0:
            problems.append("sell exceeds projected holdings")
    for ticker, qty in projected.items():
        if qty <= 0:
            continue
        price = prices.get(ticker) or float(
            snapshot.get("position_prices", {}).get(ticker, 0.0)
        )
        if price <= 0:
            problems.append("missing projected price")
    projected_gross = sum(
        qty * (
            prices.get(ticker) or float(snapshot.get("position_prices", {}).get(ticker, 0.0))
        )
        for ticker, qty in projected.items() if qty > 0
    )
    for order in orders:
        notional = int(order["qty"]) * float(order.get("ref_price", 0.0))
        cash += notional if order["side"] == "sell" else -notional
    if projected_gross > cap + 0.01:
        problems.append(f"projected gross exposure ${projected_gross:,.2f} exceeds cap ${cap:,.2f}")
    if cash < -0.01:
        problems.append(f"projected cash ${cash:,.2f} is negative")
    return {
        "pass": not problems,
        "problems": problems,
        "borrowing_allowed": snapshot["borrowing_allowed"],
        "capital_cap": round(cap, 2),
        "projected_gross": round(projected_gross, 2),
        "projected_cash": round(cash, 2),
    }


def send_orders(orders: list[dict], trading_client: TradingClient) -> list[dict]:
    sent = []
    for order in orders:
        if order["cancel_stop_before"]:
            for stop_id in list(
                trading_client.get_orders(
                    GetOrdersRequest(
                        status=QueryOrderStatus.OPEN,
                        symbols=[order["ticker"]],
                    )
                )
            ):
                if getattr(stop_id, "order_type", None) and "stop" in str(
                    getattr(stop_id.order_type, "value", stop_id.order_type)
                ).lower():
                    trading_client.cancel_order_by_id(str(stop_id.id))
        request = MarketOrderRequest(
            symbol=order["ticker"],
            qty=order["qty"],
            side=OrderSide.BUY if order["side"] == "buy" else OrderSide.SELL,
            time_in_force=TimeInForce.DAY,
            client_order_id=order["id"],
        )
        submitted = trading_client.submit_order(request)
        sent.append({"id": order["id"], "broker_id": str(submitted.id), "status": str(submitted.status)})
    return sent


def evening_run(
    mode: str = "dry",
    as_of: str | None = None,
    state: dict | None = None,
    trading_client: TradingClient | None = None,
    snapshot: dict | None = None,
    limits_override: dict | None = None,
) -> dict:
    """Run the eleven evening steps in the fixed configured order."""
    config = load_json(CONFIG)
    current = copy.deepcopy(state) if state is not None else load_json(ROOT / config["state"])
    if snapshot is None and trading_client is not None:
        snapshot = broker_snapshot(trading_client)
    trade_date = as_of or str(pd.Timestamp.now().date())
    first_run = is_first_real_run(current)
    result: dict = {
        "mode": mode, "as_of": trade_date, "steps": [], "queued_orders": [],
        "state_after": current, "aborted": False, "alert": None,
        "first_run": first_run, "limits": None, "lifecycle": None,
    }

    def record(name: str, ok: bool, detail: dict | None = None) -> None:
        result["steps"].append({"step": name, "pass": bool(ok), "detail": detail or {}})

    frames = None
    targets = None
    for step in config["evening_steps"]:
        if step == "lock_check":
            check = lock_check(current, write=False)
            record(step, check["pass"], check)
            if not check["pass"]:
                result["aborted"] = True
                break
        elif step == "trading_day_check":
            ok = trading_day(trade_date)
            record(step, ok, {"trading_day": ok})
            if not ok:
                result["aborted"] = True
                break
        elif step == "reconcile":
            check = reconcile(current, snapshot, trade_date, first_run=first_run) if snapshot else {
                "pass": True, "skipped": "no broker snapshot supplied"
            }
            record(step, check["pass"], check)
            if not check["pass"]:
                result["aborted"] = True
                result["failed_step"] = step
                result["alert_message"] = check["alert"]
                result["alert"] = send_alert(
                    check["alert"], telegram=(mode == "real")
                )
                write_abort_log(result, step)
                break
        elif step == "lifecycle_check":
            pending = lifecycle.apply_pending(current, mode) if mode == "real" else {"applied": []}
            check = lifecycle.check_lifecycle(
                current, snapshot, trade_date, mode,
                send_alert=lambda message, telegram: send_alert(message, telegram=telegram),
            )
            check["pending_rotations"] = pending["applied"]
            result["lifecycle"] = check
            if check.get("core_alert"):
                current["core_alert_active"] = True
            record(step, check["pass"], check)
        elif step == "download_prices":
            if snapshot is not None:
                limits = read_limits(current, snapshot, trade_date, mode)
                if limits_override:
                    limits.update(limits_override)
                result["limits"] = limits
                current["last_equity"] = float(snapshot["equity"])
                current["last_equity_date"] = trade_date
                current["equity_high_water"] = limits["equity_high_water"]
                current["borrowing_stop_active"] = limits["borrowing_stop_active"]
                if limits["bad_day_hard"]:
                    current["bad_day_hard_alert_date"] = trade_date
                if limits["bad_day_soft"]:
                    current["bad_day_soft_alert_date"] = trade_date
                if limits["sell_all_active"]:
                    limits["sell_all_active"] = True
                if mode == "real":
                    for message in limits["alerts"]:
                        send_alert(message, telegram=True)
            frames, source = download_live_prices(trade_date, write=(mode == "real"))
            record(step, True, {"source": source, "wrote_file": mode == "real"})
        elif step == "compute_regime":
            targets = compute_targets(frames, trade_date)
            record(step, True, {"regime": targets["regime"]})
        elif step == "compute_signals":
            record(step, True, {
                "core_target": targets["core_target"],
                "sleeves": [{"ticker": s["ticker"], "state": s["state"]} for s in targets["sleeves"]],
            })
        elif step == "apply_fed_call":
            next_day = str(pd.Timestamp(trade_date) + pd.Timedelta(days=1))
            targets = apply_fed_call(targets, next_day)
            record(step, True, {
                "applied": targets["fed_applied"],
                "call": targets.get("fed_call"),
            })
        elif step == "share_counts":
            limits = result.get("limits") or {}
            orders = (
                desired_orders(targets, frames, snapshot, current, trade_date, limits)
                if snapshot else []
            )
            record(step, True, {
                "orders": len(orders),
                "pause_active": limits.get("pause_active", False),
                "sell_all_active": limits.get("sell_all_active", False),
                "bad_day_soft": limits.get("bad_day_soft", False),
                "borrowing_stop_active": limits.get("borrowing_stop_active", False),
            })
        elif step == "risk_checks":
            check = (
                risk_checks(orders, snapshot, current, result.get("limits") or {})
                if snapshot else {
                    "pass": True, "skipped": "no broker in dry simulation"
                }
            )
            record(step, check["pass"], check)
            if not check["pass"]:
                result["aborted"] = True
                result["failed_step"] = step
                message = "RISK STOP: " + "; ".join(check["problems"])
                result["alert_message"] = message
                result["alert"] = send_alert(message, telegram=(mode == "real"))
                write_abort_log(result, step)
                break
        elif step == "queue_orders":
            if mode == "real" and trading_client is not None:
                sent = send_orders(orders, trading_client)
                result["queued_orders"] = orders
                current["placed_order_ids"] = sorted(
                    set(current.get("placed_order_ids", [])) | {item["id"] for item in sent}
                )
                record(step, True, {"sent": sent})
            else:
                result["queued_orders"] = orders
                record(step, True, {"sent": [], "dry": True})
        elif step == "write_logs":
            if mode == "real":
                current["first_run_complete"] = True
                path = ROOT / "logs" / f"live_evening_{trade_date}.log"
                path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
                (ROOT / config["state"]).write_text(
                    json.dumps(current, indent=2) + "\n", encoding="utf-8"
                )
                record(step, True, {"log": str(path.name)})
            else:
                record(step, True, {"wrote": False})
    result["targets"] = targets
    return result


def write_abort_log(result: dict, failed_step: str) -> Path:
    """Persist an aborted evening run so alerts do not repeat in silence."""
    trade_date = result.get("as_of") or str(pd.Timestamp.now().date())
    path = ROOT / "logs" / f"live_evening_{trade_date}.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(result)
    payload["aborted"] = True
    payload["failed_step"] = failed_step
    payload.setdefault("alert", None)
    path.write_text(json.dumps(payload, indent=2, default=str) + "\n", encoding="utf-8")
    return path


def morning_run(
    mode: str = "dry",
    as_of: str | None = None,
    state: dict | None = None,
    trading_client: TradingClient | None = None,
    snapshot: dict | None = None,
) -> dict:
    """Record today's fills and place stops only for stopped sleeve buys."""
    current = copy.deepcopy(state) if state is not None else load_json(ROOT / load_json(CONFIG)["state"])
    trade_date = as_of or str(pd.Timestamp.now().date())
    placed, restored, fills, rejected = [], [], [], []
    queued = {
        str(item.get("id")): item
        for item in current.get("queued_orders", [])
        if isinstance(item, dict) and item.get("id")
    }
    core_tickers = {
        str(load_json(ACCOUNT).get("engine", "")),
        str(load_json(ACCOUNT).get("safe", "")),
    }
    if trading_client is not None:
        closed_orders = trading_client.get_orders(
            GetOrdersRequest(status=QueryOrderStatus.CLOSED, limit=100)
        )
        for order in closed_orders:
            if not filled_on(order, trade_date):
                continue
            side = str(getattr(order.side, "value", getattr(order, "side", "")))
            if side not in {"buy", "sell"}:
                continue
            ticker = str(order.symbol)
            broker_id = str(order.id)
            client_id = str(getattr(order, "client_order_id", "") or "")
            queued_order = queued.get(client_id, {})
            sleeve = str(queued_order.get("sleeve") or "")
            if not sleeve:
                sleeve = "core" if ticker in core_tickers else "sleeve"
            fill_price = float(order.filled_avg_price)
            qty = int(order.filled_qty)
            fill = {
                "date": trade_date,
                "fill_date": trade_date,
                "ticker": ticker,
                "side": side,
                "qty": qty,
                "price": round(fill_price, 4),
                "broker_order_id": broker_id,
                "client_order_id": client_id,
                "sleeve": sleeve,
            }
            if side == "sell":
                fill["exit_date"] = trade_date
            fills.append(fill)
            existing_fills = current.setdefault("fills", [])
            if not any(item.get("broker_order_id") == broker_id for item in existing_fills):
                existing_fills.append(fill)
            today_fills = current.setdefault("today_fills", [])
            if not any(item.get("broker_order_id") == broker_id for item in today_fills):
                today_fills.append(fill)

            stop_pct = queued_order.get("stop_pct")
            if side != "buy" or sleeve == "core" or stop_pct is None:
                continue
            stop_pct = float(stop_pct)
            stop_price = round(fill_price * (1.0 - stop_pct), 2)
            stop_client_id = stop_order_id(
                trade_date, ticker, "stop", sleeve, broker_id
            )
            already_placed = set(current.get("placed_order_ids", []))
            already_placed.update(item.get("client_order_id") for item in placed)
            if stop_client_id in already_placed:
                rejected.append(stop_client_id)
                continue
            request = StopOrderRequest(
                symbol=ticker,
                qty=qty,
                side=OrderSide.SELL,
                stop_price=stop_price,
                time_in_force=TimeInForce.GTC,
                client_order_id=stop_client_id,
            )
            if mode == "real":
                submitted = trading_client.submit_order(request)
                placed.append(
                    {
                        "symbol": ticker,
                        "broker_id": str(submitted.id),
                        "client_order_id": stop_client_id,
                        "stop_price": stop_price,
                        "qty": qty,
                    }
                )
                current["placed_order_ids"] = sorted(
                    set(current.get("placed_order_ids", [])) | {stop_client_id}
                )
            else:
                placed.append(
                    {
                        "symbol": ticker,
                        "client_order_id": stop_client_id,
                        "stop_price": stop_price,
                        "qty": qty,
                    }
                )

        if hasattr(trading_client, "get_all_positions"):
            positions = {
                str(position.symbol): int(position.qty)
                for position in trading_client.get_all_positions()
            }
            apply_broker_positions(current, positions)

    for symbol, stop in current.get("sleeve_stops", {}).items():
        if not stop.get("broker_id") and mode == "real" and trading_client is not None:
            restored.append(symbol)
    return {
        "mode": mode,
        "as_of": trade_date,
        "placed_stops": placed,
        "restored_stops": restored,
        "rejected_duplicate_stop_ids": rejected,
        "fills": fills,
        "sent": bool(placed or restored) and mode == "real",
        "state_after": current,
    }


def real_run_allowed(trading_client: TradingClient) -> dict:
    account = trading_client.get_account()
    paper = bool(dotenv_values(ROOT / ".env").get("ALPACA_PAPER", ""))
    now_et = datetime.now(ZoneInfo("America/New_York"))
    start, end = load_json(CONFIG)["real_run_hours_et"]
    return {
        "paper": paper,
        "ny_time": now_et.isoformat(),
        "hour_ok": start <= now_et.hour < end,
        "allowed": paper and start <= now_et.hour < end,
        "account_status": str(getattr(account.status, "value", account.status)),
    }


def test_order(trading_client: TradingClient) -> dict:
    request = LimitOrderRequest(
        symbol="BIL", qty=1, side=OrderSide.BUY,
        limit_price=1.00, time_in_force=TimeInForce.DAY,
        client_order_id=order_id(
            str(pd.Timestamp.now().date()), "BIL", "test",
            f"test_{datetime.now().strftime('%H%M%S%f')}",
        ),
    )
    submitted = trading_client.submit_order(request)
    cancelled = trading_client.cancel_order_by_id(str(submitted.id))
    return {
        "placed_id": str(submitted.id),
        "cancelled": cancelled is None or bool(cancelled),
        "status_after_cancel": str(getattr(cancelled.status, "value", cancelled.status))
        if cancelled is not None else "cancelled",
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["dry", "real"], default="dry")
    parser.add_argument("--action", choices=["evening", "morning", "order", "gate", "control"], default="evening")
    parser.add_argument("--as-of", default=None)
    parser.add_argument("--control", default=None)
    args = parser.parse_args()
    if args.action == "control":
        print(json.dumps(plain_english_control(args.control or ""), indent=2))
        return
    trading_client = client()
    if args.action == "gate":
        print(json.dumps(real_run_allowed(client()), indent=2))
    elif args.action == "order":
        print(json.dumps(test_order(client()), indent=2))
    elif args.action == "evening":
        result = evening_run(args.mode, args.as_of, trading_client=trading_client)
        print(json.dumps(result, indent=2, default=str))
    elif args.action == "morning":
        result = morning_run(args.mode, args.as_of, trading_client=trading_client)
        print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    main()
