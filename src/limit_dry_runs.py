"""Dry-run each risk limiter separately and save its effect on tonight's orders."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import live_bot as lb  # noqa: E402

OUTPUT = ROOT / "results" / "live_limit_dry_runs.json"
AS_OF = "2026-11-19"


def summary(result: dict) -> dict:
    limits = result.get("limits") or {}
    return {
        "aborted": result["aborted"],
        "orders": [
            {
                "ticker": order["ticker"],
                "side": order["side"],
                "qty": order["qty"],
                "sleeve": order["sleeve"],
            }
            for order in result["queued_orders"]
        ],
        "pause_active": limits.get("pause_active", False),
        "bad_day_soft": limits.get("bad_day_soft", False),
        "bad_day_hard": limits.get("bad_day_hard", False),
        "borrowing_stop_active": limits.get("borrowing_stop_active", False),
        "sell_all_active": limits.get("sell_all_active", False),
    }


def main() -> None:
    client = lb.client()
    snapshot = lb.broker_snapshot(client)
    snapshot["positions"] = {}
    state = lb.load_json(ROOT / lb.load_json(lb.CONFIG)["state"])
    state["first_run_complete"] = True
    state["holdings"] = {}

    baseline = summary(
        lb.evening_run("dry", AS_OF, state=state, trading_client=client, snapshot=snapshot)
    )
    scenarios = {"baseline": baseline}
    overrides = {
        "pause_file": {"pause_active": True},
        "bad_day_over_3pct": {"bad_day_soft": True, "bad_day_change": -0.04},
        "bad_day_over_5pct": {
            "bad_day_hard": True,
            "pause_active": True,
            "bad_day_change": -0.06,
            "alerts": [
                "HARD BAD DAY: account fell -6.00%; pause file created, "
                "no new sleeve trades or borrowing"
            ],
        },
        "borrowing_stop": {"borrowing_stop_active": True},
    }
    for name, override in overrides.items():
        scenarios[name] = summary(
            lb.evening_run(
                "dry", AS_OF, state=state, trading_client=client,
                snapshot=snapshot, limits_override=override,
            )
        )

    payload = {
        "as_of": AS_OF,
        "method": "dry run, no orders sent, no files changed",
        "scenarios": scenarios,
        "controls": [
            lb.plain_english_control(phrase, dry_run=True)
            for phrase in ("pause the bot", "sell everything", "resume the bot")
        ],
    }
    OUTPUT.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    for name, item in scenarios.items():
        print(name, item["orders"])
    print(f"saved: {OUTPUT}")


if __name__ == "__main__":
    main()
