"""Fifteen-minute-safe unattended tick, launched by Windows Task Scheduler.

Every 30 minutes it checks New York time and a trading calendar. On trading
days it runs the evening routine once after 7:00pm ET, the morning check once
shortly after the open, and sends a missed-run alert after 11:30pm ET. Dry-run
mode sends messages but never places orders or writes files.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import live_bot as lb  # noqa: E402

MESSAGE_ARTIFACT = ROOT / "results" / "tick_test_messages.json"


def ny_now() -> datetime:
    return datetime.now(ZoneInfo("America/New_York"))


def in_window(now: datetime, start: str, end: str) -> bool:
    current = now.time()
    return time.fromisoformat(start) <= current < time.fromisoformat(end)


def run_marker(state: dict, kind: str, date: str) -> bool:
    keys = lb.load_json(lb.CONFIG)["schedule"]["state_keys"]
    return state.get(keys[kind]) == date


def mark_run(state: dict, kind: str, date: str) -> None:
    keys = lb.load_json(lb.CONFIG)["schedule"]["state_keys"]
    state[keys[kind]] = date


def failure_fingerprint(stage: str, error: Exception | str) -> str:
    """Stable identity for one distinct failure, independent of tick count."""
    message = str(error).replace("\n", " ")[:220]
    kind = type(error).__name__ if isinstance(error, Exception) else "error"
    return hashlib.sha256(f"{stage}|{kind}|{message}".encode("utf-8")).hexdigest()[:16]


def failure_alert_seen(state: dict, date: str, fingerprint: str) -> bool:
    return fingerprint in state.get("failure_alerts", {}).get(date, [])


def mark_failure_alert(state: dict, date: str, fingerprint: str) -> None:
    alerts = state.setdefault("failure_alerts", {})
    alerts.setdefault(date, [])
    if fingerprint not in alerts[date]:
        alerts[date].append(fingerprint)


def save_state(state: dict) -> None:
    path = ROOT / lb.load_json(lb.CONFIG)["state"]
    path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def send(message: str) -> dict:
    return lb.telegram_alert(message)


def tick(mode: str, as_of: str | None, dry: bool, test_messages: bool = False) -> dict:
    now = ny_now()
    date = as_of or now.date().isoformat()
    schedule = lb.load_json(lb.CONFIG)["schedule"]
    state_path = ROOT / lb.load_json(lb.CONFIG)["state"]
    state = lb.load_json(state_path) if state_path.exists() else {}
    result: dict = {
        "mode": mode, "as_of": date,
        "ny_time": now.isoformat(), "trading_day": lb.trading_day(date),
        "evening": None, "morning": None, "messages": [],
    }

    def notify(text: str, label: str) -> None:
        delivered = send(text)
        result["messages"].append({"label": label, **delivered})

    try:
        trading_client = lb.client()
        if test_messages:
            snapshot = lb.broker_snapshot(trading_client)
            snapshot["positions"] = {}
            clean_state = dict(state)
            clean_state["holdings"] = {}
            clean_state["first_run_complete"] = True
            evening = lb.evening_run(
                "dry", date, state=clean_state,
                trading_client=trading_client, snapshot=snapshot,
            )
            morning = {
                "as_of": date,
                "fills": [{
                    "side": "buy", "qty": 1, "ticker": "BIL", "price": 100.0,
                    "sleeve": "test",
                }],
                "placed_stops": [{"symbol": "BIL", "stop_price": 92.0, "qty": 1}],
                "restored_stops": [],
            }
            notify("DRY RUN TEST: " + lb.immediate_failure_message("test", "synthetic"), "failure")
            notify("DRY RUN TEST: " + lb.evening_summary_message(evening), "evening")
            notify("DRY RUN TEST: " + lb.morning_summary_message(morning), "morning")
            notify("DRY RUN TEST: " + lb.missed_run_message(date), "missed")
            artifact = [
                {
                    "label": row["label"],
                    "configured": bool(row["configured"]),
                    "sent": bool(row["sent"]),
                }
                for row in result["messages"]
            ]
            MESSAGE_ARTIFACT.parent.mkdir(parents=True, exist_ok=True)
            MESSAGE_ARTIFACT.write_text(
                json.dumps(artifact, indent=2) + "\n", encoding="utf-8"
            )
            result["evening"] = evening
            return result

        if result["trading_day"]:
            if in_window(now, schedule["evening_start_et"], schedule["evening_end_et"]):
                if not run_marker(state, "evening", date):
                    evening = lb.evening_run(mode, date, state=state, trading_client=trading_client)
                    state = evening.get("state_after", state)
                    result["evening"] = {
                        "aborted": evening["aborted"],
                        "orders": len(evening["queued_orders"]),
                    }
                    notify(lb.evening_summary_message(evening), "evening")
                    if not evening["aborted"]:
                        mark_run(state, "evening", date)
                    if not dry:
                        save_state(state)
            if in_window(now, schedule["morning_start_et"], schedule["morning_end_et"]):
                if not run_marker(state, "morning", date):
                    morning = lb.morning_run(mode, date, state=state, trading_client=trading_client)
                    state = morning.get("state_after", state)
                    result["morning"] = {
                        "fills": len(morning["fills"]),
                        "stops": len(morning["placed_stops"]),
                    }
                    notify(lb.morning_summary_message(morning), "morning")
                    mark_run(state, "morning", date)
                    if not dry:
                        save_state(state)
            if (
                now.time() >= time.fromisoformat(schedule["missed_check_et"])
                and not run_marker(state, "evening", date)
                and not run_marker(state, "missed", date)
            ):
                notify(lb.missed_run_message(date), "missed")
                mark_run(state, "missed", date)
                if not dry:
                    save_state(state)
    except Exception as exc:
        message = lb.immediate_failure_message("tick", exc)
        fingerprint = failure_fingerprint("tick", exc)
        print(f"TICK FAILURE {fingerprint}: {message}")
        result["error"] = f"{type(exc).__name__}: {str(exc)[:220]}"
        result["failure_fingerprint"] = fingerprint
        ny_date = now.date().isoformat()
        if not failure_alert_seen(state, ny_date, fingerprint):
            notify(message, "failure")
            mark_failure_alert(state, ny_date, fingerprint)
            result["failure_alert_sent"] = True
            result["state_after"] = state
            if not dry:
                save_state(state)
        else:
            result["failure_alert_sent"] = False
            result["state_after"] = state
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--real", action="store_true", help="allow orders and state writes")
    parser.add_argument("--as-of", default=None)
    parser.add_argument("--test-messages", action="store_true")
    args = parser.parse_args()
    result = tick("real" if args.real else "dry", args.as_of, not args.real, args.test_messages)
    print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    main()
