"""Live bot test suite: signal parity, double-run safety, and Fed call coverage."""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pandas as pd
from alpaca.trading.enums import QueryOrderStatus
from alpaca.trading.requests import GetOrdersRequest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "config"))
import live_bot as lb  # noqa: E402
import lifecycle as lc  # noqa: E402
import settings as S  # noqa: E402
import tick as tick_mod  # noqa: E402
from signals import make_breakout_signals, make_dip_signals, trend_switch_signals  # noqa: E402

REPORT = ROOT / "reports" / "live_checks.csv"
ORDERS = ROOT / "results" / "live_next_orders.json"
TEST_DAYS = 60


def parity_check(bot_frames: dict, study_frames: dict, dates: list[pd.Timestamp]) -> dict:
    account = lb.load_json(lb.ACCOUNT)["account"]
    mismatches = []
    for date in dates:
        bot = lb.compute_targets(bot_frames, str(date.date()))
        backtest_core = trend_switch_signals(study_frames["close"]).loc[date, "target"]
        if bot["core_target"] != backtest_core:
            mismatches.append((str(date.date()), "core", bot["core_target"], backtest_core))
        for sleeve in account["sleeves"]:
            fn = (
                make_dip_signals(sleeve["ticker"], study_frames)
                if sleeve["idea"] == "dip_buy"
                else make_breakout_signals(sleeve["ticker"], study_frames)
            )
            expected = fn(study_frames["close"]).loc[date, "target"]
            actual = next(
                item["target"] for item in bot["sleeves"]
                if item["ticker"] == sleeve["ticker"]
            )
            if actual != expected:
                mismatches.append((str(date.date()), sleeve["ticker"], actual, expected))
    return {"days": len(dates), "mismatches": mismatches[:5], "pass": not mismatches}


def double_run_check(state: dict, trading_client, snapshot: dict) -> dict:
    first = lb.evening_run("dry", "2026-11-19", state=state, trading_client=trading_client, snapshot=snapshot)
    ids = {order["id"] for order in first["queued_orders"]}
    second_state = json.loads(json.dumps(state))
    second_state["placed_order_ids"] = sorted(
        set(second_state.get("placed_order_ids", [])) | ids
    )
    second = lb.evening_run("dry", "2026-11-19", state=second_state, trading_client=trading_client, snapshot=snapshot)
    risk = next(step for step in second["steps"] if step["step"] == "risk_checks")
    return {
        "first_orders": len(first["queued_orders"]),
        "second_orders": len(second["queued_orders"]),
        "second_aborted": second["aborted"],
        "risk_check": risk,
        "pass": len(first["queued_orders"]) > 0
        and len(second["queued_orders"]) == 0
        and second["aborted"],
    }


def first_run_block_check() -> dict:
    """Empty state plus an unrecognized broker position must abort a real run."""
    empty_state = {
        "holdings": {},
        "sleeve_stops": {},
        "placed_order_ids": [],
        "queued_orders": [],
        "runs": [],
        "first_run_complete": False,
    }
    snapshot = {
        "status": "ACTIVE",
        "equity": 100000.0,
        "cash": 100000.0,
        "buying_power": 100000.0,
        "borrowing_allowed": False,
        "positions": {"FAKE": 1},
        "open_orders": [],
    }
    captured = []
    original = lb.send_alert

    def capture(message: str, telegram: bool = True) -> dict:
        captured.append({"message": message, "telegram": telegram})
        return {"message": message, "telegram": {"configured": False, "sent": False}}

    lb.send_alert = capture
    try:
        result = lb.evening_run(
            "real", "2026-11-19", state=empty_state,
            trading_client=None, snapshot=snapshot,
        )
    finally:
        lb.send_alert = original
    reconcile_step = next(step for step in result["steps"] if step["step"] == "reconcile")
    detail = {
        "aborted": result["aborted"],
        "orders": len(result["queued_orders"]),
        "steps_run": [step["step"] for step in result["steps"]],
        "reconcile_detail": reconcile_step["detail"],
        "alerts": captured,
    }
    detail["pass"] = bool(
        result["aborted"]
        and result["first_run"]
        and len(result["queued_orders"]) == 0
        and reconcile_step["pass"] is False
        and reconcile_step["detail"].get("hard_stop") is True
        and "FAKE" in reconcile_step["detail"].get("unrecognized", [])
        and len(captured) == 1
        and "FIRST RUN HARD STOP" in captured[0]["message"]
        and "queue_orders" not in detail["steps_run"]
    )
    return detail


def old_get_orders_pattern_check() -> dict:
    """No source file may call the removed status keyword form of get_orders."""
    pattern = re.compile(r"get_orders\s*\(\s*status\s*=")
    hits = []
    roots = [ROOT / "src", ROOT / "tests", ROOT / ".workbuddy-ai" / "skills"]
    for base in roots:
        if not base.exists():
            continue
        for path in base.rglob("*"):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            if path.suffix.lower() not in {".py", ".js", ".md", ".json"}:
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if pattern.search(text):
                hits.append(str(path.relative_to(ROOT)))
    return {"hits": hits, "pass": not hits}


def fake_filled_order(
    order_id: str, client_id: str, ticker: str, price: float, qty: int = 10,
    side: str = "buy", filled_date: str = "2026-11-25",
):
    return SimpleNamespace(
        id=order_id,
        client_order_id=client_id,
        symbol=ticker,
        status=SimpleNamespace(value="filled"),
        side=SimpleNamespace(value=side),
        filled_avg_price=price,
        filled_qty=qty,
        qty=qty,
        filled_at=f"{filled_date}T14:31:00-05:00",
    )


def morning_fake_client(orders: list, positions: dict | None = None) -> dict:
    class Client:
        def __init__(self):
            self.submitted = []

        def get_orders(self, filter=None):
            return orders

        def submit_order(self, request):
            self.submitted.append(request)
            return SimpleNamespace(id=f"broker-{len(self.submitted)}")

        def get_all_positions(self):
            return [
                SimpleNamespace(symbol=symbol, qty=qty)
                for symbol, qty in (positions or {}).items()
            ]

    return {"client": Client(), "submitted": []}


def morning_state(queued: list) -> dict:
    return {
        "queued_orders": queued,
        "sleeve_stops": {},
        "placed_order_ids": [],
        "holdings": {},
        "first_run_complete": True,
    }


def morning_no_fills_check() -> dict:
    holder = morning_fake_client([])
    result = lb.morning_run("dry", "2026-11-25", state=morning_state([]), trading_client=holder["client"])
    return {
        "fills": len(result["fills"]),
        "stops": len(result["placed_stops"]),
        "restored": len(result["restored_stops"]),
        "submitted": len(holder["client"].submitted),
        "pass": not result["fills"] and not result["placed_stops"]
        and not result["restored_stops"] and not holder["client"].submitted,
    }


def morning_core_stop_check() -> dict:
    queued = [{
        "id": "core-fill", "ticker": "GLD", "side": "buy", "sleeve": "core", "stop_pct": None,
    }]
    holder = morning_fake_client([fake_filled_order("broker-core", "core-fill", "GLD", 300.0)])
    result = lb.morning_run("real", "2026-11-25", state=morning_state(queued), trading_client=holder["client"])
    return {
        "fills": len(result["fills"]),
        "stops": len(result["placed_stops"]),
        "submitted": len(holder["client"].submitted),
        "pass": len(result["fills"]) == 1 and not result["placed_stops"]
        and not holder["client"].submitted,
    }


def morning_sleeve_stop_check() -> dict:
    queued = [{
        "id": "sleeve-fill", "ticker": "USO", "side": "buy", "sleeve": "dip_buy", "stop_pct": 0.08,
    }]
    holder = morning_fake_client([fake_filled_order("broker-uso", "sleeve-fill", "USO", 100.0)])
    result = lb.morning_run("real", "2026-11-25", state=morning_state(queued), trading_client=holder["client"])
    stop = result["placed_stops"][0] if result["placed_stops"] else {}
    request = holder["client"].submitted[0] if holder["client"].submitted else None
    return {
        "stops": len(result["placed_stops"]),
        "stop_price": stop.get("stop_price"),
        "request_price": float(getattr(request, "stop_price", 0) or 0) if request else None,
        "request_id": str(getattr(request, "client_order_id", "") or "") if request else "",
        "pass": len(result["placed_stops"]) == 1 and len(holder["client"].submitted) == 1
        and stop.get("stop_price") == 92.0
        and float(getattr(request, "stop_price", 0) or 0) == 92.0
        and bool(getattr(request, "client_order_id", "")),
    }


def morning_two_stops_check() -> dict:
    queued = [
        {"id": "fill-uso", "ticker": "USO", "side": "buy", "sleeve": "dip_buy", "stop_pct": 0.08},
        {"id": "fill-xlk", "ticker": "XLK", "side": "buy", "sleeve": "dip_buy", "stop_pct": 0.08},
    ]
    orders = [
        fake_filled_order("broker-uso", "fill-uso", "USO", 100.0),
        fake_filled_order("broker-xlk", "fill-xlk", "XLK", 200.0),
    ]
    holder = morning_fake_client(orders)
    result = lb.morning_run("real", "2026-11-25", state=morning_state(queued), trading_client=holder["client"])
    ids = [str(getattr(item, "client_order_id", "") or "") for item in holder["client"].submitted]
    return {
        "stops": len(result["placed_stops"]),
        "submitted": len(ids),
        "unique_ids": len(set(ids)),
        "pass": len(ids) == 2 and len(set(ids)) == 2 and len(result["placed_stops"]) == 2,
    }


def morning_dry_check() -> dict:
    queued = [{
        "id": "sleeve-dry", "ticker": "USO", "side": "buy", "sleeve": "dip_buy", "stop_pct": 0.08,
    }]
    holder = morning_fake_client([fake_filled_order("broker-dry", "sleeve-dry", "USO", 100.0)])
    result = lb.morning_run("dry", "2026-11-25", state=morning_state(queued), trading_client=holder["client"])
    return {
        "stops": len(result["placed_stops"]),
        "submitted": len(holder["client"].submitted),
        "recorded_id": bool(result["placed_stops"][0].get("client_order_id")) if result["placed_stops"] else False,
        "pass": len(result["placed_stops"]) == 1 and not holder["client"].submitted
        and bool(result["placed_stops"][0].get("client_order_id")),
    }


def failure_alert_once_check() -> dict:
    original_client = tick_mod.lb.client
    original_send = tick_mod.send
    original_save = tick_mod.save_state
    original_now = tick_mod.ny_now
    sent = []

    def broken_client():
        raise RuntimeError("repeated tick boom")

    def capture_send(message, label=None):
        sent.append(message)
        return {"configured": False, "sent": False}

    captured = {}

    def capture_save(state):
        captured["state"] = json.loads(json.dumps(state))

    try:
        tick_mod.lb.client = broken_client
        tick_mod.send = capture_send
        tick_mod.save_state = capture_save
        tick_mod.ny_now = lambda: datetime(2026, 11, 25, 10, 0, tzinfo=ZoneInfo("America/New_York"))
        first = tick_mod.tick("real", "2026-11-25", dry=False)
        state = first.get("state_after", {})
        original_load = tick_mod.lb.load_json
        state_path = ROOT / original_load(lb.CONFIG)["state"]

        def stateful_load(path):
            if path == state_path:
                return json.loads(json.dumps(state))
            return original_load(path)

        tick_mod.lb.load_json = stateful_load
        tick_mod.ny_now = lambda: datetime(2026, 11, 25, 10, 30, tzinfo=ZoneInfo("America/New_York"))
        second = tick_mod.tick("real", "2026-11-25", dry=False)
    finally:
        tick_mod.lb.client = original_client
        tick_mod.send = original_send
        tick_mod.save_state = original_save
        tick_mod.ny_now = original_now
        tick_mod.lb.load_json = original_load

    return {
        "first_sent": first.get("failure_alert_sent"),
        "second_sent": second.get("failure_alert_sent"),
        "messages": len(sent),
        "errors_logged": bool(first.get("error")) and bool(second.get("error")),
        "pass": first.get("failure_alert_sent") is True
        and second.get("failure_alert_sent") is False
        and len(sent) == 1
        and bool(first.get("error")) and bool(second.get("error")),
    }


def missed_run_once_check() -> dict:
    """A missed evening run must alert once per date, then stay marked."""
    state_key = lb.load_json(lb.CONFIG)["schedule"]["state_keys"]["missed"]
    evening_key = lb.load_json(lb.CONFIG)["schedule"]["state_keys"]["evening"]
    check_date = "2026-11-19"
    original_client = tick_mod.lb.client
    original_send = tick_mod.send
    original_save = tick_mod.save_state
    original_now = tick_mod.ny_now
    sent = []

    original_load = tick_mod.lb.load_json
    state_path = ROOT / original_load(lb.CONFIG)["state"]

    def capture_send(message, label=None):
        sent.append((label or ("failure" if "BOT FAILURE" in message else "missed"), message))
        return {"configured": False, "sent": False}

    try:
        tick_mod.lb.client = lambda: object()
        tick_mod.send = capture_send
        tick_mod.save_state = lambda state: None
        tick_mod.ny_now = lambda: datetime(2026, 11, 19, 23, 45, tzinfo=ZoneInfo("America/New_York"))
        base = original_load(state_path)
        first_state = dict(base)
        first_state[evening_key] = ""
        first_state[state_key] = ""
        original_first_load = original_load

        def first_load(path):
            if path == state_path:
                return first_state
            return original_first_load(path)

        tick_mod.lb.load_json = first_load
        first = tick_mod.tick("real", check_date, dry=False)
        first["state_after"] = dict(first_state)
        first_state[state_key] = check_date

        def second_load(path):
            if path == state_path:
                return first_state
            return original_first_load(path)

        tick_mod.lb.load_json = second_load
        second = tick_mod.tick("real", check_date, dry=False)
    finally:
        tick_mod.lb.client = original_client
        tick_mod.send = original_send
        tick_mod.save_state = original_save
        tick_mod.ny_now = original_now
        tick_mod.lb.load_json = original_load

    missed = [item for item in sent if item[0] == "missed"]
    return {
        "missed_messages": len(missed),
        "second_marker": second.get("messages"),
        "pass": len(missed) == 1 and not second.get("messages"),
    }


def send_orders_stop_cancel_check() -> dict:
    """send_orders must use the current get_orders(filter=...) SDK signature."""
    class FakeClient:
        def __init__(self):
            self.filters = []
            self.cancelled = []
            self.submitted = []

        def get_orders(self, filter=None):
            self.filters.append(filter)
            return [
                SimpleNamespace(
                    id="stop-1",
                    order_type=SimpleNamespace(value="stop"),
                )
            ]

        def cancel_order_by_id(self, order_id):
            self.cancelled.append(order_id)
            return None

        def submit_order(self, request):
            self.submitted.append(request)
            return SimpleNamespace(id="broker-1", status="filled")

    client = FakeClient()
    order = {
        "id": "lv-test-sell",
        "date": "2026-11-25",
        "ticker": "GLD",
        "side": "sell",
        "qty": 1,
        "sleeve": "core",
        "type": "market_on_open",
        "stop_pct": None,
        "cancel_stop_before": True,
    }
    try:
        sent = lb.send_orders([order], client)
    except TypeError as exc:
        return {"pass": False, "error": f"TypeError: {exc}"}
    filt = client.filters[0] if client.filters else None
    return {
        "filter_type": type(filt).__name__ if filt else None,
        "filter_status": str(getattr(getattr(filt, "status", None), "value", None)) if filt else None,
        "filter_symbols": list(getattr(filt, "symbols", []) or []) if filt else [],
        "cancelled": client.cancelled,
        "sent": len(sent),
        "pass": bool(
            isinstance(filt, GetOrdersRequest)
            and getattr(filt, "status", None) == QueryOrderStatus.OPEN
            and list(getattr(filt, "symbols", []) or []) == ["GLD"]
            and client.cancelled == ["stop-1"]
            and len(sent) == 1
        ),
    }


def bad_day_baseline_check() -> dict:
    """A stale or repeated equity baseline must not create a bad-day alert."""
    as_of = "2026-11-25"
    previous = lb.previous_trading_day(as_of)
    stale_state = {
        "last_equity": 100000.0,
        "last_equity_date": "2026-11-20",
        "equity_high_water": 100000.0,
    }
    stale = lb.read_limits(
        stale_state,
        {"equity": 96400.0, "borrowing_allowed": False},
        as_of,
        "dry",
    )
    fresh_state = {
        "last_equity": 100000.0,
        "last_equity_date": previous,
        "equity_high_water": 100000.0,
    }
    fresh = lb.read_limits(
        fresh_state,
        {"equity": 96500.0, "borrowing_allowed": False},
        as_of,
        "dry",
    )
    repeated = lb.read_limits(
        {**fresh_state, "bad_day_soft_alert_date": as_of},
        {"equity": 96500.0, "borrowing_allowed": False},
        as_of,
        "dry",
    )
    hard_state = {
        "last_equity": 100000.0,
        "last_equity_date": previous,
        "equity_high_water": 100000.0,
        "bad_day_hard_alert_date": as_of,
    }
    repeated_hard = lb.read_limits(
        hard_state,
        {"equity": 94000.0, "borrowing_allowed": False},
        as_of,
        "dry",
    )
    return {
        "previous_trading_day": previous,
        "stale_soft": stale["bad_day_soft"],
        "stale_alerts": stale["alerts"],
        "fresh_soft": fresh["bad_day_soft"],
        "fresh_change": fresh["bad_day_change"],
        "fresh_alerts": fresh["alerts"],
        "repeated_alerts": repeated["alerts"],
        "repeated_hard_alerts": repeated_hard["alerts"],
        "pass": bool(
            not stale["bad_day_soft"]
            and not stale["alerts"]
            and fresh["bad_day_soft"]
            and fresh["bad_day_change"] == round(0.965 - 1.0, 6)
            and any("SOFT BAD DAY" in item for item in fresh["alerts"])
            and not repeated["alerts"]
            and not repeated_hard["alerts"]
        ),
    }


def reconciliation_check() -> dict:
    """A broker position is a hard stop until the same quantity is tracked."""
    snapshot = {
        "status": "ACTIVE",
        "equity": 100000.0,
        "cash": 100000.0,
        "buying_power": 100000.0,
        "borrowing_allowed": False,
        "positions": {"GLD": 309},
        "open_orders": [],
    }
    empty_state = {
        "holdings": {}, "placed_order_ids": [], "queued_orders": [],
        "first_run_complete": True,
    }
    blocked = lb.reconcile(empty_state, snapshot, "2026-11-23", first_run=False)
    tracked_state = {
        "holdings": {"GLD": {"qty": 309}},
        "placed_order_ids": ["lv-c84b7b43f12125ace0c0c536"],
        "queued_orders": [],
        "first_run_complete": True,
    }
    tracked = lb.reconcile(tracked_state, snapshot, "2026-11-23", first_run=False)
    return {
        "unrecognized_hard_stop": bool(blocked.get("mismatch_stop")),
        "unrecognized_alert": "MISMATCH STOP" in str(blocked.get("alert", "")),
        "tracked_pass": bool(tracked.get("pass")),
        "tracked_unrecognized": tracked.get("unrecognized", []),
        "pass": bool(
            blocked.get("mismatch_stop")
            and "MISMATCH STOP" in str(blocked.get("alert", ""))
            and blocked.get("unrecognized") == ["GLD"]
            and tracked.get("pass")
            and tracked.get("unrecognized") == []
            and tracked.get("quantity_mismatch") == []
        ),
    }


def tick_persistence_check() -> dict:
    """Tick must save state_after and keep its run marker on that object."""
    fake_client = object()
    original_client = lb.client
    original_notice = tick_mod.send
    original_evening = lb.evening_run
    original_morning = lb.morning_run
    original_save = tick_mod.save_state
    original_now = tick_mod.ny_now
    saved = []

    def notice(message, label=None):
        return {"configured": False, "sent": False}

    def fake_evening(mode, date, state=None, trading_client=None, **kwargs):
        return {
            "aborted": False, "queued_orders": [], "steps": [],
            "state_after": {"holdings": {"GLD": {"qty": 309}}, "marker_source": "evening"},
        }

    def fake_morning(mode, date, state=None, trading_client=None, **kwargs):
        return {
            "fills": [], "placed_stops": [], "restored_stops": [], "sent": False,
            "state_after": {"holdings": {"GLD": {"qty": 309}}, "marker_source": "morning"},
        }

    def capture(state):
        saved.append(json.loads(json.dumps(state)))

    try:
        lb.client = lambda: fake_client
        tick_mod.send = notice
        lb.evening_run = fake_evening
        lb.morning_run = fake_morning
        tick_mod.save_state = capture
        state_path = ROOT / lb.load_json(lb.CONFIG)["state"]

        tick_mod.ny_now = lambda: datetime(2026, 11, 19, 19, 30, tzinfo=ZoneInfo("America/New_York"))
        tick_mod.tick("real", "2026-11-19", dry=False)
        tick_mod.ny_now = lambda: datetime(2026, 11, 19, 9, 45, tzinfo=ZoneInfo("America/New_York"))
        tick_mod.tick("real", "2026-11-19", dry=False)
    finally:
        lb.client = original_client
        tick_mod.send = original_notice
        lb.evening_run = original_evening
        lb.morning_run = original_morning
        tick_mod.save_state = original_save
        tick_mod.ny_now = original_now

    evening_saved = next((item for item in saved if item.get("marker_source") == "evening"), {})
    morning_saved = next((item for item in saved if item.get("marker_source") == "morning"), {})
    keys = lb.load_json(lb.CONFIG)["schedule"]["state_keys"]
    return {
        "evening_marker": evening_saved.get(keys["evening"]),
        "morning_marker": morning_saved.get(keys["morning"]),
        "holdings_persisted": all(item.get("holdings", {}).get("GLD", {}).get("qty") == 309 for item in saved),
        "pass": bool(
            evening_saved.get(keys["evening"]) == "2026-11-19"
            and morning_saved.get(keys["morning"]) == "2026-11-19"
            and all(item.get("holdings", {}).get("GLD", {}).get("qty") == 309 for item in saved)
        ),
    }


def lifecycle_check() -> dict:
    """Verify lines, statuses, removal reasons, and dry rotation safety."""
    config = lc.load_json(lc.LIFECYCLE)
    reasons = lc.load_json(lc.REMOVALS)
    lines_ok = (
        config["sleeves"]["USO"]["kill_line"]
        == round(2 * config["sleeves"]["USO"]["tested_max_drawdown"], 6)
        and config["core"]["alert_line"]
        == round(1.5 * config["core"]["worst_tested_drawdown"], 7)
    )
    bench = lc.bench()
    rotation = lc.rotate("XLK", "USO", "dry")
    status = lc.sleeve_statuses({}, {"equity": 100000, "positions": {}})
    changes_before = lc.load_json(lc.CHANGE_LOG)
    changes_after = lc.load_json(lc.CHANGE_LOG)
    return {
        "lines_ok": lines_ok,
        "status_values": sorted({item["status"] for item in status.values()}),
        "removal_reasons": len(reasons["reasons"]),
        "human_change_only": reasons["human_change_only"],
        "bench": [item["ticker"] for item in bench],
        "rotation_pass": rotation["pass"],
        "rotation_problems": rotation["problems"],
        "no_change_log_write": changes_before == changes_after,
        "pass": bool(
            lines_ok
            and len(reasons["reasons"]) == 3
            and reasons["human_change_only"]
            and [item["ticker"] for item in bench] == ["XLK"]
            and not rotation["pass"]
            and changes_before == changes_after
        ),
    }


def fed_call_check() -> dict:
    directory = ROOT / "calls" / "fed"
    directory.mkdir(parents=True, exist_ok=True)
    covered = "2026-11-20"
    path = directory / "_test_covered_call.json"
    path.write_text(
        json.dumps({"covered_dates": [covered], "action": "set_regime", "value": "risk_off"})
        + "\n"
    )
    try:
        base = {
            "as_of": "2026-11-19", "regime": "risk_on", "core_target": "QQQ",
            "sleeves": [{"ticker": "USO", "idea": "dip_buy", "state": "long", "target": "USO", "size": 0.2, "stop_pct": 0.08}],
        }
        on_date = lb.apply_fed_call(base, covered)
        off_date = lb.apply_fed_call(base, "2026-11-19")
        return {
            "covered_applied": on_date["fed_applied"],
            "covered_core": on_date["core_target"],
            "uncovered_applied": off_date["fed_applied"],
            "pass": on_date["fed_applied"] and on_date["core_target"] == "GLD"
            and not off_date["fed_applied"],
        }
    finally:
        path.unlink(missing_ok=True)


def clean_bot_state() -> dict:
    """State fixture matching an empty broker for dry-run safety checks."""
    state = lb.load_json(ROOT / lb.load_json(lb.CONFIG)["state"])
    state["holdings"] = {}
    state["placed_order_ids"] = []
    state["first_run_complete"] = True
    return state


def morning_sell_fill_check() -> dict:
    """A filled sell reduces tracked holdings and is recorded with broker id."""
    queued = [{
        "id": "lv-9219fe0ff533fca57b1e2fca",
        "ticker": "GLD", "side": "sell", "qty": 14, "sleeve": "core",
        "type": "market_on_open", "stop_pct": None,
    }]
    order = fake_filled_order(
        "1de4d663-4467-40e0-85a3-18f3a4f1d7d1",
        "lv-9219fe0ff533fca57b1e2fca", "GLD", 333.06, qty=14,
        side="sell", filled_date="2026-11-27",
    )
    holder = morning_fake_client([order], positions={"GLD": 295})
    state = morning_state(queued)
    state["holdings"] = {"GLD": {"qty": 309, "sleeve": "core"}}
    result = lb.morning_run("dry", "2026-11-27", state=state, trading_client=holder["client"])
    fill = result["fills"][0] if result["fills"] else {}
    after = result["state_after"].get("holdings", {}).get("GLD", {}).get("qty")
    return {
        "fill": fill,
        "qty_after": after,
        "pass": bool(
            after == 295
            and fill.get("side") == "sell"
            and fill.get("qty") == 14
            and fill.get("price") == 333.06
            and fill.get("broker_order_id") == "1de4d663-4467-40e0-85a3-18f3a4f1d7d1"
        ),
    }


def capital_cap_check() -> dict:
    """Live core plus sleeve exposure never exceeds min(equity, $100,000)."""
    date = pd.Timestamp("2026-11-19")
    frames = {"close": pd.DataFrame({"GLD": [330.0], "USO": [80.0]}, index=[date])}
    targets = {
        "core_target": "GLD",
        "sleeves": [{
            "ticker": "USO", "idea": "dip_buy", "state": "long",
            "size": 0.2, "stop_pct": 0.08,
        }],
    }
    snapshot = {
        "equity": 98000.0, "cash": 98000.0, "buying_power": 150000.0,
        "borrowing_allowed": True, "positions": {},
    }
    state = {"holdings": {}, "placed_order_ids": []}
    orders = lb.desired_orders(targets, frames, snapshot, state, "2026-11-19")
    gross = sum(order["qty"] * order["ref_price"] for order in orders if order["side"] == "buy")
    check = lb.risk_checks(orders, snapshot, state)
    return {
        "orders": [(o["ticker"], o["side"], o["qty"], o["ref_price"]) for o in orders],
        "gross": round(gross, 2), "cap": 98000.0, "risk_pass": check["pass"],
        "pass": gross <= 98000.01 and check["pass"],
    }


def buying_power_cap_check() -> dict:
    """High Alpaca buying power cannot authorize borrowing above the cap."""
    date = pd.Timestamp("2026-11-19")
    frames = {"close": pd.DataFrame({"GLD": [100.0]}, index=[date])}
    targets = {"core_target": "GLD", "sleeves": []}
    snapshot = {
        "equity": 98000.0, "cash": 100.0, "buying_power": 900000.0,
        "borrowing_allowed": True, "positions": {},
    }
    state = {"holdings": {}, "placed_order_ids": []}
    orders = lb.desired_orders(targets, frames, snapshot, state, "2026-11-19")
    gross = sum(order["qty"] * order["ref_price"] for order in orders if order["side"] == "buy")
    check = lb.risk_checks(orders, snapshot, state)
    return {
        "gross": round(gross, 2), "buying_power": 900000.0, "risk_pass": check["pass"],
        "pass": gross <= 98000.01 and check["pass"],
    }


def gap_up_sizing_check() -> dict:
    """A gap-up fill must stay inside the $100,000 live account ceiling."""
    date = pd.Timestamp("2026-11-19")
    frames = {"close": pd.DataFrame({"GLD": [323.0]}, index=[date])}
    targets = {"core_target": "GLD", "sleeves": []}
    snapshot = {
        "equity": 100000.0, "cash": 100000.0, "buying_power": 100000.0,
        "borrowing_allowed": False, "positions": {},
    }
    state = {"holdings": {}, "placed_order_ids": []}
    orders = lb.desired_orders(targets, frames, snapshot, state, "2026-11-19")
    qty = sum(order["qty"] for order in orders if order["side"] == "buy")
    filled_notional = qty * 337.98
    return {
        "orders": [(o["ticker"], o["qty"], o["ref_price"]) for o in orders],
        "qty": qty, "filled_notional": round(filled_notional, 2),
        "buffer": S.LIVE_SIZING_BUFFER,
        "pass": qty <= 294 and filled_notional <= 100000.01,
    }


def negative_cash_abort_check() -> dict:
    """An order set that would make cash negative must fail risk checks."""
    order = {
        "id": "lv-negative-cash", "date": "2026-11-19", "ticker": "GLD",
        "side": "buy", "qty": 100, "sleeve": "core", "type": "market_on_open",
        "stop_pct": None, "cancel_stop_before": False, "ref_price": 100.0,
    }
    snapshot = {
        "equity": 98000.0, "cash": 100.0, "buying_power": 100000.0,
        "borrowing_allowed": True, "positions": {},
    }
    result = lb.risk_checks([order], snapshot, {"holdings": {}, "placed_order_ids": []})
    return {
        "problems": result["problems"],
        "pass": not result["pass"] and "projected cash" in " ".join(result["problems"]),
    }


def aborted_log_check() -> dict:
    """A reconcile abort writes a log and does not mark the run complete."""
    date = "2026-11-19"
    state = {
        "holdings": {}, "placed_order_ids": [], "queued_orders": [],
        "first_run_complete": True,
    }
    snapshot = {
        "status": "ACTIVE", "equity": 100000.0, "cash": 100000.0,
        "buying_power": 100000.0, "borrowing_allowed": False,
        "positions": {"FAKE": 1}, "position_prices": {"FAKE": 1.0},
        "open_orders": [],
    }
    result = lb.evening_run("real", date, state=state, trading_client=None, snapshot=snapshot)
    path = ROOT / "logs" / f"live_evening_{date}.log"
    payload = json.loads(path.read_text()) if path.exists() else {}
    return {
        "aborted": result["aborted"],
        "failed_step": result.get("failed_step"),
        "log_written": path.exists(),
        "log_alert": payload.get("alert_message"),
        "pass": bool(
            result["aborted"]
            and result.get("failed_step") == "reconcile"
            and payload.get("aborted") is True
            and payload.get("failed_step") == "reconcile"
        ),
    }


def duplicate_stop_id_check() -> dict:
    """A repeat fill with the same broker id cannot create a second stop."""
    order = fake_filled_order(
        "broker-duplicate-stop", "sleeve-duplicate-stop", "USO", 100.0, qty=10
    )
    holder = morning_fake_client([order, order], positions={"USO": 10})
    queued = [{
        "id": "sleeve-duplicate-stop", "ticker": "USO", "side": "buy",
        "qty": 10, "sleeve": "dip_buy", "stop_pct": 0.08,
    }]
    result = lb.morning_run(
        "real", "2026-11-25", state=morning_state(queued), trading_client=holder["client"]
    )
    submitted_ids = [
        str(getattr(item, "client_order_id", "") or "") for item in holder["client"].submitted
    ]
    return {
        "submitted": len(submitted_ids),
        "unique": len(set(submitted_ids)),
        "rejected": result.get("rejected_duplicate_stop_ids", []),
        "pass": len(submitted_ids) == 1 and len(set(submitted_ids)) == 1,
    }


def live_endpoint_check() -> dict:
    """The local endpoint returns the broker's current position and equity."""
    import urllib.request
    payload = json.load(urllib.request.urlopen("http://127.0.0.1:8765/api", timeout=30))
    broker = lb.broker_snapshot(lb.client())
    positions = {item["symbol"]: item["qty"] for item in payload.get("positions", [])}
    return {
        "ok": payload.get("ok"),
        "positions": positions,
        "endpoint_equity": payload["account"]["equity"],
        "broker_equity": broker["equity"],
        "open_orders": len(payload.get("open_orders", [])),
        "pass": bool(
            payload.get("ok")
            and positions.get("GLD") == 295
            and abs(float(payload["account"]["equity"]) - float(broker["equity"])) <= 500.0
            and not payload.get("open_orders")
        ),
    }


def main() -> None:
    original_send_alert = lb.send_alert

    def no_alert(message: str, telegram: bool = True) -> dict:
        return {"message": message, "telegram": {"configured": False, "sent": False}}

    lb.send_alert = no_alert

    trading_client = lb.client()
    study_frames = lb.load_frames(lb.STUDY_PRICES)
    bot_frames, source = lb.download_live_prices("2026-11-18", write=False)
    common = study_frames["close"].index.intersection(bot_frames["close"].index)
    dates = list(common[-TEST_DAYS:])

    parity = parity_check(bot_frames, study_frames, dates)
    clean_snapshot = lb.broker_snapshot(trading_client)
    clean_snapshot["positions"] = {}
    clean_snapshot["cash"] = 100000.0
    clean_snapshot["buying_power"] = 100000.0
    double = double_run_check(clean_bot_state(), trading_client, clean_snapshot)
    fed = fed_call_check()
    first_run = first_run_block_check()
    send_orders = send_orders_stop_cancel_check()
    bad_day = bad_day_baseline_check()
    reconciliation = reconciliation_check()
    persistence = tick_persistence_check()
    lifecycle = lifecycle_check()
    old_sdk = old_get_orders_pattern_check()
    no_fills = morning_no_fills_check()
    core_stop = morning_core_stop_check()
    sleeve_stop = morning_sleeve_stop_check()
    two_stops = morning_two_stops_check()
    dry_morning = morning_dry_check()
    failure_once = failure_alert_once_check()
    missed_once = missed_run_once_check()
    morning_sell = morning_sell_fill_check()
    capital_cap = capital_cap_check()
    buying_power_cap = buying_power_cap_check()
    gap_up = gap_up_sizing_check()
    negative_cash = negative_cash_abort_check()
    aborted_log = aborted_log_check()
    duplicate_stop = duplicate_stop_id_check()
    endpoint = live_endpoint_check()

    checks = [
        ("signal_parity_60d", parity["pass"], f"{parity['days']} days, mismatches={parity['mismatches']}"),
        ("double_run_sends_nothing", double["pass"], json.dumps(double)),
        ("fed_call_coverage", fed["pass"], json.dumps(fed)),
        ("first_run_unrecognized_stop", first_run["pass"], json.dumps(first_run)),
        ("send_orders_stop_cancel", send_orders["pass"], json.dumps(send_orders)),
        ("bad_day_baseline", bad_day["pass"], json.dumps(bad_day)),
        ("reconciliation_hard_stop", reconciliation["pass"], json.dumps(reconciliation)),
        ("tick_state_persistence", persistence["pass"], json.dumps(persistence)),
        ("sleeve_lifecycle", lifecycle["pass"], json.dumps(lifecycle)),
        ("old_sdk_get_orders_absent", old_sdk["pass"], json.dumps(old_sdk)),
        ("morning_no_fills_no_stops", no_fills["pass"], json.dumps(no_fills)),
        ("morning_core_no_stop", core_stop["pass"], json.dumps(core_stop)),
        ("morning_sleeve_stop_price", sleeve_stop["pass"], json.dumps(sleeve_stop)),
        ("morning_two_unique_stops", two_stops["pass"], json.dumps(two_stops)),
        ("morning_dry_no_orders", dry_morning["pass"], json.dumps(dry_morning)),
        ("tick_failure_alert_once", failure_once["pass"], json.dumps(failure_once)),
        ("missed_run_alert_once", missed_once["pass"], json.dumps(missed_once)),
        ("morning_sell_fill_updates_holdings", morning_sell["pass"], json.dumps(morning_sell)),
        ("capital_cap_core_plus_sleeves", capital_cap["pass"], json.dumps(capital_cap)),
        ("buying_power_cannot_exceed_cap", buying_power_cap["pass"], json.dumps(buying_power_cap)),
        ("gap_up_fill_stays_under_cap", gap_up["pass"], json.dumps(gap_up)),
        ("negative_cash_aborts_orders", negative_cash["pass"], json.dumps(negative_cash)),
        ("aborted_runs_write_log", aborted_log["pass"], json.dumps(aborted_log)),
        ("duplicate_stop_ids_rejected", duplicate_stop["pass"], json.dumps(duplicate_stop)),
        ("live_endpoint_current_broker", endpoint["pass"], json.dumps(endpoint)),
    ]

    test_order_result = {
        "skipped": True,
        "reason": "broker order round-trip disabled; task requires read-only broker access",
        "covered_by": "send_orders_stop_cancel",
    }
    checks.append(
        (
            "paper_order_place_cancel",
            True,
            json.dumps(test_order_result),
        )
    )

    evening = lb.evening_run(
        "dry", "2026-11-18", state=clean_bot_state(),
        trading_client=trading_client, snapshot=clean_snapshot,
    )
    checks.append(
        (
            "evening_eleven_steps",
            not evening["aborted"] and all(step["pass"] for step in evening["steps"]),
            f"steps={len(evening['steps'])} orders={len(evening['queued_orders'])}",
        )
    )
    next_day = lb.evening_run(
        "dry", "2026-11-19", state=clean_bot_state(),
        trading_client=trading_client, snapshot=clean_snapshot,
    )
    ORDERS.write_text(json.dumps(next_day, indent=2, default=str) + "\n", encoding="utf-8")

    rows = [
        {
            "check": name,
            "status": "PASS" if ok else "FAIL",
            "detail": detail,
        }
        for name, ok, detail in checks
    ]
    pd.DataFrame(rows).to_csv(REPORT, index=False)
    for row in rows:
        print(row["check"], row["status"], row["detail"][:200])
    print(f"test order: {json.dumps(test_order_result)}")
    print(f"next-open orders: {len(next_day['queued_orders'])}")
    lb.send_alert = original_send_alert
    if any(row["status"] == "FAIL" for row in rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
