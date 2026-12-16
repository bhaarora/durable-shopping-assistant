from shopassist.models import Preferences, SessionState, Understanding
from shopassist.router import decide, merge_preferences
from shopassist.taxonomy import Intent, Path


def state(**kw):
    return SessionState(session_id="s", **kw)


def test_supervisor_decisions_are_code():
    assert decide(Understanding(intent="greeting"), state()).path == Path.GREETING
    assert decide(Understanding(intent="out_of_scope"), state()).path == Path.OUT_OF_SCOPE
    assert decide(Understanding(intent="other"), state()).path == Path.FALLBACK
    assert decide(Understanding(intent="general_question"), state()).path == Path.OPEN_QUESTION


def test_clarify_once_then_proceed():
    u = Understanding(intent="recommend", product_type="phone")
    first = decide(u, state())
    assert first.path == Path.CLARIFY and first.clarify_for == "phone"
    second = decide(u, state(clarified=["phone"]))
    assert second.path == Path.RECOMMEND


def test_refine_merges_and_more_options_excludes():
    prev = Preferences(product_type="phone", use_cases=["kids"], must_have=["rugged"])
    st = state(preferences=prev, last_recommended_ids=["a", "b"], shown_ids=["a", "b"])
    r = decide(Understanding(intent="refine", os="android"), st)
    assert r.preferences.os == "android" and r.preferences.use_cases == ["kids"] and r.exclude_ids == []
    m = decide(Understanding(intent="more_options"), st)
    assert m.exclude_ids == ["a", "b"] and m.preferences.must_have == ["rugged"]


def test_new_need_starts_clean():
    st = state(preferences=Preferences(product_type="phone", use_cases=["kids"], budget_max=300))
    r = decide(Understanding(intent="recommend", use_cases=["gamers"]), st)
    assert r.preferences.use_cases == ["gamers"] and r.preferences.budget_max is None


def test_cheaper_sets_budget_from_live_prices():
    st = state(preferences=Preferences(product_type="phone"), last_recommended_ids=["a", "b"],
               last_prices={"a": 500.0, "b": 300.0})
    p = merge_preferences(st.preferences, Understanding(intent="refine", price_direction="lower"), Intent.REFINE, st)
    assert p.budget_max == 270


def test_brand_flip_include_to_exclude():
    st = state(preferences=Preferences(product_type="phone", brands_include=["Halo"]), last_recommended_ids=["x"])
    p = merge_preferences(st.preferences, Understanding(intent="refine", brands_exclude=["Halo"]), Intent.REFINE, st)
    assert p.brands_include == [] and p.brands_exclude == ["Halo"]


def test_compare_uses_shown_products():
    r = decide(Understanding(intent="compare"), state(last_recommended_ids=["a", "b"]))
    assert r.path == Path.COMPARE and r.product_ids == ["a", "b"]


def test_accessory_for_named_phone_only():
    u = Understanding(intent="recommend", product_type="accessory", named_product_ids=["kidsafe-bumper", "halo-16"])
    r = decide(u, state(), phone_ids={"halo-16"})
    assert r.preferences.for_phone_id == "halo-16"


def test_loosening_after_no_match_keeps_the_need():
    st = state(preferences=Preferences(product_type="phone", must_have=["stylus"], os="ios"))
    r = decide(Understanding(intent="recommend", clear_fields=["os"]), st)
    assert r.path == Path.RECOMMEND and r.preferences.os is None and r.preferences.must_have == ["stylus"]


def test_exclusion_only_follow_up_does_not_clarify():
    st = state(preferences=Preferences(product_type="phone", brands_include=["Halo"]), last_recommended_ids=["halo-16"])
    r = decide(Understanding(intent="refine", brands_exclude=["Halo"]), st)
    assert r.path == Path.RECOMMEND and r.preferences.brands_exclude == ["Halo"]


def test_unknown_model_never_becomes_a_recommendation():
    r = decide(Understanding(intent="recommend", brands_include=["Halo"], unknown_product="Halo 17"), state())
    assert r.path == Path.PRODUCT_ANSWER and r.product_ids == []


def test_compare_with_a_model_we_dont_carry_answers_for_the_one_we_do():
    u = Understanding(intent="compare", named_product_ids=["halo-16"], unknown_product="Nimbus Z Flip 9")
    r = decide(u, state())
    assert r.path == Path.PRODUCT_ANSWER and r.product_ids == ["halo-16"]
