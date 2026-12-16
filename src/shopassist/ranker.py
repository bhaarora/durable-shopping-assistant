"""Candidate retrieval: hard filters, a relaxation ladder, scoring, diversity.

All code, no model. The catalog is structured records, so structured filters
beat embeddings here: "under $400, Android, rugged" is a query, not a vibe.

Two rules the ladder never breaks:
  * an explicit "no" (OS, excluded brand) is never relaxed;
  * every relaxation is reported, so the reply can say what was loosened.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from shopassist.catalog import Catalog
from shopassist.models import Accessory, Candidate, Phone, Plan, Preferences
from shopassist.pricing import PriceService
from shopassist.taxonomy import (
    HAS_FEATURE,
    PRICE_SENSITIVE_USE_CASES,
    USE_CASE_IMPLIES,
    DataNeed,
    Feature,
    Tier,
)

DATA_ORDER = {DataNeed.LIGHT: 0, DataNeed.MODERATE: 1, DataNeed.UNLIMITED: 2}


@dataclass(frozen=True)
class RankConfig:
    w_relevance: float = 0.70  # split between explicit features and use-case fit
    w_quality: float = 0.12
    w_recency: float = 0.05
    w_value_sensitive: float = 0.13  # kids or a budget tier: cheaper really is better
    w_value_budget_only: float = 0.04  # a budget cap alone: stay under it, don't chase cheap
    mmr_lambda: float = 0.8
    budget_stretch: float = 0.15


@dataclass
class RankResult:
    candidates: list[Candidate]
    relaxed: list[str] = field(default_factory=list)
    pool_size: int = 0


def implied_weights(prefs: Preferences) -> dict[Feature, float]:
    w: dict[Feature, float] = {}
    for uc in prefs.use_cases:
        for f, v in USE_CASE_IMPLIES[uc].items():
            w[f] = max(w.get(f, 0.0), v)
    return w


def price_sensitive(prefs: Preferences) -> bool:
    return Tier.BUDGET in prefs.tiers or any(u in PRICE_SENSITIVE_USE_CASES for u in prefs.use_cases)


class Ranker:
    def __init__(self, catalog: Catalog, prices: PriceService, config: RankConfig | None = None) -> None:
        self.catalog = catalog
        self.prices = prices
        self.cfg = config or RankConfig()

    # ------------------------------------------------------------------
    def retrieve(self, prefs: Preferences, exclude: list[str], k: int = 8) -> RankResult:
        from shopassist.taxonomy import ProductType

        if prefs.product_type == ProductType.ACCESSORY:
            return self._accessories(prefs, set(exclude), k)
        if prefs.product_type == ProductType.PLAN:
            return self._plans(prefs, set(exclude), k)
        return self._phones(prefs, set(exclude), k)

    # ------------------------------------------------------------------ phones
    def phone_passes(self, p: Phone, prefs: Preferences, relax: set[str]) -> bool:
        if prefs.os and p.os != prefs.os:
            return False  # explicit: never relaxed
        if p.brand in prefs.brands_exclude:
            return False  # explicit: never relaxed
        if prefs.brands_include and "brands_include" not in relax and p.brand not in prefs.brands_include:
            return False
        if prefs.tiers and "tiers" not in relax and p.tier not in prefs.tiers:
            return False
        if prefs.budget_max:
            limit = prefs.budget_max * (1 + self.cfg.budget_stretch if "budget" in relax else 1)
            price = self.prices.live_price(p.id) or p.list_price
            if price > limit:
                return False
        missing = sum(1 for f in prefs.must_have if p.features.get(f, 0.0) < HAS_FEATURE)
        allowed = 1 if "must_have" in relax else 0
        return missing <= allowed

    def _ladder(self, prefs: Preferences) -> list[set[str]]:
        steps: list[set[str]] = [set()]
        order = []
        if prefs.tiers:
            order.append("tiers")
        if prefs.brands_include:
            order.append("brands_include")
        if len(prefs.must_have) >= 2:
            order.append("must_have")
        if prefs.budget_max:
            order.append("budget")
        acc: set[str] = set()
        for step in order:
            acc = acc | {step}
            steps.append(set(acc))
        return steps

    def score_phone(self, p: Phone, prefs: Preferences, pool: list[Phone]) -> float:
        c = self.cfg
        explicit_feats = list(dict.fromkeys([*prefs.must_have, *prefs.nice_to_have]))
        implied = implied_weights(prefs)
        parts: list[tuple[float, float]] = []  # (weight, value)
        explicit_share = 0.0 if not explicit_feats else (1.0 if not implied else 0.64)
        if explicit_feats:
            must_w = {f: 1.0 for f in prefs.must_have}
            tot = sum(must_w.get(f, 0.7) for f in explicit_feats)
            val = sum(must_w.get(f, 0.7) * p.features.get(f, 0.0) for f in explicit_feats) / tot
            parts.append((c.w_relevance * explicit_share, val))
        if implied:
            val = sum(w * p.features.get(f, 0.0) for f, w in implied.items()) / sum(implied.values())
            parts.append((c.w_relevance * (1.0 - explicit_share), val))
        parts.append((c.w_quality, max(0.0, min(1.0, (p.rating - 3.5) / 1.5))))
        parts.append((c.w_recency, 1.0 if p.release_year >= 2026 else 0.5))
        w_value = c.w_value_sensitive if price_sensitive(prefs) else c.w_value_budget_only if prefs.budget_max else 0.0
        if w_value and len(pool) > 1:
            prices = [self.prices.live_price(x.id) or x.list_price for x in pool]
            lo, hi = min(prices), max(prices)
            mine = self.prices.live_price(p.id) or p.list_price
            parts.append((w_value, 1.0 - (mine - lo) / (hi - lo) if hi > lo else 1.0))
        total_w = sum(w for w, _ in parts)
        return sum(w * v for w, v in parts) / total_w

    @staticmethod
    def _similarity(a: Phone, b: Phone) -> float:
        fa = {f for f, v in a.features.items() if v >= HAS_FEATURE}
        fb = {f for f, v in b.features.items() if v >= HAS_FEATURE}
        jac = len(fa & fb) / len(fa | fb) if fa | fb else 0.0
        return 0.6 * jac + 0.4 * (1.0 if a.brand == b.brand else 0.0)

    def _mmr(self, scored: list[tuple[Phone, float]], k: int) -> list[tuple[Phone, float]]:
        lam = self.cfg.mmr_lambda
        chosen: list[tuple[Phone, float]] = []
        rest = sorted(scored, key=lambda x: (-x[1], x[0].id))
        while rest and len(chosen) < k:
            def mmr(item: tuple[Phone, float]) -> tuple[float, str]:
                sim = max((self._similarity(item[0], c[0]) for c in chosen), default=0.0)
                return (lam * item[1] - (1 - lam) * sim, item[0].id)

            best = max(rest, key=lambda it: (mmr(it)[0], -ord(it[0].id[0])))
            chosen.append(best)
            rest.remove(best)
        return chosen

    def _phones(self, prefs: Preferences, exclude: set[str], k: int) -> RankResult:
        base = [p for p in self.catalog.phones if p.id not in exclude]
        relaxed: set[str] = set()
        pool: list[Phone] = []
        for relax in self._ladder(prefs):
            pool = [p for p in base if self.phone_passes(p, prefs, relax)]
            relaxed = relax
            if pool:  # show fewer rather than pad with products that miss a requirement
                break
        scored = [(p, self.score_phone(p, prefs, pool)) for p in pool]
        picked = self._mmr(scored, k)
        return RankResult(
            candidates=[self.catalog.to_candidate(p.id, s) for p, s in picked],
            relaxed=sorted(relaxed),
            pool_size=len(pool),
        )

    def diagnose_empty(self, prefs: Preferences, exclude: list[str]) -> list[tuple[str, int]]:
        """When nothing matches, find which single constraint blocks the result.

        Returns (constraint, matches_without_it) pairs, best first, so the reply
        can offer a concrete trade instead of a dead end.
        """
        ex = set(exclude)
        base = [p for p in self.catalog.phones if p.id not in ex]
        options: list[tuple[str, Preferences]] = []
        if prefs.os:
            options.append((f"os:{prefs.os.value}", prefs.model_copy(update={"os": None})))
        for f in prefs.must_have:
            options.append((f"must_have:{f.value}", prefs.model_copy(update={"must_have": [x for x in prefs.must_have if x != f]})))
        if prefs.budget_max:
            options.append(("budget", prefs.model_copy(update={"budget_max": None})))
        if prefs.brands_include:
            options.append(("brands_include", prefs.model_copy(update={"brands_include": []})))
        if prefs.tiers:
            options.append(("tiers", prefs.model_copy(update={"tiers": []})))
        out = []
        for name, alt in options:
            n = sum(1 for p in base if self.phone_passes(p, alt, set()))
            if n:
                out.append((name, n))
        return sorted(out, key=lambda x: -x[1])

    # ------------------------------------------------------------- accessories
    def accessory_passes(self, a: Accessory, prefs: Preferences, relax: set[str]) -> bool:
        if prefs.accessory_categories and a.category not in prefs.accessory_categories:
            return False
        if prefs.for_phone_id and a.compatible_with != ["*"] and prefs.for_phone_id not in a.compatible_with:
            return False
        if a.brand in prefs.brands_exclude:
            return False
        if prefs.brands_include and "brands_include" not in relax and a.brand not in prefs.brands_include:
            return False
        if prefs.budget_max:
            limit = prefs.budget_max * (1 + self.cfg.budget_stretch if "budget" in relax else 1)
            if (self.prices.live_price(a.id) or a.list_price) > limit:
                return False
        return "must_have" in relax or all(f in a.traits for f in prefs.must_have)

    def _accessories(self, prefs: Preferences, exclude: set[str], k: int) -> RankResult:
        base = [a for a in self.catalog.accessories if a.id not in exclude]
        steps = [set(), {"must_have"}, {"must_have", "brands_include"}, {"must_have", "brands_include", "budget"}]
        pool: list[Accessory] = []
        used: set[str] = set()
        for relax in steps:
            pool = [a for a in base if self.accessory_passes(a, prefs, relax)]
            used = relax
            if pool:  # same rule as phones: never pad with misses
                break
        wanted = set(prefs.must_have) | set(prefs.nice_to_have) | set(implied_weights(prefs))

        def score(a: Accessory) -> float:
            trait = len(wanted & set(a.traits)) / len(wanted) if wanted else 0.5
            fit = 1.0 if prefs.for_phone_id and prefs.for_phone_id in a.compatible_with else 0.6
            return 0.45 * (a.rating - 3.5) / 1.5 + 0.4 * trait + 0.15 * fit

        ranked = sorted(pool, key=lambda a: (-score(a), a.id))
        # Round-robin across requested categories so every category is covered.
        cats = prefs.accessory_categories or list(dict.fromkeys(a.category for a in ranked))
        buckets = {c: [a for a in ranked if a.category == c] for c in cats}
        ordered: list[Accessory] = []
        while len(ordered) < min(k, len(ranked)) and any(buckets.values()):
            for c in cats:
                if buckets[c]:
                    ordered.append(buckets[c].pop(0))
        relaxed = sorted(r for r in used if (r != "must_have" or prefs.must_have)
                         and (r != "brands_include" or prefs.brands_include) and (r != "budget" or prefs.budget_max))
        return RankResult(
            candidates=[self.catalog.to_candidate(a.id, score(a)) for a in ordered[:k]],
            relaxed=relaxed,
            pool_size=len(pool),
        )

    # ------------------------------------------------------------------- plans
    def _plans(self, prefs: Preferences, exclude: set[str], k: int) -> RankResult:
        lines = prefs.lines or 1
        need = DATA_ORDER[prefs.data_need] if prefs.data_need else 0
        relaxed: list[str] = []

        def ok(p: Plan, stretch: bool) -> bool:
            if p.id in exclude or p.max_lines < lines or DATA_ORDER[p.data] < need:
                return False
            if any(x not in p.perks for x in prefs.plan_perks):
                return False
            if prefs.budget_max:
                limit = prefs.budget_max * (1 + self.cfg.budget_stretch if stretch else 1)
                if self.prices.plan_monthly_total(p, lines) > limit:
                    return False
            return True

        pool = [p for p in self.catalog.plans if ok(p, False)]
        if len(pool) < 1 and prefs.budget_max:
            pool = [p for p in self.catalog.plans if ok(p, True)]
            relaxed = ["budget"]
        totals = {p.id: self.prices.plan_monthly_total(p, lines) for p in pool}
        hi = max(totals.values(), default=1.0)

        def score(p: Plan) -> float:
            over = DATA_ORDER[p.data] - need
            fit = 1.0 if over == 0 else 0.6 if over == 1 else 0.3
            return 0.5 * (1 - totals[p.id] / hi) + 0.4 * fit + 0.1 * len(p.perks) / 3

        ranked = sorted(pool, key=lambda p: (-score(p), p.id))[:k]
        cands = []
        for p in ranked:
            c = self.catalog.to_candidate(p.id, score(p))
            c.facts["monthly_total"] = f"for {lines} line(s)"
            cands.append(c)
        return RankResult(candidates=cands, relaxed=relaxed, pool_size=len(pool))
