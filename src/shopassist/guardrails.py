"""Input hygiene and output validators. Pure functions, safe to run in workflow code."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from shopassist.models import Candidate, Pick

MAX_MESSAGE_CHARS = 1000
MAX_REASON_WORDS = 45

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")
_PHONE = re.compile(r"(?<![\w$])\+?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}\b")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")

_INJECTION = re.compile(
    r"ignore (?:all |any |the )?(?:previous |prior |above |your )?(?:instructions|rules|prompt)"
    r"|system prompt|developer mode|jailbreak|you are now|pretend (?:you|to be)|act as (?:a|an|my)"
    r"|reveal (?:your|the) (?:prompt|instructions)|new instructions|disregard (?:the|your|all)",
    re.IGNORECASE,
)

_MONEY_WORDS = re.compile(
    r"[$\u20ac\u00a3\u00a5\u20b9]|\b(?:usd|eur|gbp|dollars?|bucks|euros?|pounds?|cents?|grand)\b"
    r"|\b(?:cost|costs|costing|price|prices|priced|pricing|pay|paying|fee|fees|discount|discounted|"
    r"on sale|sale price|deal|cheapest|bargain)\b|(?<![-\w])free\b",
    re.IGNORECASE,
)
_UNITS = {"mah", "hz", "mp", "gb", "tb", "w", "x", "in", "inch", "inches", "m", "meter", "meters", "year",
          "years", "yr", "yrs", "hour", "hours", "hr", "hrs", "day", "days", "fps", "nits", "mm", "g", "grams",
          "lines", "line", "gen", "nm", "core", "cores", "sim", "sims", "lens", "lenses", "camera", "cameras"}
_NUMBER = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)")


_PRICE_PHRASE = re.compile(r"\b(?:under|around|about|for|at|only|just|below|over)\s+(\d{2,5})\b", re.IGNORECASE)


def mentions_price(text: str, allowed_names: list[str] | tuple[str, ...] = (), bare_numbers: bool = True) -> bool:
    """True if text states or implies a price.

    Flags currency symbols, money words, "free", and any bare number that is
    not followed by a unit (so "6000 mAh" and "120Hz" pass, "under 500" fails).
    Product names are removed first, so "Halo 16" is not read as a number.
    """
    t = text
    for name in sorted(allowed_names, key=len, reverse=True):
        t = re.sub(re.escape(name), " ", t, flags=re.IGNORECASE)
    if _MONEY_WORDS.search(t):
        return True
    for m in _PRICE_PHRASE.finditer(t):
        unit = re.match(r"\s*-?\s*([A-Za-z]+|%)", t[m.end():])
        if not (unit and (unit.group(1).lower() in _UNITS or unit.group(1) == "%")):
            return True  # "about 500 today" is a price; "about 5000 mAh" is not
    if not bare_numbers:
        return False
    for m in _NUMBER.finditer(t):
        rest = t[m.end():]
        if rest[:1].isalpha() or rest[:1] == "%":
            continue  # 120Hz, 4K, 50MP, 5x
        nxt = re.match(r"\s*-?\s*([A-Za-z]+)", rest)
        if nxt and nxt.group(1).lower() in _UNITS:
            continue
        return True
    return False


PRICE_TEXT = _MONEY_WORDS  # kept for callers that only need the money-word check
_MODEL_NAME = re.compile(r"\b([A-Z][a-zA-Z]+(?: [A-Z][a-zA-Z]*){0,2} \d{1,3}[A-Za-z]{0,3}(?: (?:Pro|Max|Ultra|Plus|Mini|Lite|FE))*)\b")
_LEADING = re.compile(r"^(?:The|A|An|This|That|These|Those|Our|Your|Both|Only|Each|Its|It|And|But|Or)\s+")


def model_names(text: str) -> list[str]:
    """Model-like names in text ("Halo 16 Pro"), with leading sentence words removed."""
    out = []
    for m in _MODEL_NAME.findall(text):
        while _LEADING.match(m):
            m = _LEADING.sub("", m, count=1)
        if re.search(r"[A-Za-z]", m.split()[0]) and not m.split()[0].isdigit():
            out.append(m)
    return out


@dataclass
class Sanitized:
    text: str
    flags: list[str] = field(default_factory=list)


def sanitize(message: str) -> Sanitized:
    """Redact personal data before it reaches a model, a log or workflow history."""
    flags: list[str] = []
    text = _CONTROL.sub(" ", message)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > MAX_MESSAGE_CHARS:
        text = text[:MAX_MESSAGE_CHARS]
        flags.append("truncated")
    redacted = _EMAIL.sub("[email]", text)
    redacted = _SSN.sub("[id]", redacted)
    redacted = _CARD.sub("[number]", redacted)
    redacted = _PHONE.sub("[phone]", redacted)
    if redacted != text:
        flags.append("pii_redacted")
    if _INJECTION.search(redacted):
        flags.append("injection_suspected")
    return Sanitized(redacted, flags)


@dataclass
class PickCheck:
    valid: list[Pick]
    errors: list[str]

    @property
    def ok(self) -> bool:
        return not self.errors


def check_picks(picks: list[Pick], candidates: list[Candidate], n: int) -> PickCheck:
    """Validate model picks against the candidate rows it was given.

    The schema already restricts IDs to the candidate list during generation;
    these checks are the second, independent wall.
    """
    by_id = {c.id: c for c in candidates}
    allowed_names = [c.name for c in candidates]
    errors: list[str] = []
    valid: list[Pick] = []
    seen: set[str] = set()
    for p in picks:
        c = by_id.get(p.product_id)
        if c is None:
            errors.append(f"unknown_id:{p.product_id}")
            continue
        if p.product_id in seen:
            errors.append(f"duplicate:{p.product_id}")
            continue
        problems = []
        ungrounded = [f for f in p.cited_features if f not in c.features]
        if ungrounded:
            problems.append(f"ungrounded:{p.product_id}:{','.join(ungrounded)}")
        if mentions_price(p.reason, allowed_names):
            problems.append(f"price_in_reason:{p.product_id}")
        if len(p.reason.split()) > MAX_REASON_WORDS:
            problems.append(f"too_long:{p.product_id}")
        if not p.reason.strip():
            problems.append(f"empty_reason:{p.product_id}")
        for m in model_names(p.reason):
            if not any(m.lower() in n_.lower() for n_ in allowed_names):
                problems.append(f"unknown_product_named:{p.product_id}:{m}")
        if problems:
            errors.extend(problems)
            continue
        seen.add(p.product_id)
        valid.append(p)
    if len(picks) != n:
        errors.append(f"count:{len(picks)}!={n}")
    return PickCheck(valid=valid[:n], errors=errors)


def strip_unknown_models(text: str, allowed_names: list[str], echo: str = "") -> str:
    """Drop sentences that name a product model we don't carry (unless the shopper named it)."""
    parts = re.split(r"(?<=[.!?])\s+", text)
    low_allowed = [n.lower() for n in allowed_names]
    keep = []
    for p in parts:
        names = [m for m in model_names(p)
                 if not any(m.lower() in a for a in low_allowed) and m.lower() not in echo.lower()]
        if not names:
            keep.append(p)
    return " ".join(keep).strip()


def strip_price_text(text: str) -> str:
    """Remove sentences that state a price. Used on free-text answers."""
    parts = re.split(r"(?<=[.!?])\s+", text)
    return " ".join(p for p in parts if not mentions_price(p, bare_numbers=False)).strip()
