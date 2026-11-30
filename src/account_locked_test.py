"""One locked-test run for the final combined account, with a size check.

Write-once result file. The final configuration is saved only after this run.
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
from account_engine import run_account, volatile_days  # noqa: E402
from signals import trend_switch_signals  # noqa: E402
from account_select import sleeve_signal_fn  # noqa: E402

SELECTION = ROOT / "results" / "account_selection.json"
ACCOUNT = ROOT / "config" / "account.json"
PRICES = ROOT / "data" / "study_prices.csv"
OUTPUT = ROOT / "results" / "account_locked.json"


def series_out(series: pd.Series) -> list[dict]:
    return [
        {"date": str(date.date()), "value": round(float(value), 4)}
        for date, value in series.items()
    ]


def main() -> None:
    if OUTPUT.exists():
        raise RuntimeError(f"account locked test already ran; result exists at {OUTPUT}")

    selection = json.loads(SELECTION.read_text(encoding="utf-8"))
    chosen = selection["chosen_sleeves"]
    study = pd.read_csv(PRICES, parse_dates=["date"])
    frames = {
        field: study.pivot(index="date", columns="ticker", values=field).sort_index()
        for field in ("open", "high", "low", "close")
    }
    closes = frames["close"]
    window = closes.loc[S.TEST_START:S.TEST_END].index
    volatile = volatile_days(closes).loc[window]

    lanes = [
        {
            "name": "core",
            "kind": "core",
            "signals": trend_switch_signals(closes).loc[window],
        }
    ]
    for item in chosen:
        lanes.append(
            {
                "name": f"{item['idea']}_{item['ticker']}",
                "kind": "sleeve",
                "ticker": item["ticker"],
                "signals": sleeve_signal_fn(item["idea"], item["ticker"], frames)(closes).loc[window],
            }
        )

    base = run_account(frames, lanes, sleeve_size=0.20)
    halved = run_account(
        frames, lanes, sleeve_size=0.20, volatile_sleeve_size=0.10, volatile=volatile
    )

    payload = {
        "run_once": True,
        "start": str(window[0].date()),
        "end": str(window[-1].date()),
        "sessions": len(window),
        "core": "QQQ/GLD 200-day switch, 100% invested",
        "chosen_sleeves": chosen,
        "base": {
            "metrics": base["metrics"],
            "equity_curve": series_out(base["equity"]),
            "borrowed": series_out(base["borrowed"]),
            "holdings": [
                {"date": str(date.date()), **{column: value for column, value in row.items()}}
                for date, row in base["holdings"].iterrows()
            ],
        },
        "size_check": {
            "rule": "sleeve size 10% instead of 20% on volatile days",
            "metrics": halved["metrics"],
            "equity_curve": series_out(halved["equity"]),
            "borrowed": series_out(halved["borrowed"]),
            "volatile_days": int(volatile.sum()),
            "impact": {
                "total_return_difference": round(
                    halved["metrics"]["total_return"] - base["metrics"]["total_return"], 6
                ),
                "max_drawdown_difference": round(
                    halved["metrics"]["max_drawdown"] - base["metrics"]["max_drawdown"], 6
                ),
                "final_equity_difference": round(
                    halved["metrics"]["final_equity"] - base["metrics"]["final_equity"], 2
                ),
            },
        },
    }
    temp = OUTPUT.with_suffix(".tmp")
    temp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    temp.replace(OUTPUT)

    account = json.loads(ACCOUNT.read_text(encoding="utf-8"))
    account["account"] = {
        "core": {
            "engine": account["engine"],
            "safe": account["safe"],
            "rule": account["rule"],
            "weight": 1.0,
            "leverage": False,
        },
        "sleeves": [
            {"idea": item["idea"], "ticker": item["ticker"], "size": 0.20}
            for item in chosen
        ],
        "margin": "sleeves may be bought on margin; core stays fully invested",
        "volatile_day_sleeve_size": 0.10,
        "max_sleeves": 3,
        "correlation_limit": 0.6,
        "selection_source": "results/account_selection.json",
        "locked_test": {
            "start": payload["start"],
            "end": payload["end"],
            "runs": 1,
            "result": "results/account_locked.json",
        },
    }
    ACCOUNT.write_text(json.dumps(account, indent=2) + "\n", encoding="utf-8")

    print(f"chosen: {chosen}")
    print(f"base: {base['metrics']}")
    print(f"size check: {halved['metrics']}")
    print(f"impact: {payload['size_check']['impact']}")
    print(f"max borrowed: {float(base['borrowed'].max()):.2f}")
    print(f"locked result written once: {OUTPUT}")


if __name__ == "__main__":
    main()
