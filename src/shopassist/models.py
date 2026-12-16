"""Typed data for the catalog, the session and each turn.

These models cross three boundaries: model output (validated on arrival),
Temporal payloads (serialized by the pydantic data converter) and the eval
harness. One definition serves all three.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from shopassist.taxonomy import (
    OS,
    AccessoryCategory,
    DataNeed,
    Feature,
    Intent,
    Path,
    PlanPerk,
    ProductType,
    Tier,
    UseCase,
)

# --------------------------------------------------------------------------
# Catalog
# --------------------------------------------------------------------------


class PhoneSpecs(BaseModel):
    """Raw specs. Feature strengths are derived from these offline."""

    screen_in: float
    refresh_hz: int
    battery_mah: int
    charge_w: int
    wireless_charging: bool
    ip_rating: int  # second digit of IPxx: 0 to 8
    drop_rated_m: float  # 0 when not drop tested
    main_camera_mp: int
    camera_sensor_class: int  # 1 small to 5 one-inch class
    optical_zoom_x: float
    chip_score: int  # synthetic benchmark, 0 to 100
    stylus: bool
    microsd: bool
    headphone_jack: bool
    dual_sim: bool
    parental_suite: int  # 0 none, 1 basic OS, 2 full family suite
    accessibility_suite: int  # 0 basic, 1 good, 2 extensive
    update_years: int


class Phone(BaseModel):
    id: str
    name: str
    brand: str
    os: OS
    tier: Tier
    list_price: float
    release_year: int
    rating: float  # 1 to 5, synthetic
    specs: PhoneSpecs
    features: dict[Feature, float] = Field(default_factory=dict)  # 0..1, enriched


class Accessory(BaseModel):
    id: str
    name: str
    brand: str
    category: AccessoryCategory
    list_price: float
    rating: float
    compatible_with: list[str]  # phone ids, or ["*"] for universal
    traits: list[Feature] = Field(default_factory=list)


class Plan(BaseModel):
    id: str
    name: str
    data: DataNeed
    price_first_line: float
    price_additional_line: float
    max_lines: int
    perks: list[PlanPerk] = Field(default_factory=list)
    hotspot_gb: int = 0


class Guide(BaseModel):
    id: str
    title: str
    keywords: list[str]
    body: str


class Candidate(BaseModel):
    """One row the picker sees. Same shape for phones, accessories and plans."""

    id: str
    product_type: ProductType
    name: str
    brand: str
    tier: Tier | None = None
    list_price: float
    features: list[Feature] = Field(default_factory=list)  # strength >= threshold
    facts: dict[str, str] = Field(default_factory=dict)
    score: float = 0.0


# --------------------------------------------------------------------------
# Understanding and preferences
# --------------------------------------------------------------------------


class Preferences(BaseModel):
    """What the shopper wants, accumulated across turns. Durable session state."""

    product_type: ProductType | None = None
    must_have: list[Feature] = Field(default_factory=list)
    nice_to_have: list[Feature] = Field(default_factory=list)
    use_cases: list[UseCase] = Field(default_factory=list)
    tiers: list[Tier] = Field(default_factory=list)
    budget_max: float | None = None
    os: OS | None = None
    brands_include: list[str] = Field(default_factory=list)
    brands_exclude: list[str] = Field(default_factory=list)
    accessory_categories: list[AccessoryCategory] = Field(default_factory=list)
    for_phone_id: str | None = None
    lines: int | None = None
    data_need: DataNeed | None = None
    plan_perks: list[PlanPerk] = Field(default_factory=list)

    def has_signal(self) -> bool:
        return bool(
            self.must_have
            or self.nice_to_have
            or self.use_cases
            or self.tiers
            or self.budget_max
            or self.os
            or self.brands_include
            or self.brands_exclude
            or self.accessory_categories
            or self.for_phone_id
            or self.lines
            or self.data_need
            or self.plan_perks
        )


ClearableField = str  # one of CLEARABLE_FIELDS
CLEARABLE_FIELDS = ("os", "budget_max", "brands_include", "brands_exclude", "tiers")


class Understanding(BaseModel):
    """Output of model call 1. Everything is a closed list or a number."""

    intent: Intent
    product_type: ProductType | None = None
    named_product_ids: list[str] = Field(default_factory=list)
    must_have: list[Feature] = Field(default_factory=list)
    nice_to_have: list[Feature] = Field(default_factory=list)
    use_cases: list[UseCase] = Field(default_factory=list)
    tiers: list[Tier] = Field(default_factory=list)
    budget_max: float | None = None
    os: OS | None = None
    brands_include: list[str] = Field(default_factory=list)
    brands_exclude: list[str] = Field(default_factory=list)
    accessory_categories: list[AccessoryCategory] = Field(default_factory=list)
    lines: int | None = None
    data_need: DataNeed | None = None
    plan_perks: list[PlanPerk] = Field(default_factory=list)
    asked_feature: Feature | None = None  # for product questions: "does it have X?"
    price_direction: str | None = None  # "lower" or "higher": code turns this into a budget
    clear_fields: list[str] = Field(default_factory=list)  # "any brand is fine"
    unknown_product: str | None = None  # a model name the shopper used that is not in the catalog


# --------------------------------------------------------------------------
# Session state (lives in the Temporal workflow, so a restart loses nothing)
# --------------------------------------------------------------------------


class Message(BaseModel):
    role: str  # "shopper" or "assistant"
    text: str


class SessionState(BaseModel):
    session_id: str
    turn_count: int = 0
    preferences: Preferences = Field(default_factory=Preferences)
    shown_ids: list[str] = Field(default_factory=list)
    last_recommended_ids: list[str] = Field(default_factory=list)
    last_recommended_names: list[str] = Field(default_factory=list)
    last_prices: dict[str, float] = Field(default_factory=dict)
    last_candidate_ids: list[str] = Field(default_factory=list)
    clarified: list[str] = Field(default_factory=list)  # clarifying questions already asked
    recent_messages: list[Message] = Field(default_factory=list)  # last few, redacted
    summary: str = ""
    summary_turn: int = 0


# --------------------------------------------------------------------------
# Activity inputs and outputs
# --------------------------------------------------------------------------


class CallStats(BaseModel):
    """One model-slot or code call, recorded for every turn."""

    name: str
    backend: str  # "claude", "rules", "code"
    model: str = ""
    ms: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    model_slot: bool = False  # True for calls that a model makes in production


class UnderstandInput(BaseModel):
    message: str
    summary: str = ""
    preferences: Preferences = Field(default_factory=Preferences)
    last_recommended_names: list[str] = Field(default_factory=list)
    recent_messages: list[Message] = Field(default_factory=list)


class UnderstandOutput(BaseModel):
    understanding: Understanding
    named_phone_ids: list[str] = Field(default_factory=list)  # which named IDs are phones (catalog lookup)
    stats: CallStats


class RetrieveInput(BaseModel):
    preferences: Preferences
    exclude_ids: list[str] = Field(default_factory=list)
    k: int = 8


class Blocker(BaseModel):
    constraint: str  # e.g. "os:ios", "must_have:stylus", "budget"
    matches_without: int


class RetrieveOutput(BaseModel):
    candidates: list[Candidate]
    relaxed: list[str] = Field(default_factory=list)
    pool_size: int = 0
    blockers: list[Blocker] = Field(default_factory=list)  # filled only when empty
    stats: CallStats


class LookupInput(BaseModel):
    ids: list[str]


class LookupOutput(BaseModel):
    candidates: list[Candidate]
    stats: CallStats


class Pick(BaseModel):
    product_id: str
    reason: str
    cited_features: list[Feature] = Field(default_factory=list)


class PickInput(BaseModel):
    preferences: Preferences
    candidates: list[Candidate]
    summary: str = ""
    message: str = ""
    n: int = 2
    repair_feedback: str = ""


class PickOutput(BaseModel):
    picks: list[Pick]
    stats: CallStats


class PriceInput(BaseModel):
    ids: list[str]
    lines: int = 1  # plans are priced per month for this many lines


class PriceOutput(BaseModel):
    prices: dict[str, float]
    stats: CallStats


class OpenQuestionInput(BaseModel):
    message: str
    preferences: Preferences = Field(default_factory=Preferences)
    product_ids: list[str] = Field(default_factory=list)
    max_steps: int = 3


class OpenQuestionOutput(BaseModel):
    answer: str
    cited_ids: list[str] = Field(default_factory=list)
    steps: int = 0
    stats: list[CallStats] = Field(default_factory=list)


class SummarizeInput(BaseModel):
    previous_summary: str
    preferences: Preferences
    shown_names: list[str]
    recent_messages: list[Message]


class SummarizeOutput(BaseModel):
    summary: str
    stats: CallStats


# --------------------------------------------------------------------------
# Turn API
# --------------------------------------------------------------------------


class TurnRequest(BaseModel):
    session_id: str
    turn_id: str  # idempotency key: Temporal update ID
    message: str


class ShownProduct(BaseModel):
    id: str
    name: str
    product_type: ProductType
    price: float | None = None  # live price, inserted by code
    price_label: str = ""
    reason: str = ""
    cited_features: list[Feature] = Field(default_factory=list)


class TurnResult(BaseModel):
    session_id: str
    turn_id: str
    turn_number: int
    path: Path
    intent: Intent
    reply: str
    products: list[ShownProduct] = Field(default_factory=list)
    relaxed: list[str] = Field(default_factory=list)
    fallbacks: list[str] = Field(default_factory=list)
    flags: list[str] = Field(default_factory=list)
    stats: list[CallStats] = Field(default_factory=list)
    understanding: Understanding | None = None
    candidate_ids: list[str] = Field(default_factory=list)
    raw_picks: list[Pick] = Field(default_factory=list)  # before validation, for evals

    @property
    def model_slot_calls(self) -> int:
        return sum(1 for s in self.stats if s.model_slot)


class SessionInput(BaseModel):
    session_id: str
    state: SessionState | None = None  # carried across continue-as-new
    recent_results: dict[str, TurnResult] = Field(default_factory=dict)  # turn ID -> result, carried too
    idle_timeout_s: int = 1800
    max_turns_per_run: int = 40


class SessionOutcome(BaseModel):
    session_id: str
    turns: int
    shown_ids: list[str]
    ended_by: str  # "idle", "shopper"
