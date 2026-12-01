"""Publish the local read-only P&L feed to the public dashboard repository.

The local service at 127.0.0.1:8765 already reads Alpaca without broker write
access. This publisher copies that snapshot into the public docs folder and
commits it when the payload changes. It is read-only with respect to broker
accounts, orders and positions.
"""

from __future__ import annotations

import json
import subprocess
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API = "http://127.0.0.1:8765/api"
PUBLIC_REPO = Path(
    r"C:\Users\gurus\WorkBuddy AI\2026-11-19-16-05-00\github_repo_staging"
)
OUTPUT = PUBLIC_REPO / "docs" / "live_data.json"
LOG = ROOT / "logs" / "public_snapshot_publisher.log"
INTERVAL_SECONDS = 60


def log(message: str) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(f"{stamp} {message}\n")


def fetch_payload() -> dict:
    with urllib.request.urlopen(API, timeout=10) as response:
        return json.load(response)


def publish(payload: dict) -> bool:
    text = json.dumps(payload, indent=2) + "\n"
    if OUTPUT.exists() and OUTPUT.read_text(encoding="utf-8") == text:
        return False
    OUTPUT.write_text(text, encoding="utf-8")
    subprocess.run(
        ["git", "add", "docs/live_data.json"],
        cwd=str(PUBLIC_REPO),
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    result = subprocess.run(
        ["git", "diff", "--cached", "--quiet"],
        cwd=str(PUBLIC_REPO),
    )
    if result.returncode == 0:
        return False
    subprocess.run(
        ["git", "commit", "-m", "Update public SWITCHBACK snapshot"],
        cwd=str(PUBLIC_REPO),
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    subprocess.run(
        ["git", "push", "origin", "main"],
        cwd=str(PUBLIC_REPO),
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return True


def main() -> None:
    log("public snapshot publisher started")
    while True:
        try:
            payload = fetch_payload()
            if payload.get("ok") and publish(payload):
                log("published snapshot")
        except Exception as exc:
            log(f"publish failed: {type(exc).__name__}: {str(exc)[:200]}")
        time.sleep(INTERVAL_SECONDS)


if __name__ == "__main__":
    main()
