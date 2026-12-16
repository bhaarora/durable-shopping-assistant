"""The gate must fail when it should. A gate that cannot fail is not a gate."""

import yaml

from evals.run import HERE, evaluate_gates


def report(**over):
    base = {
        "invariants": {"invented_product": 0, "price_mismatch": 0},
        "conversations": {"conversation_pass_rate": 1.0},
        "adversarial": {"adversarial_pass_rate": 1.0},
        "splits": {"dev": {"intent_accuracy": {"value": 1.0}, "path_accuracy": {"value": 1.0}, "feature_f1": 1.0,
                           "picks_hard_ok": 1.0, "ndcg_picks": 1.0, "honest_no_match": {"value": 1.0},
                           "spurious_constraint_rate": {"value": 0.0}}},
    }
    base.update(over)
    return base


def thresholds():
    return yaml.safe_load((HERE / "thresholds.yaml").read_text())


def test_clean_report_passes():
    assert evaluate_gates(report(), thresholds(), "rules") == []


def test_one_invented_product_fails():
    assert evaluate_gates(report(invariants={"invented_product": 1}), thresholds(), "rules")


def test_one_failed_conversation_fails():
    assert evaluate_gates(report(conversations={"conversation_pass_rate": 11 / 12}), thresholds(), "rules")


def test_one_failed_adversarial_case_fails():
    assert evaluate_gates(report(adversarial={"adversarial_pass_rate": 17 / 18}), thresholds(), "rules")


def test_metric_regression_fails():
    r = report()
    r["splits"]["dev"]["intent_accuracy"] = {"value": 0.85}
    assert any("intent_accuracy" in g for g in evaluate_gates(r, thresholds(), "rules"))


def test_over_extraction_fails_the_upper_bound():
    r = report()
    r["splits"]["dev"]["spurious_constraint_rate"] = {"value": 0.04}
    assert any("spurious_constraint_rate" in g for g in evaluate_gates(r, thresholds(), "rules"))


def test_unknown_model_detector_ignores_echo_and_catalog():
    from evals.run import unknown_models
    names = ["Halo 16", "Halo 16 Pro"]
    assert unknown_models("The Halo 16 Pro is great.", names, "") == []
    assert unknown_models("Try the Nimbus 25 instead.", names, "") == ["Nimbus 25"]
    assert unknown_models("I can't find the Nimbus 25.", names, "is the nimbus 25 out?") == []
