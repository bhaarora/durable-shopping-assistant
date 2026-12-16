"""Reply composition in code. The model writes reasons; code writes everything else.

Prices, product names and the structure of the reply come from code, so the
model cannot misstate a price or rename a product.
"""

from __future__ import annotations

from shopassist.models import Blocker, Candidate, Preferences, ShownProduct
from shopassist.taxonomy import FEATURE_PHRASE, Feature, ProductType, UseCase

USE_CASE_PHRASE = {
    UseCase.KIDS: "for a child",
    UseCase.SENIORS: "for an older adult",
    UseCase.CREATORS: "for creating content",
    UseCase.GAMERS: "for gaming",
    UseCase.TRAVEL_BUSINESS: "for travel and work",
}

CLARIFY = {
    "product_type": "Happy to help. Are you shopping for a phone, an accessory, or a plan?",
    "phone": "Happy to help. What matters most to you: camera, battery life, durability, screen size, or price? "
             "Any budget, or a preference for Android or iOS?",
    "accessory": "Which phone is it for, and what are you after: a case, a screen protector, a charger, earbuds, or a power bank?",
    "plan": "How many lines do you need, and roughly how much data: light, moderate, or unlimited?",
    "compare": "Which two products would you like me to compare?",
}

GREETING = ("Hi! I can help you choose a phone, an accessory, or a plan. "
            "Tell me who it's for and what matters most, and I'll suggest two options.")

OUT_OF_SCOPE = ("I can't help with that here. For trade-ins, upgrades, billing, orders or home services, "
                "a store specialist or your account page is the right place. "
                "I can help you choose a phone, an accessory, or a plan.")

FALLBACK = ("I'm not sure I understood. I can recommend phones, accessories and plans, compare two products, "
            "or answer a question about one. What are you looking for?")

RELAXED_PHRASE = {
    "tiers": "the price tier",
    "brands_include": "the brand",
    "must_have": "one of your must-have features",
    "budget": "the budget (by up to 15%)",
}


def money(x: float | None) -> str:
    if x is None:
        return "price unavailable"
    return f"${x:,.0f}" if x == int(x) else f"${x:,.2f}"


def needs_phrase(p: Preferences) -> str:
    bits = [USE_CASE_PHRASE[u] for u in p.use_cases[:1]]
    feats = [FEATURE_PHRASE[f] for f in p.must_have[:2]]
    if feats:
        bits.append("with " + " and ".join(feats))
    if p.budget_max:
        bits.append(f"under {money(p.budget_max)}")
    return (" " + ", ".join(bits)) if bits else ""


def recommendation_reply(products: list[ShownProduct], prefs: Preferences, relaxed: list[str],
                         more_options: bool, unchanged: bool = False) -> str:
    kind = {ProductType.PHONE: "phone", ProductType.ACCESSORY: "accessory", ProductType.PLAN: "plan"}[
        prefs.product_type or ProductType.PHONE]
    n = len(products)
    words = {1: "one", 2: "two", 3: "three"}
    if n == 1:
        head = f"Only one {kind} matches everything{needs_phrase(prefs)}:"
    else:
        more = " more" if more_options else ""
        head = f"Here are {words.get(n, str(n))}{more} {kind} picks{needs_phrase(prefs)}:"
    if unchanged:
        head = f"{'This still fits' if n == 1 else 'These still fit'} best{needs_phrase(prefs)}:"
    lines = [head]
    for i, sp in enumerate(products, 1):
        lines.append(f"{i}. {sp.name} ({sp.price_label}): {sp.reason}")
    if relaxed:
        lines.append("Nothing matched everything, so I loosened " + " and ".join(RELAXED_PHRASE.get(r, r) for r in relaxed) + ".")
    follow = {
        "phone": "Want something cheaper, a different brand, or a case to go with it?",
        "accessory": "Want a different style, or something for another phone?",
        "plan": "Want to change the number of lines or the amount of data?",
    }[kind]
    lines.append(follow)
    return "\n".join(lines)


def no_match_reply(prefs: Preferences, blockers: list[Blocker], names: dict[str, str] | None = None) -> str:
    if not blockers:
        return ("I couldn't find anything that matches all of that. "
                "Could you loosen one requirement, such as the budget or a must-have feature?")
    offers = []
    for b in blockers[:2]:
        kind, _, val = b.constraint.partition(":")
        if kind == "os":
            label = {"ios": "iOS", "android": "Android"}.get(val, val)
            offers.append(f"drop the {label} requirement ({b.matches_without} options)")
        elif kind == "must_have":
            offers.append(f"go without {FEATURE_PHRASE.get(Feature(val), val)} ({b.matches_without} options)")
        elif kind == "budget":
            offers.append(f"raise the budget ({b.matches_without} options)")
        elif kind == "brands_include":
            offers.append(f"consider other brands ({b.matches_without} options)")
        elif kind == "tiers":
            offers.append(f"look at other price tiers ({b.matches_without} options)")
    return "Nothing in the catalog has all of that together. I can " + ", or ".join(offers) + ". Which would you prefer?"


def compare_reply(cands: list[Candidate], prices: dict[str, float]) -> str:
    a, b = cands[0], cands[1]
    fa, fb = set(a.features), set(b.features)
    only_a = sorted(fa - fb)[:3]
    only_b = sorted(fb - fa)[:3]
    both = sorted(fa & fb)[:3]
    lines = [f"{a.name} ({money(prices.get(a.id))}) vs {b.name} ({money(prices.get(b.id))}):"]
    if both:
        lines.append("Both have " + ", ".join(FEATURE_PHRASE[f] for f in both) + ".")
    if only_a:
        lines.append(f"Only the {a.name} has " + ", ".join(FEATURE_PHRASE[f] for f in only_a) + ".")
    if only_b:
        lines.append(f"Only the {b.name} has " + ", ".join(FEATURE_PHRASE[f] for f in only_b) + ".")
    for key in ("screen", "battery", "camera"):
        if key in a.facts and key in b.facts:
            lines.append(f"{key.capitalize()}: {a.facts[key]} vs {b.facts[key]}.")
    lines.append("Which matters more to you? I can recommend one.")
    return "\n".join(lines)


def feature_answer(c: Candidate, feature: Feature, price: float | None) -> str:
    has = feature in c.features
    phrase = FEATURE_PHRASE[feature]
    if has:
        return f"Yes. The {c.name} has {phrase}. It's {money(price)} today. Want options like it?"
    return f"No. The {c.name} doesn't have {phrase}. Want me to find phones that do?"


def product_summary(c: Candidate, price: float | None) -> str:
    feats = ", ".join(FEATURE_PHRASE[f] for f in c.features[:4])
    facts = "; ".join(f"{k.replace('_', ' ')}: {v}" for k, v in list(c.facts.items())[:4])
    return f"The {c.name} is {money(price)} today. Highlights: {feats}. {facts}."


def unknown_product_reply(name: str) -> str:
    return (f"I can't find the {name} in our catalog, so I can't confirm it exists or what it offers. "
            "I can show you similar phones we do carry, or compare two that we have. What matters most to you?")
