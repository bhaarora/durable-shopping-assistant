"""Deterministic picking and reason templates.

Used two ways: as the rules backend's picker, and as the last rung of the
fallback ladder when the model's picks fail validation twice. Every reason
cites only features the candidate row actually has, so it is grounded by
construction.
"""

from __future__ import annotations

from shopassist.models import Candidate, Pick, Preferences
from shopassist.ranker import implied_weights
from shopassist.taxonomy import FEATURE_PHRASE, Feature, ProductType


def wanted_features(prefs: Preferences) -> list[Feature]:
    implied = sorted(implied_weights(prefs).items(), key=lambda x: -x[1])
    return list(dict.fromkeys([*prefs.must_have, *prefs.nice_to_have, *[f for f, _ in implied]]))


def reason_for(c: Candidate, prefs: Preferences) -> Pick:
    wanted = wanted_features(prefs)
    hits = [f for f in wanted if f in c.features][:2]
    if c.product_type == ProductType.PHONE:
        if not hits:
            hits = c.features[:2]
        if not hits:
            return Pick(product_id=c.id, reason="A well-rated all-rounder.", cited_features=[])
        text = "Has " + " and ".join(FEATURE_PHRASE[f] for f in hits) + "."
        if c.tier and c.tier.value in ("budget", "midrange") and len(hits) < 2:
            text += " A good value pick."
        return Pick(product_id=c.id, reason=text, cited_features=hits)
    if c.product_type == ProductType.ACCESSORY:
        cat = c.facts.get("category", "accessory").replace("_", " ")
        text = f"A top-rated {cat}"
        if hits:
            text += " with " + " and ".join(FEATURE_PHRASE[f] for f in hits)
        return Pick(product_id=c.id, reason=text + ".", cited_features=hits)
    perks = c.facts.get("perks", "none")
    text = f"{c.facts.get('data', '').capitalize()} data"
    if perks != "none":
        text += f" with {perks}"
    return Pick(product_id=c.id, reason=text + ".", cited_features=[])


def _jaccard(a: Candidate, b: Candidate) -> float:
    sa, sb = set(a.features), set(b.features)
    return len(sa & sb) / len(sa | sb) if sa | sb else 0.0


def template_picks(cands: list[Candidate], prefs: Preferences, n: int = 2,
                   avoid: tuple[str, ...] = ()) -> list[Pick]:
    pool = sorted((c for c in cands if c.id not in avoid), key=lambda c: (-c.score, c.id))
    if not pool:
        return []
    cats = prefs.accessory_categories
    if prefs.product_type == ProductType.ACCESSORY and len(cats) >= 2:
        # One pick per requested category, so "case and screen protector" gets both.
        per_cat = []
        for cat in cats:
            best = next((c for c in pool if c.facts.get("category") == cat.value and c not in per_cat), None)
            if best:
                per_cat.append(best)
        if per_cat:
            # a category with no candidate leaves a slot: fill it from the rest of the pool
            per_cat += [c for c in pool if c not in per_cat][: max(0, n - len(per_cat))]
            return [reason_for(c, prefs) for c in per_cat[:n]]
    chosen = [pool[0]]
    while len(chosen) < n and len(chosen) < len(pool):
        rest = [c for c in pool[:6] if c not in chosen] or [c for c in pool if c not in chosen]

        def value(c: Candidate) -> float:
            same_brand = any(c.brand and c.brand == x.brand for x in chosen)
            overlap = max(_jaccard(c, x) for x in chosen)
            return c.score - 0.08 * same_brand - 0.05 * overlap

        chosen.append(max(rest, key=lambda c: (value(c), c.id)))
    return [reason_for(c, prefs) for c in chosen[:n]]
