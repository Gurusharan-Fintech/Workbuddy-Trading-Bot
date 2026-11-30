"""Deterministic run fingerprint.

House rule: every run ends with a fingerprint line -- a hash of the settings
block plus key outputs -- so runs can be compared.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RULES = ROOT / "RULES.md"
REQUIREMENTS = ROOT / "requirements.txt"
KEY_OUTPUTS = [
    "config/settings.py",
    "SCHEDULER_COMMAND.txt",
    "config/signals.py",
    "config/account.json",
    "config/check_thresholds.json",
    "config/labels.json",
    "data/study_prices.csv",
    "reports/asset_study.csv",
    "reports/backtester_checks.csv",
    "reports/live_checks.csv",
    "reports/sleeve_funnel.csv",
    "results/core_selection.json",
    "results/locked_test.json",
    "results/sleeve_locked.json",
    "results/account_selection.json",
    "results/account_locked.json",
    "results/repick_proof.json",
    "results/repick_lineups.json",
    "results/repick_backtest.json",
    "results/live_next_orders.json",
    "results/live_limit_dry_runs.json",
    "results/tick_test_messages.json",
    "results/fed_automation.json",
    "results/paper_replay.json",
    "reports/paper_trade_alignment.csv",
    "reports/paper_gap_groups.csv",
    "results/backtest_trades.json",
    "reports/backtest_trades.csv",
    "config/lifecycle.json",
    "config/removal_reasons.json",
    "config/lifecycle_change_log.json",
    "results/lifecycle_rotation_dry.json",
    "results/system_review_automation.json",
    ".workbuddy-ai/skills/system-review/SKILL.md",
    ".workbuddy-ai/skills/system-review/scripts/system_review.py",
    "reports/review/code_fixes.md",
    "reports/review/rule_change_ideas.md",
    ".workbuddy-ai/skills/fed-check/SKILL.md",
    ".workbuddy-ai/skills/fed-check/scripts/fed_check.py",
    ".workbuddy-ai/skills/fed-check/references/call-contract.md",
    "config/live.json",
    "config/claude_trading_bot_tick.xml",
    "config/claude_trading_bot_pnl.xml",
    "config/state.json",
    "src/backtester.py",
    "src/live_bot.py",
    "src/tick.py",
    "tests/test_live_bot.py",
    "dashboard/sections/asset_study.html",
    "dashboard/sections/backtest.html",
    "dashboard/assets/style.css",
    "dashboard/assets/dashboard.js",
    "dashboard/index.html",
    "dashboard/sections/trades.html",
    "README.md",
    "src/dashboard_shell.py",
    "src/build_index_dashboard.py",
    "src/build_trades_dashboard.py",
    "src/build_backtest_dashboard.py",
    "src/live_pnl_server.py",
    "src/run_live_pnl.bat",
    "src/build_all_dashboards.py",
    "tests/run_readonly_live_tests.py",
]


def _settings_block() -> str:
    text = RULES.read_text(encoding="utf-8")
    start = text.index("## My settings")
    end = text.index("## Operating rules")
    return text[start:end].strip()


def compute_fingerprint() -> str:
    """SHA-256 of the settings block + key outputs produced by runs."""
    outputs = sorted(p.name for p in ROOT.iterdir() if p.is_dir())
    reqs = REQUIREMENTS.read_text(encoding="utf-8").strip() if REQUIREMENTS.exists() else ""
    parts = [_settings_block(), "\n---\n", "\n".join(outputs), "\n---\n", reqs]
    for relative_path in KEY_OUTPUTS:
        path = ROOT / relative_path
        if path.exists():
            parts.extend(
                ["\n---\n", relative_path, "\n", hashlib.sha256(path.read_bytes()).hexdigest()]
            )
    for directory_name in ("calls/fed", "calls/practice"):
        paths = sorted((ROOT / directory_name).glob("*.json"))
        if paths:
            joined = "".join(path.read_text(encoding="utf-8") for path in paths)
            parts.extend(
                ["\n---\n", directory_name, "\n", hashlib.sha256(joined.encode("utf-8")).hexdigest()]
            )
    return hashlib.sha256("".join(parts).encode("utf-8")).hexdigest()[:16]


if __name__ == "__main__":
    print(f"FINGERPRINT sha256:{compute_fingerprint()}")
