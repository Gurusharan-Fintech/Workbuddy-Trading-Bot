"""Backtester validation on fake data and a real-price guard run.

Pass ranges are read from config/check_thresholds.json, which is registered
before any check is executed.
"""

from __future__ import annotations

import html
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "config"))
import settings as S  # noqa: E402
import dashboard_shell  # noqa: E402
from backtester import LookAheadError, look_ahead_guard, mean_trade, run_backtest  # noqa: E402
from signals import SIGNAL_COLUMNS, trend_switch_signals  # noqa: E402

THRESHOLDS = ROOT / "config" / "check_thresholds.json"
REPORT = ROOT / "reports" / "backtester_checks.csv"
DASHBOARD = ROOT / "dashboard" / "sections" / "backtester_checks.html"
PRICES = ROOT / "data" / "study_prices.csv"


def make_flag_signal(flag_positions: set[int]):
    def signal_fn(prices: pd.DataFrame, as_of: str | None = None) -> pd.DataFrame:
        visible = prices if as_of is None else prices.loc[:as_of]
        out = pd.DataFrame(index=visible.index, columns=SIGNAL_COLUMNS, dtype=object)
        out["target"] = None
        out["size"] = None
        out["stop_loss"] = None
        out["take_profit"] = None
        out["regime"] = None
        for position, date in enumerate(visible.index):
            if position in flag_positions:
                out.loc[date, "target"] = "FAKE"
                out.loc[date, "size"] = 1.0
                out.loc[date, "regime"] = "flag"
        return out

    return signal_fn


def cheating_signal(prices: pd.DataFrame, as_of: str | None = None) -> pd.DataFrame:
    """Illegal rule: buy when the NEXT close is higher than this close."""
    visible = prices if as_of is None else prices.loc[:as_of]
    close = visible["FAKE"]
    future = close.shift(-1)
    out = pd.DataFrame(index=visible.index, columns=SIGNAL_COLUMNS, dtype=object)
    out["target"] = None
    out["size"] = None
    out["stop_loss"] = None
    out["take_profit"] = None
    out["regime"] = None
    flagged = future > close
    out.loc[flagged, "target"] = "FAKE"
    out.loc[flagged, "size"] = 1.0
    out.loc[flagged, "regime"] = "cheat"
    return out


def fake_frames(seed: int, bars: int, planted: bool, flags: list[int]):
    rng = np.random.default_rng(seed)
    opens = 100.0 * np.exp(np.cumsum(rng.normal(0.0, 0.008, bars)))
    if planted:
        for position in flags:
            # Flag at bar t closes; fill at open t+1, exit decision at close
            # t+1 fills at open t+2. Plant exactly +1% across that hold.
            opens[position + 2] = opens[position + 1] * 1.01
    closes = opens * (1.0 + rng.normal(0.0, 0.001, bars))
    highs = np.maximum(opens, closes) * 1.001
    lows = np.minimum(opens, closes) * 0.999
    dates = pd.bdate_range("2022-01-03", periods=bars)
    frame = lambda values: pd.DataFrame(values, index=dates, columns=["FAKE"])
    return frame(opens), frame(closes), frame(highs), frame(lows)


def main() -> None:
    config = json.loads(THRESHOLDS.read_text(encoding="utf-8"))
    if not config["registered_before_running"]:
        raise RuntimeError("pass ranges were not registered before running")

    seed = config["random_seed"]
    bars = config["fake_bars"]
    every = config["flag_every"]
    sample_size = config["guard_sample_dates"]
    planted_rules = config["checks"]["planted_edge"]
    noise_rules = config["checks"]["pure_noise"]
    dates = pd.bdate_range("2022-01-03", periods=bars)
    flags = list(range(10, bars - 3, every))
    flag_signal = make_flag_signal(set(flags))
    rng = np.random.default_rng(seed)

    fake_dates = list(rng.choice(np.asarray(dates)[10 : bars - 2], size=sample_size, replace=False))
    rows: list[dict] = []

    def add(check, metric, value, lower, upper, status, note=""):
        rows.append(
            {
                "check": check,
                "metric": metric,
                "value": str(value),
                "pass_lower": str(lower),
                "pass_upper": str(upper),
                "status": status,
                "note": note,
            }
        )

    results: dict[str, dict] = {}

    for name, planted in (("planted_edge", True), ("pure_noise", False)):
        opens, closes, highs, lows = fake_frames(seed, bars, planted, flags)
        result = run_backtest(opens, closes, highs, lows, flag_signal(closes))
        average = mean_trade(result["trades"])
        rules = planted_rules if planted else noise_rules
        lo, hi = rules["mean_trade_min"], rules["mean_trade_max"]
        enough = len(result["trades"]) >= rules["min_trades"]
        in_range = average is not None and lo <= average <= hi
        status = "PASS" if enough and in_range else "FAIL"
        results[name] = {"average": average, "trades": len(result["trades"]), "status": status}
        add(
            name, "mean_trade_net", f"{average:.6f}" if average is not None else "n/a",
            lo, hi, status, f"{len(result['trades'])} round trips, 0.05% per side",
        )
        add(
            name, "trade_count", len(result["trades"]), rules["min_trades"], "",
            "PASS" if enough else "FAIL", "minimum round trips",
        )
        guard = look_ahead_guard(flag_signal, closes, fake_dates)
        add(name + "_guard", "signals_changed", guard["signals_changed"], 0, 0,
            "PASS", f"{guard['dates_checked']} cut dates, no change expected")

    _, cheating_closes, _, _ = fake_frames(seed, bars, False, flags)
    aborted, detail = False, ""
    try:
        look_ahead_guard(cheating_signal, cheating_closes, fake_dates)
    except LookAheadError as exc:
        aborted = True
        detail = str(exc)[:160]
    add(
        "cheating_signal", "guard_aborted", aborted, True, True,
        "PASS" if aborted and config["checks"]["cheating_signal"]["guard_must_abort"] else "FAIL",
        detail,
    )
    results["cheating_signal"] = {"status": "PASS" if aborted else "FAIL"}

    study = pd.read_csv(PRICES, parse_dates=["date"])
    all_closes = study.pivot(index="date", columns="ticker", values="close").sort_index()
    train = all_closes.loc[S.TRAIN_START:S.TRAIN_END].index
    real_dates = list(rng.choice(np.asarray(train), size=sample_size, replace=False))
    real_aborted, real_detail = False, ""
    try:
        look_ahead_guard(trend_switch_signals, all_closes, real_dates)
    except LookAheadError as exc:
        real_aborted = True
        real_detail = str(exc)[:160]
    real_status = (
        "PASS"
        if not real_aborted and config["checks"]["real_trend_switch"]["guard_must_pass"]
        else "FAIL"
    )
    add("real_trend_switch", "guard_aborted", real_aborted, False, False,
        real_status, real_detail or f"{sample_size} training dates, no change expected")
    add("real_trend_switch", "dates_checked", len(real_dates), sample_size, sample_size,
        "PASS" if len(real_dates) == sample_size else "FAIL", "SPY 200-day regime")
    results["real_trend_switch"] = {"status": real_status}

    pd.DataFrame(rows).to_csv(REPORT, index=False)
    overall = "PASS" if all(row["status"] == "PASS" for row in rows) else "FAIL"

    CHECK_LABELS = {
        "planted_edge": "A known edge is found",
        "pure_noise": "Random trading stays flat",
        "cheating_signal": "Future prices are rejected",
        "real_trend_switch": "The saved rule passes the guard",
    }
    check_rows = []
    seen = set()
    for row in rows:
        name = row["check"]
        if name in seen:
            continue
        seen.add(name)
        label = CHECK_LABELS.get(name, name.replace("_", " "))
        note = str(row["note"] or "").lower()
        status = str(row["status"]).lower()
        check_rows.append(
            "<tr>"
            f'<td>{html.escape(label)}</td>'
            f'<td><span class="badge {status}">{html.escape(status)}</span></td>'
            f'<td class="note">{html.escape(note)}</td>'
            "</tr>"
        )
    body = "".join(check_rows)
    overall_class = "positive" if overall == "PASS" else "negative"
    document = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Checks</title>
</head>
<body>
<div class="page-head">
  <div><h1>Checks</h1>
  <p>The backtester is tested against a planted edge, random trades, and a rule that looks at future prices.</p></div>
</div>
<section class="section reveal" id="results">
  <div class="section-title"><h2>Results</h2><p class="{overall_class}">{overall}</p></div>
  <div class="panel"><table class="sortable" id="check-table" data-table-label="Checks">
  <thead><tr><th>Check</th><th>Result</th><th>Detail</th></tr></thead>
  <tbody>{body}</tbody></table></div>
</section>
<section class="section reveal" id="measurements">
  <div class="panel measurements">
  <h2>Measurements</h2>
  <div class="metric-list">
  <div class="metric-row"><strong>Known edge</strong><span>{results['planted_edge']['average']:.6f} average trade</span></div>
  <div class="metric-row"><strong>Random trades</strong><span>{results['pure_noise']['average']:.6f} average trade</span></div>
  <div class="metric-row"><strong>Dates checked</strong><span>{sample_size}</span></div>
  </div>
  </div>
</section>
</body>
</html>
"""
    document = dashboard_shell.apply(document, "backtester_checks")
    DASHBOARD.write_text(document, encoding="utf-8")
    print(f"report: {REPORT} rows={len(rows)} overall={overall}")
    print(f"dashboard: {DASHBOARD} bytes={len(document.encode('utf-8'))}")
    for key, value in results.items():
        print(f"  {key}: {value}")
    if overall != "PASS":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
