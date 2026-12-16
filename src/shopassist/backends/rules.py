"""Rules backend: deterministic, offline, no API key.

Three jobs:
  1. a test double, so CI runs the whole pipeline with no network;
  2. the fallback when the model is unavailable (Understand degrades, it doesn't fail);
  3. a baseline the model must beat on the eval set.

It is a lexicon plus a few regexes. It is not meant to be clever.
"""

from __future__ import annotations

import re

from shopassist.catalog import Catalog
from shopassist.guardrails import model_names
from shopassist.models import (
    Candidate,
    Message,
    OpenQuestionInput,
    Pick,
    PickInput,
    Preferences,
    SummarizeInput,
    Understanding,
    UnderstandInput,
)
from shopassist.picking import template_picks
from shopassist.taxonomy import (
    FEATURE_PHRASE,
    OS,
    AccessoryCategory,
    DataNeed,
    Feature,
    Intent,
    PlanPerk,
    ProductType,
    Tier,
    UseCase,
)

FEATURE_LEX: dict[Feature, list[str]] = {
    Feature.RUGGED: ["durable", "rugged", "tough", "drop proof", "survive drops", "survives drops", "sturdy",
                     "shockproof", "won't break", "wont break", "clumsy", "drops it", "drop it", "indestructible",
                     "construction site", "job site"],
    Feature.WATER_RESISTANT: ["waterproof", "water resistant", "water-resistant", "water resistance", "swimming",
                              "pool", "rain", "beach", "splash"],
    Feature.PARENTAL_CONTROLS: ["parental control", "parental controls", "content restriction", "content restrictions",
                                "screen time", "content filter", "content filters", "restrict apps", "family controls",
                                "monitor their", "limit apps", "safe browsing"],
    Feature.LONG_BATTERY: ["long battery", "battery life", "battery that lasts", "lasts all day", "all-day battery",
                           "all day battery", "big battery", "good battery", "great battery", "long lasting battery",
                           "long-lasting battery", "battery"],
    Feature.FAST_CHARGING: ["fast charging", "fast charge", "quick charge", "quick charging", "charges fast",
                            "charges quickly", "charge quickly"],
    Feature.WIRELESS_CHARGING: ["wireless charging", "wireless charge", "charge wirelessly"],
    Feature.PRO_CAMERA: ["great camera", "good camera", "best camera", "camera", "photos", "photo quality",
                         "pictures", "photography"],
    Feature.ZOOM_CAMERA: ["zoom", "telephoto"],
    Feature.LOW_LIGHT_CAMERA: ["low light", "low-light", "night photos", "night mode", "night photography",
                               "photos at night", "concerts"],
    Feature.LARGE_DISPLAY: ["big screen", "large screen", "large display", "bigger screen", "big display",
                            "huge screen", "large phone", "big phone"],
    Feature.COMPACT: ["compact", "small phone", "smaller phone", "one hand", "one-hand", "one-handed",
                      "fits in my pocket", "pocket", "small"],
    Feature.HIGH_REFRESH_DISPLAY: ["120hz", "144hz", "high refresh", "smooth display", "smooth screen",
                                   "refresh rate", "smooth scrolling"],
    Feature.GAMING_PERFORMANCE: ["gaming performance", "fast processor", "powerful", "performance", "no lag",
                                 "doesn't lag", "fast phone"],
    Feature.STYLUS: ["stylus", "pen", "take notes by hand", "handwriting"],
    Feature.EXPANDABLE_STORAGE: ["microsd", "micro sd", "sd card", "expandable storage", "expandable",
                                 "memory card", "more storage", "lots of storage"],
    Feature.HEADPHONE_JACK: ["headphone jack", "3.5mm", "wired headphones", "aux port", "audio jack"],
    Feature.ACCESSIBILITY: ["accessibility", "hearing aid", "hard of hearing", "low vision", "large text",
                            "bigger text", "easy to use", "simple to use", "easy to read", "simple phone", "something simple",
                            "can't see small text", "cant see small text", "trouble seeing", "poor eyesight"],
    Feature.DUAL_SIM: ["dual sim", "dual-sim", "esim", "e-sim", "two numbers", "two sims", "second number",
                       "local sim", "sim flexibility"],
}

USE_CASE_LEX: dict[UseCase, list[str]] = {
    UseCase.KIDS: ["kid", "kids", "child", "children", "son", "daughter", "teen", "teenager", "tween",
                   "grandson", "granddaughter", "grandkid", "first phone", "for school", "middle school",
                   "elementary"],
    UseCase.SENIORS: ["senior", "seniors", "elderly", "grandma", "grandpa", "grandmother", "grandfather",
                      "grandparent", "grandparents", "my mom", "my dad", "my mother", "my father",
                      "my parents", "older adult", "retired", "retiree", "aging parent"],
    UseCase.CREATORS: ["content creator", "creator", "vlog", "vlogging", "vlogger", "youtube", "youtuber",
                       "tiktok", "influencer", "photographer", "videographer", "filmmaker", "instagram",
                       "shoot video", "shoot videos", "record video", "4k video", "content creation"],
    UseCase.GAMERS: ["gamer", "gaming", "games", "mobile games", "esports", "play games"],
    UseCase.TRAVEL_BUSINESS: ["travel", "traveler", "traveller", "traveling", "travelling", "business trip",
                              "business travel", "work phone", "for work", "abroad", "overseas",
                              "road warrior", "frequent flyer", "professional"],
}

TIER_LEX: dict[Tier, list[str]] = {
    Tier.FLAGSHIP: ["flagship", "top of the line", "top-of-the-line", "best phone", "the best phone",
                    "latest and greatest", "money is no object", "most advanced", "high end", "high-end"],
    Tier.PREMIUM: ["premium"],
    Tier.MIDRANGE: ["mid range", "midrange", "mid-range", "mid tier", "mid-tier"],
    Tier.BUDGET: ["cheap", "budget", "affordable", "inexpensive", "low cost", "low-cost", "entry level",
                  "entry-level", "basic phone", "not expensive", "on a budget", "value"],
}

CATEGORY_LEX: dict[AccessoryCategory, list[str]] = {
    AccessoryCategory.POWER_BANK: ["power bank", "portable charger", "battery pack", "powerbank"],
    AccessoryCategory.SCREEN_PROTECTOR: ["screen protector", "screen guard", "tempered glass", "glass protector",
                                         "privacy protector", "screen protection"],
    AccessoryCategory.CASE: ["case", "cover", "bumper", "phone case", "cases"],
    AccessoryCategory.CHARGER: ["charger", "charging brick", "charging pad", "wall adapter", "power adapter",
                                "chargers"],
    AccessoryCategory.EARBUDS: ["earbuds", "headphones", "earphones", "buds", "wireless earbuds", "headset"],
}

PERK_LEX: dict[PlanPerk, list[str]] = {
    PlanPerk.HOTSPOT: ["hotspot", "hot spot", "tether", "tethering"],
    PlanPerk.INTERNATIONAL: ["international", "roaming", "calls abroad", "use abroad", "use my phone abroad"],
    PlanPerk.STREAMING: ["streaming perk", "streaming perks", "streaming service", "streaming subscription"],
}

DATA_LEX: dict[DataNeed, list[str]] = {
    DataNeed.UNLIMITED: ["unlimited", "lots of data", "a lot of data", "heavy data", "stream a lot",
                         "streams a lot", "never run out"],
    DataNeed.MODERATE: ["moderate data", "some data", "medium data", "a fair amount of data", "10gb", "20gb", "25gb"],
    DataNeed.LIGHT: ["light data", "a little data", "barely use data", "hardly use data", "just texting",
                     "basic data", "minimal data", "5gb", "light user"],
}

OUT_OF_SCOPE = ["trade in", "trade-in", "tradein", "trading in", "upgrade eligib", "eligible for an upgrade",
                "eligible to upgrade", "can i upgrade", "when can i upgrade", "my bill", "billing", "pay my",
                "payment", "order status", "my order", "where is my order", "cancel my", "cancel service",
                "my account", "password", "unlock my", "home internet", "fiber", "broadband", "internet service",
                "tv service", "cable tv", "wifi router", "tablet", "smartwatch", "smart watch", "laptop",
                "bring my own", "byod", "port my number", "transfer my number", "refund", "return my",
                "store hours", "promo code", "promotion", "coupon", "weather", "recipe", "write a poem",
                "tell me a joke", "stock price", "crypto", "bitcoin", "homework", "election", "insurance claim",
                "repair my", "cracked screen repair", "warranty claim"]

COMPARE_WORDS = [" vs ", " vs. ", " versus ", "compare", "comparison", "difference between", "which is better",
                 "better:", "or the", "differ"]
REFERENCE_COMPARE = ["compare them", "compare these", "compare those", "compare the two", "difference between them",
                     "how do they compare", "which one is better", "which is better"]
MORE_WORDS = ["something else", "other options", "show me others", "show others", "different ones",
              "show me more", "more options", "anything else", "not those", "none of these", "none of those",
              "don't like", "dont like", "other phones", "another option", "different phone", "what else",
              "something different", "other choices", "more choices", "different options", "others?"]
REFINE_STARTS = ["only", "just ", "what about", "how about", "make it", "prefer", "cheaper", "less expensive",
                 "lower price", "more affordable", "bigger", "smaller", "but ", "actually", "and ", "with ",
                 "without", "no ", "not ", "same but", "one with", "ones with", "any with", "i'd rather",
                 "id rather", "rather", "instead", "also ", "under ", "below ", "less than"]
CHEAPER = ["cheaper", "less expensive", "lower price", "more affordable", "too expensive", "costs less",
           "lower cost"]
PRICIER = ["more expensive", "higher end", "budget doesn't matter", "spend more", "nicer one"]
ADVICE = ["what should i look for", "what to look for", "how do i choose", "how to choose", "tips for",
          "worth it", "how do", "how does", "explain", "what is", "what's the difference between a"]
RECOMMEND_QUESTION = re.compile(
    r"\b(?:what|which)(?:'s| is| are)? (?:a |an |the )?(?:good|best|right|cheapest|top)\b"
    r"|\b(?:what|which) (?:phone|phones|plan|plans|case|charger|earbuds)\b"
    r"|\bshould i (?:get|buy)\b|\bdo you recommend\b|\bwhat would you recommend\b")
QUESTION_STARTS = ["what is", "what's", "what are", "whats", "how do", "how does", "how much data", "how to",
                   "should i", "is it worth", "explain", "what does", "why ", "is there a difference",
                   "do i need", "how many", "when should", "tips", "what should i look for", "what to look for",
                   "help me understand", "what makes"]
RECOMMEND_WORDS = ["need", "want", "looking for", "recommend", "suggest", "best", "which phone", "what phone",
                   "find me", "show me", "help me find", "help me pick", "help me choose", "shopping for",
                   "buy", "get a", "options for", "good phone", "phone for", "phone with", "phone that",
                   "which", "what's a good", "whats a good", "searching for", "in the market", "pick",
                   "for my", "i'd like", "id like", "would like", "interested in", "any good"]
REFERENCE = {"the first one": 0, "first one": 0, "the first": 0, "option 1": 0, "number 1": 0, "#1": 0,
             "the second one": 1, "second one": 1, "the second": 1, "option 2": 1, "number 2": 1, "#2": 1}
PRONOUN_REF = [" it ", " it?", " this one", " that one", " that phone", " this phone", " it.", " for it"]
SOFT_WORDS = ["prefer", "ideally", "nice to have", "bonus", "would be nice", "if possible", "maybe",
              "like to have", "not required", "optional", "would be great"]
CLEAR = {"brands_include": ["any brand", "brand doesn't matter", "brand does not matter", "don't care about brand",
                            "dont care about brand", "open to other brands", "other brands"],
         "os": ["any os", "either android or ios", "android or ios is fine", "os doesn't matter", "doesn't matter which os"],
         "budget_max": ["no budget", "budget doesn't matter", "price doesn't matter", "money is no object"],
         "tiers": ["any price range", "any tier"]}

NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
             "a couple": 2, "couple": 2}


def _pad(text: str) -> str:
    t = text.lower().replace("\u2019", "'")
    t = re.sub(r"[^a-z0-9$#.,'?:/ -]+", " ", t)
    collapsed = re.sub(r"\s+", " ", t).strip()
    return f" {collapsed} "


class _Spans:
    """Longest-match-first phrase finder that never reuses characters."""

    def __init__(self, text: str) -> None:
        self.t = text
        self.used: list[tuple[int, int]] = []

    def find(self, phrase: str) -> int:
        p = phrase.lower()
        start = 0
        while True:
            i = self.t.find(p, start)
            if i < 0:
                return -1
            before = self.t[i - 1] if i > 0 else " "
            after = self.t[i + len(p)] if i + len(p) < len(self.t) else " "
            boundary = not before.isalnum() and not after.isalnum()
            if boundary and not any(a < i + len(p) and i < b for a, b in self.used):
                self.used.append((i, i + len(p)))
                return i
            start = i + 1


def _match(spans: _Spans, lex: dict, extra: list[tuple[str, object]] | None = None) -> list[tuple[int, object]]:
    pairs = [(ph, key) for key, phrases in lex.items() for ph in phrases] + (extra or [])
    pairs.sort(key=lambda x: -len(x[0]))
    hits: list[tuple[int, object]] = []
    for ph, key in pairs:
        pos = spans.find(ph)
        if pos >= 0:
            hits.append((pos, key))
    return sorted(hits, key=lambda x: x[0])


def _money(text: str) -> float | None:
    t = text.replace(",", "")
    pats = [
        r"(?:under|below|less than|max|maximum|up to|within|no more than|budget of|budget is|around|about|"
        r"at most|cap of|spend|spending|than)\s*\$?\s*(\d{2,5}(?:\.\d+)?)\s*(k)?",
        r"\$\s*(\d{2,5}(?:\.\d+)?)\s*(k)?",
        r"(\d{2,5})\s*(?:dollars|bucks|usd)",
        r"(\d{2,5})\s*(k)?\s*budget",
    ]
    for pat in pats:
        m = re.search(pat, t)
        if m:
            val = float(m.group(1))
            if m.lastindex and m.lastindex >= 2 and m.group(2):
                val *= 1000
            return val
    return None


def _lines(text: str) -> int | None:
    m = re.search(r"\b(\d{1,2}|one|two|three|four|five|six|seven|eight|a couple)\s+(?:lines?|people|phones? on|members)", text)
    if m:
        v = m.group(1)
        return int(v) if v.isdigit() else NUM_WORDS[v]
    m = re.search(r"family of (\d|two|three|four|five|six)", text)
    if m:
        v = m.group(1)
        return int(v) if v.isdigit() else NUM_WORDS[v]
    if re.search(r"\b(me and my (wife|husband|partner|spouse))\b", text):
        return 2
    if re.search(r"\b(just me|single line|one line|for myself)\b", text):
        return 1
    return None


def _age_use_case(text: str) -> UseCase | None:
    m = re.search(r"\b(\d{1,2})[ -]?(?:year|yr)s?[ -]?old\b", text)
    if not m:
        return None
    age = int(m.group(1))
    if age < 18:
        return UseCase.KIDS
    if age >= 60:
        return UseCase.SENIORS
    return None


class RulesUnderstander:
    name = "rules"

    def __init__(self, catalog: Catalog) -> None:
        self.catalog = catalog
        self.brand_lex = {b.lower(): b for b in catalog.brands}
        self.phone_ids = {p.id for p in catalog.phones}

    def understand(self, inp: UnderstandInput) -> Understanding:
        raw = inp.message
        t = _pad(raw)
        has_prior = bool(inp.last_recommended_names)
        prior_ids = [x.split(":")[0] for x in inp.last_recommended_names]
        has_context = has_prior or inp.preferences.has_signal()

        # ---- named products and references -------------------------------
        named = [i for i in self.catalog.match_names(raw) if not i.startswith("plan-")]
        ref_named: list[str] = []
        for phrase, idx in REFERENCE.items():
            if f" {phrase}" in t and idx < len(prior_ids):
                ref_named.append(prior_ids[idx])
        if not named and not ref_named and has_prior and any(p in t for p in PRONOUN_REF):
            ref_named.append(prior_ids[0])
        if any(w in t for w in [" both ", " these two", " those two", " the two", " them "]) and len(prior_ids) >= 2:
            ref_named.extend(prior_ids[:2])
        all_named = list(dict.fromkeys([*named, *ref_named]))

        spans = _Spans(t)
        # mark product names as used so "Halo 16 Pro" doesn't trigger features
        for i in named:
            spans.find(self.catalog._norm(self.catalog.name_of(i)))

        # ---- out of scope first ------------------------------------------
        oos = any(k in t for k in OUT_OF_SCOPE)

        # ---- lexicons -----------------------------------------------------
        clear = [name for name, phrases in CLEAR.items() if any(p in t for p in phrases)]
        for name in clear:
            for p in CLEAR[name]:
                spans.find(p)
        cats = [k for _, k in _match(spans, CATEGORY_LEX)]
        perks = [k for _, k in _match(spans, PERK_LEX)]
        data = [k for _, k in _match(spans, DATA_LEX)]
        use_cases = [k for _, k in _match(spans, USE_CASE_LEX)]
        age_uc = _age_use_case(t)
        if age_uc and age_uc not in use_cases:
            use_cases.append(age_uc)
        tiers = [k for _, k in _match(spans, TIER_LEX)]
        feat_hits = _match(spans, FEATURE_LEX)

        must: list[Feature] = []
        nice: list[Feature] = []
        for pos, f in feat_hits:
            window = t[max(0, pos - 40): pos]
            (nice if any(w in window for w in SOFT_WORDS) else must).append(f)  # type: ignore[arg-type]
        # "camera" with a creator use case is implied, not an extra must
        must = list(dict.fromkeys(must))
        nice = [f for f in dict.fromkeys(nice) if f not in must]

        # ---- OS and brands ------------------------------------------------
        os_: OS | None = None
        neg = r"(?:no|not|anything but|except|without|other than|don't want|dont want|not an?)"
        if re.search(rf"{neg}\s+(?:an?\s+)?android", t):
            os_ = OS.IOS
        elif re.search(rf"{neg}\s+(?:an?\s+)?ios", t) or " android" in t:
            os_ = OS.ANDROID
        elif " ios" in t:
            os_ = OS.IOS
        b_inc: list[str] = []
        b_exc: list[str] = []
        named_brands = {self.catalog.get(i).brand for i in named if self.catalog.get(i)}  # type: ignore[union-attr]
        for low, brand in self.brand_lex.items():
            if re.search(rf"{neg}\s+(?:an?\s+)?{low}\b", t) or re.search(rf"\b{low}\b\s+(?:is|are)?\s*(?:out|no)\b", t):
                b_exc.append(brand)
            elif re.search(rf"\b{low}\b", t) and brand not in named_brands:
                b_inc.append(brand)

        budget = _money(t)
        # "budget $500" / "my budget is 400" is an amount, not the budget tier
        if budget and Tier.BUDGET in tiers and re.search(r"\bbudget\b\s*(?:of|is|:)?\s*\$?\s*\d|\d\s*(?:k)?\s*budget\b", t):
            tiers = [x for x in tiers if x != Tier.BUDGET]
        lines = _lines(t)
        data_need = data[0] if data else None
        if data_need is None and re.search(r"\b(stream|streaming|netflix|videos? all day)\b", t) and (lines or " plan" in t):
            data_need = DataNeed.UNLIMITED

        # ---- product type --------------------------------------------------
        plan_word = bool(re.search(r"\b(plan|plans|data plan|monthly|per month|a month|/mo|lines?)\b", t))
        phone_word = bool(re.search(r"\b(phone|phones|smartphone|device|handset|cell)\b", t))
        ptype: ProductType | None = None
        if cats or "accessor" in t:
            ptype = ProductType.ACCESSORY
        elif plan_word and (lines or data_need or perks or " plan" in t) and not (phone_word and " plan" not in t):
            ptype = ProductType.PLAN
        elif phone_word or must or nice or use_cases or tiers or os_ or (b_inc and not cats):
            ptype = ProductType.PHONE
        if ptype is None and (perks or data_need or lines) and (plan_word or inp.preferences.product_type == ProductType.PLAN):
            ptype = ProductType.PLAN
        if ptype is None and perks and not cats:
            ptype = ProductType.PLAN
        # "wireless charger" / "fast charger": the category and the trait
        if ptype == ProductType.ACCESSORY:
            if re.search(r"\bwireless (?:charger|charging pad)\b", t) and Feature.WIRELESS_CHARGING not in must:
                must.append(Feature.WIRELESS_CHARGING)
            if re.search(r"\b(?:fast|quick) (?:charger|charging brick)\b|charges fast|charges quickly", t) and Feature.FAST_CHARGING not in must:
                must.append(Feature.FAST_CHARGING)
        # a model-looking name that the catalog doesn't carry
        unknown = None
        for m in model_names(raw):
            if m.split()[0].lower() in ("android", "ios", "ip", "usb", "my", "i", "a"):
                continue
            if not self.catalog.match_names(m):
                unknown = m
                break

        # asked feature for product questions
        asked = must[0] if must else nice[0] if nice else None

        # ---- intent -------------------------------------------------------
        stripped = t.strip(" .!?")
        price_dir = "lower" if any(w in t for w in CHEAPER) else "higher" if any(w in t for w in PRICIER) else None
        is_question = "?" in raw or any(t.lstrip().startswith(q) for q in ["does", "is ", "can ", "how", "what", "will", "do "])
        recommend_verb = any(w in t for w in RECOMMEND_WORDS)
        if ptype is None and (perks or data_need or lines) and inp.preferences.product_type == ProductType.PLAN:
            ptype = ProductType.PLAN
        constraints = bool(must or nice or use_cases or tiers or budget or os_ or b_inc or b_exc or cats or lines
                           or data_need or perks or price_dir or clear)

        if re.fullmatch(r"(hi|hello|hey|hiya|good (morning|afternoon|evening)|thanks|thank you|thx|ok thanks)( there)?( claude)?",
                        stripped):
            intent = Intent.GREETING
        elif oos and not (recommend_verb and (must or use_cases) and "trade" not in t and "upgrade" not in t):
            intent = Intent.OUT_OF_SCOPE
        elif any(w in t for w in COMPARE_WORDS) and (len(all_named) >= 2 or (all_named and unknown)):
            intent = Intent.COMPARE  # two products, or one we carry and one we don't
        elif has_prior and any(w in t for w in REFERENCE_COMPARE):
            intent = Intent.COMPARE
        elif has_prior and any(w in t for w in MORE_WORDS):
            intent = Intent.MORE_OPTIONS
        elif any(a in t for a in ["what should i look for", "what to look for", "how do i choose", "how to choose",
                                   "tips for", "worth it"]) and not all_named:
            intent = Intent.GENERAL_QUESTION
        elif RECOMMEND_QUESTION.search(t) and not all_named and (constraints or ptype):
            intent = Intent.RECOMMEND
        elif all_named and ptype != ProductType.ACCESSORY and (is_question or "tell me about" in t or "specs" in t) \
                and not any(w in t for w in ["recommend", "suggest", "similar", "like the", "alternative"]):
            intent = Intent.PRODUCT_QUESTION
        elif any(t.lstrip().startswith(q) or f" {q}" in t[:30] for q in QUESTION_STARTS) and not all_named \
                and not (recommend_verb and constraints and not t.lstrip().startswith(("what is", "what's", "what does", "how do", "how does", "explain"))):
            intent = Intent.GENERAL_QUESTION
        elif has_context and constraints and not (cats or plan_word or phone_word or use_cases):
            intent = Intent.REFINE  # adds a constraint, names no new product: narrows the current need
        elif has_context and constraints and (any(t.lstrip().startswith(w) for w in REFINE_STARTS) or not recommend_verb
                                            or any(w in t for w in [" one with", " ones with", " instead"])):
            intent = Intent.REFINE
        elif recommend_verb or constraints or ptype:
            intent = Intent.RECOMMEND
        else:
            intent = Intent.OTHER

        prev_type = inp.preferences.product_type
        if intent in (Intent.REFINE, Intent.MORE_OPTIONS) and ptype and prev_type and ptype != prev_type:
            intent = Intent.RECOMMEND  # switching category is a new need
        if intent == Intent.PRODUCT_QUESTION and not named and ref_named:
            all_named = ref_named
        return Understanding(
            intent=intent, product_type=ptype, named_product_ids=all_named,
            must_have=must if intent != Intent.PRODUCT_QUESTION else [],
            nice_to_have=nice if intent != Intent.PRODUCT_QUESTION else [],
            use_cases=list(dict.fromkeys(use_cases)), tiers=list(dict.fromkeys(tiers)), budget_max=budget, os=os_,
            brands_include=b_inc, brands_exclude=b_exc, accessory_categories=list(dict.fromkeys(cats)),
            lines=lines if ptype == ProductType.PLAN else None,
            data_need=data_need if ptype == ProductType.PLAN else None,
            plan_perks=perks if ptype == ProductType.PLAN else [],
            asked_feature=asked if intent == Intent.PRODUCT_QUESTION else None,
            price_direction=price_dir, clear_fields=clear, unknown_product=unknown,
        )


class RulesPicker:
    name = "rules"

    def pick(self, inp: PickInput) -> list[Pick]:
        return template_picks(inp.candidates, inp.preferences, inp.n)


class RulesOpenQuestion:
    name = "rules"

    def __init__(self, catalog: Catalog) -> None:
        self.catalog = catalog

    def answer(self, inp: OpenQuestionInput) -> tuple[str, list[str]]:
        t = _pad(inp.message)
        if inp.product_ids:
            c = self.catalog.to_candidate(inp.product_ids[0])
            feats = ", ".join(FEATURE_PHRASE[f] for f in c.features[:4]) or "a solid all-round spec"
            facts = "; ".join(f"{k.replace('_', ' ')}: {v}" for k, v in list(c.facts.items())[:4])
            return f"The {c.name} stands out for {feats}. {facts}.", [c.id]
        scored = []
        for g in self.catalog.guides:
            score = sum(1 for k in g.keywords if f" {k}" in t or k in t)
            if score:
                scored.append((score, g))
        if not scored:
            return ("I don't have a guide on that. I can help you choose a phone, an accessory or a plan, "
                    "or answer a question about a specific product."), []
        scored.sort(key=lambda x: (-x[0], x[1].id))
        g = scored[0][1]
        return f"{g.body} Want me to suggest some options based on that?", [g.id]


class RulesSummarizer:
    name = "rules"

    def summarize(self, inp: SummarizeInput) -> str:
        p: Preferences = inp.preferences
        bits = []
        if p.product_type:
            bits.append(f"Shopping for a {p.product_type.value}")
        if p.use_cases:
            bits.append("use: " + ", ".join(u.value for u in p.use_cases))
        if p.must_have:
            bits.append("must have: " + ", ".join(f.value for f in p.must_have))
        if p.nice_to_have:
            bits.append("nice to have: " + ", ".join(f.value for f in p.nice_to_have))
        if p.budget_max:
            bits.append(f"budget up to {p.budget_max:.0f}")
        if p.os:
            bits.append(f"OS: {p.os.value}")
        if p.brands_exclude:
            bits.append("avoid: " + ", ".join(p.brands_exclude))
        if inp.shown_names:
            bits.append("last shown: " + ", ".join(inp.shown_names))
        return ("; ".join(bits) + ".") if bits else ""


def last_shopper_text(messages: list[Message]) -> str:
    return next((m.text for m in reversed(messages) if m.role == "shopper"), "")


__all__ = ["RulesUnderstander", "RulesPicker", "RulesOpenQuestion", "RulesSummarizer", "Candidate"]
