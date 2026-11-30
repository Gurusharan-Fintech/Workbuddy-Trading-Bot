"""Five-minute watchdog for the read-only live P&L service.

Checks 127.0.0.1:8765 and starts the service with pythonw.exe only when no
listener is present. It never sends a broker request or modifies an order.
"""

from __future__ import annotations

import socket
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHONW = ROOT / ".venv" / "Scripts" / "pythonw.exe"
SERVER = ROOT / "src" / "live_pnl_server.py"
LOG = ROOT / "logs" / "live_pnl_service.log"
HOST = "127.0.0.1"
PORT = 8765


def listening() -> bool:
    """True when a local process already accepts the P&L endpoint."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(1.0)
        return sock.connect_ex((HOST, PORT)) == 0


def start_service() -> bool:
    """Launch one no-console service process and wait for it to bind."""
    LOG.parent.mkdir(parents=True, exist_ok=True)
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0
    )
    with LOG.open("a", encoding="utf-8") as handle:
        subprocess.Popen(
            [str(PYTHONW), str(SERVER)],
            cwd=str(ROOT),
            stdin=subprocess.DEVNULL,
            stdout=handle,
            stderr=subprocess.STDOUT,
            creationflags=flags,
            close_fds=True,
        )
    for _ in range(10):
        time.sleep(0.5)
        if listening():
            return True
    return False


def main() -> None:
    if listening():
        print("P&L service already listening")
        return
    if start_service():
        print("P&L service started")
        return
    raise SystemExit("P&L service failed to start")


if __name__ == "__main__":
    main()
