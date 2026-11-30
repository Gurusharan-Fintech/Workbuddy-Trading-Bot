"""Regenerate every dashboard and open the index in the default browser.

Read-only with respect to the broker and config files. This script only runs
dashboard builders; it never places, cancels, replaces, or modifies an order,
position, or config file.
"""

from __future__ import annotations

import subprocess
import sys
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"
INDEX = ROOT / "dashboard" / "index.html"

DATA_PREP = [
    ("live snapshot", "src/build_live_snapshot.py"),
    ("paper comparison", "src/paper_replay.py"),
]

BUILDERS = [
    ("strategy", "src/build_strategy_dashboard.py"),
    ("asset study", "src/build_dashboard.py"),
    ("checks", "src/run_checks.py"),
    ("backtest", "src/build_backtest_dashboard.py"),
    ("live bot", "src/build_live_dashboard.py"),
    ("sleeves", "src/build_sleeve_dashboard.py"),
    ("trading desk", "src/build_trades_dashboard.py"),
    ("overview", "src/build_index_dashboard.py"),
]


def main() -> None:
    for label, relative in DATA_PREP:
        script = ROOT / relative
        print(f"preparing {label}: {relative}")
        subprocess.run([str(PYTHON), str(script)], check=True, cwd=ROOT)
    for label, relative in BUILDERS:
        script = ROOT / relative
        print(f"building {label}: {relative}")
        subprocess.run([str(PYTHON), str(script)], check=True, cwd=ROOT)
    print(f"all dashboards rebuilt; opening {INDEX}")
    webbrowser.open(INDEX.resolve().as_uri())


if __name__ == "__main__":
    main()
