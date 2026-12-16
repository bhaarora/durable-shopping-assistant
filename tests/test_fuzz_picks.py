"""Property test: deterministic picks must always pass the same validators as model picks."""

import random

from shopassist.guardrails import check_picks
from shopassist.models import Preferences, SessionState
from shopassist.picking import template_picks
from shopassist.pipeline import _pick_count, carry_summary
from shopassist.ranker import Ranker
from shopassist.router import Route
from shopassist.taxonomy import AccessoryCategory, Feature, Intent, Path, Tier, UseCase


def test_template_picks_always_validate(services):
    rng = random.Random(7)
    ranker = Ranker(services.catalog, services.prices)
    phones = [p.id for p in services.catalog.phones]
    cats = list(AccessoryCategory)
    checked = 0
    for _ in range(3000):
        if rng.random() < 0.5:
            prefs = Preferences(product_type="phone", must_have=rng.sample(list(Feature), rng.randint(0, 2)),
                                use_cases=rng.sample(list(UseCase), rng.randint(0, 2)),
                                tiers=rng.sample(list(Tier), rng.randint(0, 1)),
                                budget_max=rng.choice([None, 150, 300, 500, 800, 1200]),
                                os=rng.choice([None, "android", "ios"]))
        else:
            prefs = Preferences(product_type="accessory", accessory_categories=rng.sample(cats, rng.randint(1, 3)),
                                for_phone_id=rng.choice([None, *phones]), budget_max=rng.choice([None, 30, 60, 200]))
        res = ranker.retrieve(prefs, [], 8)
        if not res.candidates:
            continue
        n = _pick_count(Route(Path.RECOMMEND, Intent.RECOMMEND, preferences=prefs), res.candidates)
        chk = check_picks(template_picks(res.candidates, prefs, n), res.candidates, n)
        assert chk.ok, (prefs.model_dump(exclude_defaults=True), chk.errors)
        checked += 1
    assert checked > 1500


def test_category_without_candidates_does_not_trigger_repair(services):
    import asyncio

    from shopassist.local import LocalSession

    r = asyncio.run(LocalSession("f1", services).send("I need a case, a charger and earbuds for the Dune Go 2"))
    assert "pick_repair" not in r.fallbacks and r.products


def test_summary_that_lands_mid_turn_is_kept():
    old = SessionState(session_id="s", summary="", summary_turn=0)
    landed = old.model_copy(update={"summary": "kid phone", "summary_turn": 3})
    assert carry_summary(old, landed).summary == "kid phone"
    newer = old.model_copy(update={"summary": "newest", "summary_turn": 4})
    assert carry_summary(newer, landed).summary == "newest"


def test_free_text_drops_invented_models_but_keeps_echo():
    from shopassist.guardrails import strip_unknown_models

    text = "The Halo 16 is tough. The Nimbus 25 Ultra is better. eSIM is built in."
    assert strip_unknown_models(text, ["Halo 16"]) == "The Halo 16 is tough. eSIM is built in."
    assert "Nimbus 25 Ultra" in strip_unknown_models(text, ["Halo 16"], echo="is the Nimbus 25 Ultra good?")
