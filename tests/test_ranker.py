from shopassist.models import Preferences
from shopassist.ranker import Ranker
from shopassist.taxonomy import HAS_FEATURE, OS, Feature


def r(services):
    return Ranker(services.catalog, services.prices)


def test_hard_filters_hold(services):
    prefs = Preferences(product_type="phone", must_have=["rugged", "parental_controls"], os="android", budget_max=500)
    res = r(services).retrieve(prefs, [])
    assert res.candidates and not res.relaxed
    for c in res.candidates:
        p = services.catalog.phone(c.id)
        assert p.os == OS.ANDROID
        assert services.prices.live_price(c.id) <= 500
        assert p.features[Feature.RUGGED] >= HAS_FEATURE and p.features[Feature.PARENTAL_CONTROLS] >= HAS_FEATURE


def test_explicit_no_is_never_relaxed(services):
    prefs = Preferences(product_type="phone", os="ios", brands_exclude=["Halo"])
    res = r(services).retrieve(prefs, [])
    assert res.candidates == []  # every iOS phone is a Halo


def test_relaxation_is_reported(services):
    prefs = Preferences(product_type="phone", must_have=["stylus", "rugged"], budget_max=400)
    res = r(services).retrieve(prefs, [])
    assert res.candidates and res.relaxed


def test_exclude_shown(services):
    prefs = Preferences(product_type="phone", use_cases=["kids"])
    first = r(services).retrieve(prefs, [])
    shown = [c.id for c in first.candidates[:2]]
    second = r(services).retrieve(prefs, shown)
    assert not set(shown) & {c.id for c in second.candidates}


def test_diversity_avoids_one_brand_wall(services):
    res = r(services).retrieve(Preferences(product_type="phone", use_cases=["creators"]), [])
    brands = [c.brand for c in res.candidates]
    assert len(set(brands)) >= 4


def test_diagnose_empty_names_the_blocker(services):
    d = r(services).diagnose_empty(Preferences(product_type="phone", must_have=["stylus"], os="ios"), [])
    assert {name for name, _ in d} == {"must_have:stylus", "os:ios"}


def test_accessories_compatible_and_cover_categories(services):
    prefs = Preferences(product_type="accessory", accessory_categories=["case", "screen_protector"], for_phone_id="halo-16")
    res = r(services).retrieve(prefs, [])
    cats = {services.catalog.get(c.id).category.value for c in res.candidates[:2]}
    assert cats == {"case", "screen_protector"}
    for c in res.candidates:
        a = services.catalog.get(c.id)
        assert a.compatible_with == ["*"] or "halo-16" in a.compatible_with


def test_plans_respect_lines_and_data(services):
    prefs = Preferences(product_type="plan", lines=4, data_need="unlimited", budget_max=230)
    res = r(services).retrieve(prefs, [])
    assert res.candidates
    for c in res.candidates:
        plan = services.catalog.get(c.id)
        assert plan.data.value == "unlimited"
        assert services.prices.plan_monthly_total(plan, 4) <= 230
