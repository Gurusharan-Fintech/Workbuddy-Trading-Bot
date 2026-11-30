"""Write the shared live snapshot used by the dashboard fallback layer.

Read-only against the broker. Writes only results/live_snapshot.json.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import live_pnl_server as service  # noqa: E402

OUTPUT = ROOT / "results" / "live_snapshot.json"


def main() -> None:
    payload = service.collect_payload()
    OUTPUT.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"snapshot: {OUTPUT}; equity ${payload['account']['equity']:,.2f}; positions {len(payload['positions'])}")


if __name__ == "__main__":
    main()
