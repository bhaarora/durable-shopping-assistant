"""Code router: decides what runs next. No model call.

A supervisor model that can only answer with a few fixed names is an
if-statement paying a model round trip. This module is that if-statement.
It also owns preference merging, so follow-ups ("only Android", "cheaper",
"show me others") are deterministic and testable.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from shopassist.models import CLEARABLE_FIELDS, Preferences, SessionState, Understanding
from shopassist.taxonomy import Feature, Intent, Path, ProductType


@dataclass
class Route:
    path: Path
    intent: Intent
    preferences: Preferences | None = None
    exclude_ids: list[str] = field(default_factory=list)
    product_ids: list[str] = field(default_factory=list)
    asked_feature: Feature | None = None
    clarify_for: str = ""  # "phone", "accessory", "plan", "product_type", "compare"


def _union(a: list, b: list) -> list:
    return list(dict.fromkeys([*a, *b]))


def infer_product_type(u: Understanding, prev: Preferences) -> ProductType | None:
    if u.product_type:
        return u.product_type
    if u.accessory_categories:
        return ProductType.ACCESSORY
    if u.lines or u.data_need or u.plan_perks:
        return ProductType.PLAN
    if u.must_have or u.nice_to_have or u.use_cases or u.tiers or u.os or u.brands_include:
        return ProductType.PHONE
    return prev.product_type


def merge_preferences(prev: Preferences, u: Understanding, intent: Intent, state: SessionState,
                      phone_ids: set[str] | None = None) -> Preferences:
    new_type = infer_product_type(u, prev)
    if intent == Intent.RECOMMEND:
        base = Preferences(product_type=new_type)  # a new need starts clean
    elif new_type and prev.product_type and new_type != prev.product_type:
        base = Preferences(product_type=new_type)  # a follow-up that switches category
    else:
        base = prev.model_copy(deep=True)
        base.product_type = new_type or prev.product_type

    p = base
    p.must_have = _union(p.must_have, u.must_have)
    p.nice_to_have = [f for f in _union(p.nice_to_have, u.nice_to_have) if f not in p.must_have]
    p.use_cases = _union(p.use_cases, u.use_cases)
    p.accessory_categories = _union(p.accessory_categories, u.accessory_categories)
    p.plan_perks = _union(p.plan_perks, u.plan_perks)
    if u.tiers:
        p.tiers = list(u.tiers)
    if u.budget_max:
        p.budget_max = float(u.budget_max)
    if u.os:
        p.os = u.os
    if u.lines:
        p.lines = u.lines
    if u.data_need:
        p.data_need = u.data_need
    for b in u.brands_include:
        p.brands_include = _union(p.brands_include, [b])
        p.brands_exclude = [x for x in p.brands_exclude if x != b]
    for b in u.brands_exclude:
        p.brands_exclude = _union(p.brands_exclude, [b])
        p.brands_include = [x for x in p.brands_include if x != b]

    # Accessories: which phone are they for?
    named_phones = [i for i in u.named_product_ids if phone_ids is None or i in phone_ids]
    if p.product_type == ProductType.ACCESSORY and named_phones:
        p.for_phone_id = named_phones[0]

    if u.price_direction == "lower":
        shown = [v for k, v in state.last_prices.items() if k in state.last_recommended_ids]
        if shown:
            p.budget_max = round(min(shown) * 0.9, 0)
            p.tiers = []
    elif u.price_direction == "higher":
        p.budget_max = None

    for name in u.clear_fields:
        if name in CLEARABLE_FIELDS:
            setattr(p, name, [] if isinstance(getattr(p, name), list) else None)
    return p


def _adds_constraints(u: Understanding) -> bool:
    return bool(u.must_have or u.nice_to_have or u.use_cases or u.tiers or u.budget_max or u.os
                or u.brands_include or u.accessory_categories or u.lines or u.data_need or u.plan_perks)


def needs_clarification(p: Preferences) -> str:
    if p.product_type is None:
        return "product_type"
    if p.product_type == ProductType.PHONE and not p.has_signal():
        return "phone"
    if p.product_type == ProductType.ACCESSORY and not (p.accessory_categories or p.for_phone_id):
        return "accessory"
    if p.product_type == ProductType.PLAN and not (p.lines or p.data_need or p.plan_perks or p.budget_max):
        return "plan"
    return ""


def decide(u: Understanding, state: SessionState, phone_ids: set[str] | None = None) -> Route:
    intent = u.intent
    if intent == Intent.GREETING:
        return Route(Path.GREETING, intent)
    if intent == Intent.OUT_OF_SCOPE:
        return Route(Path.OUT_OF_SCOPE, intent)

    if intent == Intent.COMPARE:
        ids = list(dict.fromkeys(u.named_product_ids))
        if len(ids) < 2:
            ids = _union(ids, state.last_recommended_ids)
        if len(ids) >= 2:
            return Route(Path.COMPARE, intent, product_ids=ids[:3])
        if ids and u.unknown_product:
            return Route(Path.PRODUCT_ANSWER, Intent.PRODUCT_QUESTION, product_ids=ids[:1])
        return Route(Path.CLARIFY, intent, clarify_for="compare")

    if intent == Intent.PRODUCT_QUESTION:
        ids = u.named_product_ids or state.last_recommended_ids[:1]
        if ids:
            return Route(Path.PRODUCT_ANSWER, intent, product_ids=ids[:1], asked_feature=u.asked_feature)
        return Route(Path.OPEN_QUESTION, intent)

    if intent == Intent.GENERAL_QUESTION:
        return Route(Path.OPEN_QUESTION, intent, product_ids=u.named_product_ids[:2])

    if u.unknown_product and not u.named_product_ids:
        # Never let a model name we don't carry turn into a recommendation that implies we do.
        return Route(Path.PRODUCT_ANSWER, Intent.PRODUCT_QUESTION)

    if intent == Intent.OTHER:
        return Route(Path.FALLBACK, intent)

    # RECOMMEND, REFINE, MORE_OPTIONS
    has_context = bool(state.last_recommended_ids) or state.preferences.has_signal()
    if intent in (Intent.REFINE, Intent.MORE_OPTIONS) and not has_context:
        intent = Intent.RECOMMEND  # nothing to refine yet
    only_removes = not _adds_constraints(u) and bool(u.clear_fields or u.price_direction or u.brands_exclude)
    if intent == Intent.RECOMMEND and has_context and only_removes:
        intent = Intent.REFINE  # "any OS is fine then" loosens the current need; it is not a new one
    prefs = merge_preferences(state.preferences, u, intent, state, phone_ids)
    if prefs.product_type is None and prefs.has_signal():
        prefs.product_type = ProductType.PHONE
    gap = needs_clarification(prefs) if intent == Intent.RECOMMEND else ""
    if gap and gap not in state.clarified:  # ask once, never nag
        return Route(Path.CLARIFY, intent, preferences=prefs, clarify_for=gap)
    if prefs.product_type is None:
        prefs.product_type = ProductType.PHONE  # asked once already: show popular phones
    exclude = list(state.shown_ids) if intent == Intent.MORE_OPTIONS else []
    return Route(Path.RECOMMEND, intent, preferences=prefs, exclude_ids=exclude)
