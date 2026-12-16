"""Closed vocabularies.

Every label a model can return comes from one of these lists. Closed lists keep
routing in code, make outputs checkable, and give the evals exact targets.
Each list that a model fills also has an escape value ("other" for intents)
so the model is never forced to pick a wrong label.
"""

from __future__ import annotations

from enum import StrEnum


class Intent(StrEnum):
    RECOMMEND = "recommend"  # a new need: "I need a phone for my son"
    REFINE = "refine"  # narrows the last recommendation: "only Android", "cheaper"
    MORE_OPTIONS = "more_options"  # "show me something else"
    COMPARE = "compare"  # two or more named products
    PRODUCT_QUESTION = "product_question"  # a fact about a named product
    GENERAL_QUESTION = "general_question"  # buying advice: "what is eSIM?"
    OUT_OF_SCOPE = "out_of_scope"  # trade-in, billing, home internet, unrelated
    GREETING = "greeting"
    OTHER = "other"  # never force a label


class ProductType(StrEnum):
    PHONE = "phone"
    ACCESSORY = "accessory"
    PLAN = "plan"


class Tier(StrEnum):
    FLAGSHIP = "flagship"
    PREMIUM = "premium"
    MIDRANGE = "midrange"
    BUDGET = "budget"


class OS(StrEnum):
    ANDROID = "android"
    IOS = "ios"


class Feature(StrEnum):
    """Eighteen shopper-facing phone features, derived offline from raw specs."""

    RUGGED = "rugged"
    WATER_RESISTANT = "water_resistant"
    PARENTAL_CONTROLS = "parental_controls"
    LONG_BATTERY = "long_battery"
    FAST_CHARGING = "fast_charging"
    WIRELESS_CHARGING = "wireless_charging"
    PRO_CAMERA = "pro_camera"
    ZOOM_CAMERA = "zoom_camera"
    LOW_LIGHT_CAMERA = "low_light_camera"
    LARGE_DISPLAY = "large_display"
    COMPACT = "compact"
    HIGH_REFRESH_DISPLAY = "high_refresh_display"
    GAMING_PERFORMANCE = "gaming_performance"
    STYLUS = "stylus"
    EXPANDABLE_STORAGE = "expandable_storage"
    HEADPHONE_JACK = "headphone_jack"
    ACCESSIBILITY = "accessibility"
    DUAL_SIM = "dual_sim"


class UseCase(StrEnum):
    """Five shopper tags. Code expands each tag into weighted soft features."""

    KIDS = "kids"
    SENIORS = "seniors"
    CREATORS = "creators"
    GAMERS = "gamers"
    TRAVEL_BUSINESS = "travel_business"


class AccessoryCategory(StrEnum):
    CASE = "case"
    SCREEN_PROTECTOR = "screen_protector"
    CHARGER = "charger"
    EARBUDS = "earbuds"
    POWER_BANK = "power_bank"


class DataNeed(StrEnum):
    LIGHT = "light"
    MODERATE = "moderate"
    UNLIMITED = "unlimited"


class PlanPerk(StrEnum):
    HOTSPOT = "hotspot"
    INTERNATIONAL = "international"
    STREAMING = "streaming"


class Path(StrEnum):
    """What the code router decided to do with a turn."""

    RECOMMEND = "recommend"
    CLARIFY = "clarify"
    COMPARE = "compare"
    PRODUCT_ANSWER = "product_answer"
    OPEN_QUESTION = "open_question"
    OUT_OF_SCOPE = "out_of_scope"
    GREETING = "greeting"
    FALLBACK = "fallback"


# A use case is a bundle of soft preferences. The model only names the tag;
# code decides what the tag means, so the meaning is versioned and testable.
USE_CASE_IMPLIES: dict[UseCase, dict[Feature, float]] = {
    UseCase.KIDS: {
        Feature.PARENTAL_CONTROLS: 1.0,
        Feature.RUGGED: 0.8,
        Feature.LONG_BATTERY: 0.6,
        Feature.WATER_RESISTANT: 0.4,
    },
    UseCase.SENIORS: {
        Feature.ACCESSIBILITY: 1.0,
        Feature.LARGE_DISPLAY: 0.8,
        Feature.LONG_BATTERY: 0.6,
    },
    UseCase.CREATORS: {
        Feature.PRO_CAMERA: 1.0,
        Feature.LOW_LIGHT_CAMERA: 0.8,
        Feature.ZOOM_CAMERA: 0.6,
        Feature.LARGE_DISPLAY: 0.4,
    },
    UseCase.GAMERS: {
        Feature.GAMING_PERFORMANCE: 1.0,
        Feature.HIGH_REFRESH_DISPLAY: 0.8,
        Feature.LONG_BATTERY: 0.6,
        Feature.FAST_CHARGING: 0.5,
    },
    UseCase.TRAVEL_BUSINESS: {
        Feature.DUAL_SIM: 1.0,
        Feature.LONG_BATTERY: 0.8,
        Feature.FAST_CHARGING: 0.5,
    },
}

# Tags that make price matter more than usual.
PRICE_SENSITIVE_USE_CASES = {UseCase.KIDS, UseCase.SENIORS}

FEATURE_PHRASE: dict[Feature, str] = {
    Feature.RUGGED: "a drop-tested, rugged build",
    Feature.WATER_RESISTANT: "water resistance",
    Feature.PARENTAL_CONTROLS: "built-in parental controls",
    Feature.LONG_BATTERY: "all-day-plus battery life",
    Feature.FAST_CHARGING: "fast charging",
    Feature.WIRELESS_CHARGING: "wireless charging",
    Feature.PRO_CAMERA: "a pro-grade main camera",
    Feature.ZOOM_CAMERA: "optical zoom",
    Feature.LOW_LIGHT_CAMERA: "strong low-light photos",
    Feature.LARGE_DISPLAY: "a large display",
    Feature.COMPACT: "a compact, one-hand size",
    Feature.HIGH_REFRESH_DISPLAY: "a smooth high-refresh display",
    Feature.GAMING_PERFORMANCE: "top gaming performance",
    Feature.STYLUS: "a built-in stylus",
    Feature.EXPANDABLE_STORAGE: "expandable storage",
    Feature.HEADPHONE_JACK: "a headphone jack",
    Feature.ACCESSIBILITY: "strong accessibility features",
    Feature.DUAL_SIM: "dual SIM and eSIM",
}

# A feature counts as "has it" at or above this strength.
HAS_FEATURE = 0.5
