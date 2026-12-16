"""Live price service (simulated).

The catalog is a nightly snapshot; prices change during the day. The model
never states a price. Code fetches the live price and inserts it into the reply,
so a stale or invented price cannot reach the shopper.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from shopassist.catalog import DATA_DIR, Catalog
from shopassist.models import Plan


class PriceService:
    def __init__(self, catalog: Catalog, adjustments: dict[str, float] | None = None) -> None:
        self.catalog = catalog
        self.adjustments = adjustments or {}

    def live_price(self, item_id: str) -> float | None:
        item = self.catalog.get(item_id)
        if item is None:
            return None
        base = item.price_first_line if isinstance(item, Plan) else item.list_price
        return round(base + self.adjustments.get(item_id, 0.0), 2)

    def prices(self, ids: list[str]) -> dict[str, float]:
        out: dict[str, float] = {}
        for i in ids:
            p = self.live_price(i)
            if p is not None:
                out[i] = p
        return out

    def plan_monthly_total(self, plan: Plan, lines: int) -> float:
        first = self.live_price(plan.id) or plan.price_first_line
        return round(first + max(0, lines - 1) * plan.price_additional_line, 2)


@lru_cache(maxsize=4)
def load_adjustments(data_dir: str | None = None) -> dict[str, float]:
    d = Path(data_dir) if data_dir else DATA_DIR
    path = d / "live_price_adjustments.json"
    if not path.exists():
        return {}
    return {k: float(v) for k, v in json.loads(path.read_text())["adjustments"].items()}
