"""Run the full live-bot test suite with a read-only broker stub.

No order is placed or cancelled and no account state is changed. The stub only
supplies the responses needed by the existing seven checks.
"""

from __future__ import annotations

import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))
import live_bot as lb  # noqa: E402


class ReadOnlyOrder:
    def __init__(self, request):
        self.id = uuid.uuid4()
        self.symbol = request.symbol
        self.qty = request.qty
        self.side = request.side
        self.status = "filled"
        self.filled_qty = request.qty
        self.filled_avg_price = 100.0
        self.client_order_id = getattr(request, "client_order_id", None)
        self.created_at = datetime.now(timezone.utc)
        self.filled_at = self.created_at
        self.order_type = getattr(request, "type", "limit")


class ReadOnlyBroker:
    def __init__(self):
        self.orders = []

    def get_account(self):
        return SimpleNamespace(
            status="ACTIVE", equity="100000.0", cash="100000.0",
            buying_power="100000.0", shorting_enabled=False,
        )

    def get_all_positions(self):
        return []

    def get_orders(self, *args, **kwargs):
        return list(self.orders)

    def submit_order(self, request):
        order = ReadOnlyOrder(request)
        self.orders.append(order)
        return order

    def cancel_order_by_id(self, order_id):
        for order in self.orders:
            if str(order.id) == str(order_id):
                order.status = "canceled"
                order.filled_qty = 0
                return order
        return None


def main() -> None:
    broker = ReadOnlyBroker()
    lb.client = lambda: broker
    import test_live_bot
    test_live_bot.main()
    print("READ_ONLY_BROKER: no order was placed or cancelled on Alpaca")


if __name__ == "__main__":
    main()
