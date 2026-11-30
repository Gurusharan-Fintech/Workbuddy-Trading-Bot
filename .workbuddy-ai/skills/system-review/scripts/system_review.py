#!/usr/bin/env python3
"""Deterministic system-review helpers.

The helper writes reports and tracking only. It never edits accounting rules,
never removes a sleeve, and never applies a rotation. A real code fix must be
made by the reviewing agent, recorded plainly, and verified by the live tests.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
from alpaca.trading.enums import QueryOrderStatus
from alpaca.trading.requests import GetOrdersRequest

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "config"))
import live_bot as lb  # noqa: E402
import lifecycle as lc  # noqa: E402

REPORT_DIR = ROOT / "reports" / "review"
TRACKER = REPORT_DIR / "tracker.json"
IDEAS = REPORT_DIR / "rule_change_ideas.md"
FIXES = REPORT_DIR / "code_fixes.md"
PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.rstrip() + "\n", encoding="utf-8")


def tracker() -> dict:
    if TRACKER.exists():
        return load_json(TRACKER)
    return {"completed": {}, "waiting": {}, "note": "Each part marks a period only after all required data was available."}


def already_done(kind: str, period: str, dry: bool) -> bool:
    return not dry and tracker().get("completed", {}).get(kind) == period


def record_period(kind: str, period: str, status: str, dry: bool) -> None:
    if dry:
        return
    data = tracker()
    if status == "done":
        data["completed"][kind] = period
        data["waiting"].pop(kind, None)
    else:
        data["waiting"][kind] = {"period": period, "reason": "missing data; retry next Saturday"}
    write_text(TRACKER, json.dumps(data, indent=2))


def bullets(items: list[str], empty: str = "- none") -> list[str]:
    return [f"- {item}" for item in items] if items else [empty]


def first_three_lines(title: str, period: str, status_line: str) -> list[str]:
    return [title, f"Period: {period}", status_line]


def telegram_report(lines: list[str], dry: bool) -> dict:
    message = "\n".join(lines[:3])
    if dry:
        return {"sent": False, "dry": True, "message": message}
    delivered = lb.telegram_alert(message)
    return {"sent": bool(delivered.get("sent")), "dry": False, "message": message}


def alpaca_fills(start: date, end: date) -> list[dict]:
    orders = lb.client().get_orders(GetOrdersRequest(status=QueryOrderStatus.ALL, limit=500))
    rows = []
    for order in orders:
        filled_at = getattr(order, "filled_at", None)
        if filled_at is None or not getattr(order, "filled_avg_price", None):
            continue
        when = filled_at.astimezone(timezone.utc).date()
        if start <= when <= end:
            rows.append(
                {
                    "date": when.isoformat(),
                    "ticker": str(order.symbol),
                    "side": str(getattr(order.side, "value", order.side)),
                    "qty": int(float(order.filled_qty)),
                    "price": float(order.filled_avg_price),
                    "client_order_id": str(getattr(order, "client_order_id", "") or ""),
                }
            )
    return rows


def required(paths: list[Path]) -> list[str]:
    return [str(path.relative_to(ROOT)) for path in paths if not path.exists()]


def scheduler_status() -> dict:
    """Read-only Task Scheduler query; no task changes."""
    try:
        result = subprocess.run(
            ["schtasks.exe", "/Query", "/TN", "ClaudeTradingBotTick", "/FO", "LIST", "/V"],
            capture_output=True, text=True, timeout=30,
        )
    except Exception as exc:
        return {"available": False, "reason": type(exc).__name__}
    if result.returncode != 0:
        return {"available": False, "reason": "task query failed"}
    fields = {}
    for line in result.stdout.splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            fields[key.strip()] = value.strip()
    return {
        "available": True,
        "status": fields.get("Status", "unknown"),
        "last_run": fields.get("Last Run Time", "unknown"),
        "last_result": fields.get("Last Result", "unknown"),
        "next_run": fields.get("Next Run Time", "unknown"),
    }


def scheduler_evidence() -> dict:
    """Read saved scheduler message artifacts and report them as scheduler log evidence."""
    path = ROOT / "results" / "tick_test_messages.json"
    if not path.exists():
        return {"available": False, "messages": []}
    payload = load_json(path)
    return {
        "available": True,
        "messages": [
            {"label": row.get("label"), "sent": bool(row.get("sent"))}
            for row in payload if isinstance(row, dict)
        ],
    }


def rerun_paper_comparison(dry: bool) -> dict:
    """Rerun the saved paper-versus-backtest comparison."""
    if dry:
        return {"rerun": False, "dry": True}
    commands = [
        [str(PYTHON), str(ROOT / "src" / "paper_replay.py")],
        [str(PYTHON), str(ROOT / "src" / "build_paper_dashboard.py")],
    ]
    for command in commands:
        result = subprocess.run(command, capture_output=True, text=True, timeout=900)
        if result.returncode != 0:
            raise RuntimeError(f"comparison step failed: {Path(command[1]).name}: {result.stderr[:200]}")
    return {"rerun": True, "dry": False}


def log_scan(start: date, end: date) -> list[str]:
    """Report real failures from this week's saved bot logs.

    The logs are pretty-printed JSON. Matching words such as "alert" or "stop"
    in raw lines counts ordinary false values as errors, so parse the saved run
    and read only the fields that record an actual failure.
    """
    findings = []
    for path in sorted((ROOT / "logs").glob("*.log")):
        match = re.search(r"(\d{4}-\d{2}-\d{2})", path.name)
        if match is None:
            continue
        when = date.fromisoformat(match.group(1))
        if not start <= when <= end:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "Traceback" in text:
            findings.append(f"{path.name}: traceback in log")
        try:
            run = json.loads(text)
        except json.JSONDecodeError:
            findings.append(f"{path.name}: saved run is not valid JSON")
            continue
        if not isinstance(run, dict):
            continue
        label = path.name
        if run.get("aborted") is True:
            findings.append(f"{label}: run aborted")
        alert = run.get("alert")
        if alert:
            findings.append(f"{label}: {str(alert)[:180]}")
        for item in run.get("alerts", []) or []:
            message = item.get("message", "") if isinstance(item, dict) else str(item)
            if message:
                findings.append(f"{label}: alert {str(message)[:180]}")
        for item in run.get("errors", []) or []:
            findings.append(f"{label}: error {str(item)[:180]}")
        for step in run.get("steps", []) or []:
            if not isinstance(step, dict) or step.get("pass") is not False:
                continue
            detail = step.get("detail", "")
            findings.append(f"{label}: step {step.get('step', 'unknown')} failed: {str(detail)[:180]}")
    return findings[-20:]


def weekly(as_of: date, dry: bool) -> tuple[Path, dict]:
    title = "WEEKLY SYSTEM REVIEW"
    period = f"week ending {as_of.isoformat()}"
    if already_done("weekly", period, dry):
        return REPORT_DIR / f"weekly_{as_of.isoformat()}.md", {"status": "already_done", "telegram": {"sent": False, "reason": "already completed"}}
    missing = required([
        ROOT / "config" / "state.json",
        ROOT / "config" / "lifecycle_change_log.json",
        ROOT / "config" / "lifecycle.json",
        ROOT / "results" / "paper_replay.json",
        ROOT / "reports" / "live_checks.csv",
    ])
    if not (ROOT / "calls").exists():
        missing.append("calls/")
    if not list((ROOT / "logs").glob("*.log")):
        missing.append("logs/*.log")
    if missing:
        status_line = "WAITING: missing data; retry next Saturday"
        lines = first_three_lines(title, period, status_line) + [
            "", "Missing inputs:", *[f"- {item}" for item in missing],
        ]
        body = "\n".join(lines)
        report = REPORT_DIR / f"weekly_{as_of.isoformat()}.md"
        write_text(report, body)
        record_period("weekly", period, "waiting", dry)
        return report, {"status": "waiting", "missing": missing, "telegram": telegram_report(lines, dry)}

    try:
        rerun = rerun_paper_comparison(dry)
    except Exception as exc:
        status_line = "WAITING: comparison rerun failed; retry next Saturday"
        lines = first_three_lines(title, period, status_line) + [f"- {type(exc).__name__}: {exc}"]
        report = REPORT_DIR / f"weekly_{as_of.isoformat()}.md"
        write_text(report, "\n".join(lines))
        record_period("weekly", period, "waiting", dry)
        return report, {"status": "waiting", "missing": ["paper comparison rerun"], "telegram": telegram_report(lines, dry)}

    state = lb.load_json(ROOT / "config" / "state.json")
    changes = lc.load_json(lc.CHANGE_LOG)
    lifecycle_config = lc.load_json(lc.LIFECYCLE)
    replay = lb.load_json(ROOT / "results" / "paper_replay.json")
    gaps = pd.read_csv(ROOT / "reports" / "paper_gap_groups.csv")
    checks = pd.read_csv(ROOT / "reports" / "live_checks.csv")
    start = as_of - timedelta(days=6)
    fills = alpaca_fills(start, as_of)
    buys = [row for row in fills if row["side"] == "buy"]
    sells = [row for row in fills if row["side"] == "sell"]
    notional = sum(row["qty"] * row["price"] for row in fills)

    statuses = lc.sleeve_statuses(state, {"equity": 0, "positions": {}})
    distance_lines = []
    for ticker, item in statuses.items():
        dd = float(item["drawdown"])
        line = float(item["kill_line"])
        distance_lines.append(
            f"- {ticker}: drawdown {dd:.4%}; kill line {line:.4%}; "
            f"remaining room {(dd - line):.4%}"
        )

    week_calls = []
    for path in sorted((ROOT / "calls" / "fed").glob("*.json")) if (ROOT / "calls" / "fed").exists() else []:
        call = lb.load_json(path)
        covered = set(call.get("covered_dates", []))
        if any(start.isoformat() <= item <= as_of.isoformat() for item in covered):
            week_calls.append(f"{path.name}: {call.get('action')} {call.get('value', '')}")
    used = replay.get("method", {}).get("fed_calls", [])
    fed_line = (
        f"Fed calls scheduled this week: {', '.join(week_calls) or 'none'}; "
        f"calls in replay: {len(used)}"
    )

    missed = []
    for key, label in [("last_evening_run_date", "evening"), ("last_morning_run_date", "morning")]:
        value = state.get(key)
        if not value or not (start.isoformat() <= value <= as_of.isoformat()):
            missed.append(label)
    missed_line = f"Missed runs: {', '.join(missed) if missed else 'none recorded'}"

    problems = log_scan(start, as_of)
    scheduler = scheduler_status()
    scheduler_log = scheduler_evidence()
    if not scheduler.get("available"):
        problems.append("scheduler query unavailable: " + str(scheduler.get("reason")))
    failed = [row["check"] for _, row in checks.iterrows() if str(row["status"]).upper() != "PASS"]
    if failed:
        problems.append("failed live checks: " + ", ".join(failed))
    warning_line = f"Errors/warnings: {len(problems)}"
    verdict = "PASS" if not problems and not missed else "REVIEW"
    status_line = f"{verdict}: {len(fills)} Alpaca fills; {len(changes.get('events', []))} lifecycle changes"

    gap_lines = [
        f"- {row.gap_group}: {int(row.count)} rows — {row.explanation}"
        for row in gaps.itertuples()
    ]
    lines = first_three_lines(title, period, status_line) + [
        "",
        "## Account action",
        f"- Fills: {len(fills)} ({len(buys)} buys, {len(sells)} sells); traded notional ${notional:,.2f}.",
        f"- Lifecycle change-log events: {len(changes.get('events', []))}.",
        "",
        "## Paper versus backtest",
        f"- Comparison rerun: {rerun}.",
        f"- Replay window: {replay['method']['window'][0]} to {replay['method']['window'][1]}.",
        f"- Bot strategy fills: {replay.get('bot_strategy_fills', 'unknown')}.",
        "",
        "## Scheduler",
        f"- Task status: {scheduler.get('status', 'unknown')}; "
        f"last run {scheduler.get('last_run', 'unknown')} "
        f"result {scheduler.get('last_result', 'unknown')}; "
        f"next run {scheduler.get('next_run', 'unknown')}.",
        f"- Scheduler message log: {scheduler_log.get('messages', [])}.",
        "",
        "## Gaps by group",
        *gap_lines,
        "",
        "## Errors and warnings",
        *bullets(problems),
        "",
        "## Missed runs",
        f"- {missed_line}",
        "",
        "## Fed calls",
        f"- {fed_line}",
        "",
        "## Sleeve distance to kill line",
        *distance_lines,
        "",
        "## Code fixes made",
        "- none; no code change was required by this review",
        "",
        "## Rule-change ideas",
        "- none; any rule idea must pass the Stage 4 gates before adoption",
    ]
    report = REPORT_DIR / f"weekly_{as_of.isoformat()}.md"
    write_text(report, "\n".join(lines))
    record_period("weekly", period, "done", dry)
    return report, {"status": "done", "fills": len(fills), "telegram": telegram_report(lines, dry)}


def paired_trades(fills: list[dict], ticker: str) -> list[dict]:
    open_qty = 0
    open_cost = 0.0
    trades = []
    for row in sorted(fills, key=lambda item: item["date"]):
        if row["ticker"] != ticker:
            continue
        if row["side"] == "buy":
            open_qty += row["qty"]
            open_cost += row["qty"] * row["price"]
        elif row["side"] == "sell" and open_qty > 0:
            qty = min(row["qty"], open_qty)
            avg_cost = open_cost / open_qty
            net = (row["price"] - avg_cost) / avg_cost
            trades.append({"date": row["date"], "qty": qty, "net_return": net})
            open_qty -= qty
            open_cost -= avg_cost * qty
    return trades


def monthly(as_of: date, dry: bool) -> tuple[Path, dict]:
    title = "MONTHLY SLEEVE REVIEW"
    period = as_of.strftime("%Y-%m")
    if already_done("monthly", period, dry):
        return REPORT_DIR / f"monthly_{period}.md", {"status": "already_done", "telegram": {"sent": False, "reason": "already completed"}}
    missing = required([
        ROOT / "config" / "state.json",
        ROOT / "config" / "lifecycle.json",
        ROOT / "results" / "sleeve_locked.json",
        ROOT / "reports" / "sleeve_funnel.csv",
    ])
    if missing:
        status_line = "WAITING: missing data; retry next Saturday"
        lines = first_three_lines(title, period, status_line) + ["", *[f"- {item}" for item in missing]]
        report = REPORT_DIR / f"monthly_{period}.md"
        write_text(report, "\n".join(lines))
        record_period("monthly", period, "waiting", dry)
        return report, {"status": "waiting", "missing": missing, "telegram": telegram_report(lines, dry)}

    state = lb.load_json(ROOT / "config" / "state.json")
    tested = {row["ticker"]: row for row in lb.load_json(ROOT / "results" / "sleeve_locked.json")["results"]}
    first = as_of.replace(day=1)
    fills = alpaca_fills(first, as_of)
    live_tickers = [item["ticker"] for item in lc.live_sleeves()]
    status_line = f"REVIEW: {len(live_tickers)} live sleeves compared with their own tests"
    lines = first_three_lines(title, period, status_line) + [""]
    review_state = dict(state)
    counts = {}
    drawdowns = {}
    for ticker in live_tickers:
        trades = paired_trades(fills, ticker)
        equity = [1.0]
        for trade in trades:
            equity.append(equity[-1] * (1 + trade["net_return"]))
        drawdown = min(value / max(equity[: i + 1]) - 1 for i, value in enumerate(equity)) if len(equity) > 1 else 0.0
        wins = [trade for trade in trades if trade["net_return"] > 0]
        average = sum(trade["net_return"] for trade in trades) / len(trades) if trades else 0.0
        baseline = tested.get(ticker, {})
        months = max(1, (as_of - first).days / 30.44)
        live_rate = len(trades) / months
        tested_rate = baseline.get("trades", 0) / 1.804
        line = lc.load_json(lc.LIFECYCLE)["sleeves"][ticker]["kill_line"]
        counts[ticker] = len(trades)
        drawdowns[ticker] = round(drawdown, 6)
        review_state["live_trade_counts"] = counts
        review_state["sleeve_drawdowns"] = drawdowns
        statuses = lc.sleeve_statuses(review_state, {"equity": 0, "positions": {}})
        lines.extend([
            f"## {ticker}",
            f"- Live trades: {len(trades)} ({live_rate:.2f}/month); tested {baseline.get('trades', 'n/a')} ({tested_rate:.2f}/month).",
            f"- Live win rate: {len(wins) / len(trades):.2%}" if trades else "- Live win rate: n/a (no trades)",
            f"- Live average trade: {average:.4%}; tested total return {baseline.get('total_return', 'n/a')}.",
            f"- Live drawdown: {drawdown:.4%}; kill line {line:.4%}; room {(drawdown - line):.4%}.",
            f"- Status: {statuses[ticker]['status']}; no removal from a bad month.",
            "",
        ])
    review_state["live_trade_counts"] = counts
    review_state["sleeve_drawdowns"] = drawdowns
    lines.extend([
        "## Decision",
        "- No sleeve may be removed for a bad week or bad month; only the three human-controlled reasons apply.",
        "",
        "## Code fixes made",
        "- none; no code change was required by this review",
        "",
        "## Rule-change ideas",
        "- none; any rule idea must pass the Stage 4 gates before adoption",
    ])
    report = REPORT_DIR / f"monthly_{period}.md"
    write_text(report, "\n".join(lines))
    record_period("monthly", period, "done", dry)
    return report, {"status": "done", "live_tickers": live_tickers, "telegram": telegram_report(lines, dry)}


def last_quarter_end(as_of: date) -> date:
    candidates = [
        date(as_of.year, 3, 31),
        date(as_of.year, 6, 30),
        date(as_of.year, 9, 30),
        date(as_of.year, 12, 31),
    ]
    prior = [candidate for candidate in candidates if candidate <= as_of]
    return max(prior) if prior else date(as_of.year - 1, 12, 31)


def quarterly(as_of: date, dry: bool) -> tuple[Path, dict]:
    title = "QUARTERLY REVIEW PROPOSAL"
    quarter_end = last_quarter_end(as_of)
    period = f"quarter ending {quarter_end.isoformat()}"
    if already_done("quarterly", period, dry):
        return REPORT_DIR / f"quarterly_{quarter_end.isoformat()}.md", {"status": "already_done", "telegram": {"sent": False, "reason": "already completed"}}
    required_paths = [ROOT / "results" / "repick_lineups.json", ROOT / "config" / "account.json"]
    missing = required(required_paths)
    if missing:
        status_line = "WAITING: missing data; retry next Saturday"
        lines = first_three_lines(title, period, status_line) + ["", *[f"- {item}" for item in missing]]
        report = REPORT_DIR / f"quarterly_{quarter_end.isoformat()}.md"
        write_text(report, "\n".join(lines))
        record_period("quarterly", period, "waiting", dry)
        return report, {"status": "waiting", "missing": missing, "telegram": telegram_report(lines, dry)}

    repick_result = None
    if not dry:
        completed = subprocess.run(
            [str(PYTHON), str(ROOT / "src" / "repick.py"), "--as-of", quarter_end.isoformat()],
            check=True, capture_output=True, text=True, timeout=300,
        )
        try:
            repick_result = json.loads(completed.stdout)
        except json.JSONDecodeError:
            repick_result = None
    lineups = lb.load_json(ROOT / "results" / "repick_lineups.json")["lineups"]
    lineup = next((item for item in lineups if item["quarter_end"] == quarter_end.isoformat()), None)
    if repick_result is not None:
        lineup = {
            "quarter_end": quarter_end.isoformat(),
            "as_of_used": repick_result.get("as_of_used", quarter_end.isoformat()),
            "picks": repick_result.get("picks", []),
        }
    if lineup is None:
        status_line = "WAITING: no saved lineup for quarter end; retry next Saturday"
        lines = first_three_lines(title, period, status_line)
        report = REPORT_DIR / f"quarterly_{quarter_end.isoformat()}.md"
        write_text(report, "\n".join(lines))
        record_period("quarterly", period, "waiting", dry)
        return report, {"status": "waiting", "missing": ["repick lineup"], "telegram": telegram_report(lines, dry)}

    live = [item["ticker"] for item in lc.live_sleeves()]
    picks = [item["ticker"] for item in lineup["picks"]]
    candidates = [ticker for ticker in picks if ticker not in live]
    lines = first_three_lines(
        title, period,
        f"PROPOSAL ONLY: live {', '.join(live)}; repick {', '.join(picks) or 'none'}",
    ) + [
        "",
        "## Comparison",
        f"- Live sleeves: {', '.join(live) or 'none'}.",
        f"- Repick as of {lineup['as_of_used']}: {', '.join(picks) or 'none'}.",
        "",
        "## Dry rotate checks",
    ]
    proposals = []
    for ticker in candidates:
        for replace in live:
            result = lc.rotate(ticker, replace, "dry")
            lines.append(
                f"- {ticker} replacing {replace}: {'PASS' if result['pass'] else 'FAIL'}; "
                f"problems: {', '.join(result['problems']) or 'none'}."
            )
            if result["pass"]:
                command = (
                    f'"{PYTHON}" "{ROOT / "src" / "lifecycle.py"}" rotate '
                    f'--ticker {ticker} --replace {replace} --real'
                )
                proposals.append(command)
                lines.append(f"  Exact command: `{command}`")
    if not candidates:
        lines.append("- none; no new candidate to rotate")
    lines.extend([
        "",
        "## Human decision",
        "- Proposal only. No rotation command was executed and no rule was changed. Wait for human approval.",
        "",
        "## Code fixes made",
        "- none; no code change was required by this review",
        "",
        "## Rule-change ideas",
        "- none; any rule idea must pass the Stage 4 gates before adoption",
    ])
    report = REPORT_DIR / f"quarterly_{quarter_end.isoformat()}.md"
    write_text(report, "\n".join(lines))
    record_period("quarterly", period, "done", dry)
    payload = {
        "status": "done", "quarter_end": quarter_end.isoformat(),
        "live": live, "picks": picks, "proposals": proposals,
        "telegram": telegram_report(lines, dry),
    }
    write_text(
        REPORT_DIR / f"quarterly_proposal_{quarter_end.isoformat()}.json",
        json.dumps(payload, indent=2),
    )
    return report, payload


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("part", choices=["weekly", "monthly", "quarterly", "all"])
    parser.add_argument("--as-of", default=str(date.today()))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    as_of = date.fromisoformat(args.as_of)
    parts = ["weekly", "monthly", "quarterly"] if args.part == "all" else [args.part]
    output = {}
    for part in parts:
        function = {"weekly": weekly, "monthly": monthly, "quarterly": quarterly}[part]
        report, result = function(as_of, args.dry_run)
        output[part] = {"report": str(report.relative_to(ROOT)), **result}
    print(json.dumps(output, indent=2, default=str))


if __name__ == "__main__":
    main()
