"""Independent relevance oracle: the 2024 "selection-criteria checklist", automated.

It reads gold preferences written by a human annotator and checks catalog rows
with deliberately simple rules: hard constraints pass or fail; soft fit is the
plain mean of feature strengths, with no weights, no quality prior, no
diversity. It shares the catalog with the system but none of its scoring code,
so the system can disagree with it.
"""

from __future__ import annotations

from shopassist.catalog import Catalog
from shopassist.models import Accessory, Phone, Plan, Preferences
from shopassist.pricing import PriceService
from shopassist.taxonomy import HAS_FEATURE, USE_CASE_IMPLIES, DataNeed, ProductType

ORDER = {DataNeed.LIGHT: 0, DataNeed.MODERATE: 1, DataNeed.UNLIMITED: 2}


class Oracle:
    def __init__(self, catalog: Catalog, prices: PriceService) -> None:
        self.c, self.p = catalog, prices

    def hard_ok(self, item_id: str, g: Preferences) -> bool:
        item = self.c.get(item_id)
        if item is None:
            return False
        if isinstance(item, Phone):
            if g.product_type not in (None, ProductType.PHONE):
                return False
            if g.os and item.os != g.os:
                return False
            if item.brand in g.brands_exclude or (g.brands_include and item.brand not in g.brands_include):
                return False
            if g.tiers and item.tier not in g.tiers:
                return False
            if g.budget_max and (self.p.live_price(item.id) or 0) > g.budget_max:
                return False
            return all(item.features.get(f, 0) >= HAS_FEATURE for f in g.must_have)
        if isinstance(item, Accessory):
            if g.product_type != ProductType.ACCESSORY:
                return False
            if g.accessory_categories and item.category not in g.accessory_categories:
                return False
            if g.for_phone_id and item.compatible_with != ["*"] and g.for_phone_id not in item.compatible_with:
                return False
            if g.budget_max and (self.p.live_price(item.id) or 0) > g.budget_max:
                return False
            return all(f in item.traits for f in g.must_have)
        assert isinstance(item, Plan)
        if g.product_type != ProductType.PLAN:
            return False
        lines = g.lines or 1
        if item.max_lines < lines or (g.data_need and ORDER[item.data] < ORDER[g.data_need]):
            return False
        if any(x not in item.perks for x in g.plan_perks):
            return False
        return not (g.budget_max and self.p.plan_monthly_total(item, lines) > g.budget_max)

    def gain(self, item_id: str, g: Preferences) -> float:
        """0 if a hard constraint fails, else 1 + 2 x soft fit (range 1..3)."""
        if not self.hard_ok(item_id, g):
            return 0.0
        item = self.c.get(item_id)
        soft = list(dict.fromkeys([*g.nice_to_have, *[f for u in g.use_cases for f in USE_CASE_IMPLIES[u]]]))
        if isinstance(item, Phone) and soft:
            fit = sum(item.features.get(f, 0.0) for f in soft) / len(soft)
        elif isinstance(item, Accessory) and soft:
            fit = sum(1.0 for f in soft if f in item.traits) / len(soft)
        else:
            fit = 0.5
        return 1.0 + 2.0 * fit

    def universe(self, g: Preferences) -> list[str]:
        if g.product_type == ProductType.ACCESSORY:
            return [a.id for a in self.c.accessories]
        if g.product_type == ProductType.PLAN:
            return [p.id for p in self.c.plans]
        return [p.id for p in self.c.phones]

    def relevant(self, g: Preferences, exclude: set[str]) -> dict[str, float]:
        return {i: self.gain(i, g) for i in self.universe(g) if i not in exclude and self.hard_ok(i, g)}
