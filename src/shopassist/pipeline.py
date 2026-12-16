"""One shopper turn, end to end.

This orchestration is deterministic: no clocks, no randomness, no I/O. Every
side effect goes through the `TurnActivities` interface. That gives one code
path two runtimes:

  * inside the Temporal workflow, each call is a durable activity with its own
    timeout and retry policy;
  * in tests and evals, the same calls run in-process.

Critical path for a recommendation: Understand (model slot 1), retrieve
(code), pick and explain (model slot 2), validate (code), live price (code).
The summary runs after the reply.
"""

from __future__ import annotations

from typing import Protocol

from shopassist import guardrails, responses
from shopassist.models import (
    CallStats,
    Candidate,
    LookupInput,
    LookupOutput,
    Message,
    OpenQuestionInput,
    OpenQuestionOutput,
    Pick,
    PickInput,
    PickOutput,
    PriceInput,
    PriceOutput,
    RetrieveInput,
    RetrieveOutput,
    SessionState,
    ShownProduct,
    SummarizeInput,
    SummarizeOutput,
    TurnRequest,
    TurnResult,
    UnderstandInput,
    UnderstandOutput,
)
from shopassist.picking import template_picks
from shopassist.router import Route, decide
from shopassist.taxonomy import Intent, Path, ProductType

RECENT_MESSAGES = 6
CANDIDATES_K = 8


class ActivityFailed(Exception):
    """An activity failed after its retries. Runtime-neutral."""


class TurnActivities(Protocol):
    async def understand(self, inp: UnderstandInput) -> UnderstandOutput: ...
    async def understand_fallback(self, inp: UnderstandInput) -> UnderstandOutput: ...
    async def retrieve(self, inp: RetrieveInput) -> RetrieveOutput: ...
    async def lookup(self, inp: LookupInput) -> LookupOutput: ...
    async def pick(self, inp: PickInput) -> PickOutput: ...
    async def prices(self, inp: PriceInput) -> PriceOutput: ...
    async def open_question(self, inp: OpenQuestionInput) -> OpenQuestionOutput: ...
    async def summarize(self, inp: SummarizeInput) -> SummarizeOutput: ...


def _pick_count(route: Route, cands: list[Candidate]) -> int:
    p = route.preferences
    n = 2
    if p and p.product_type == ProductType.ACCESSORY and len(p.accessory_categories) >= 2:
        covered = {c.facts.get("category") for c in cands}
        n = max(2, min(3, sum(1 for cat in p.accessory_categories if cat.value in covered)))
    return min(n, len(cands))


async def _pick_validated(acts: TurnActivities, route: Route, cands: list[Candidate], message: str,
                          summary: str, stats: list[CallStats], fallbacks: list[str],
                          raw: list[Pick]) -> list[Pick]:
    """Pick-and-explain, then validate, with one repair and a deterministic floor."""
    assert route.preferences is not None
    n = _pick_count(route, cands)
    inp = PickInput(preferences=route.preferences, candidates=cands, summary=summary, message=message, n=n)
    valid: list[Pick] = []
    try:
        out = await acts.pick(inp)
        stats.append(out.stats)
        raw.extend(out.picks)
        check = guardrails.check_picks(out.picks, cands, n)
        if check.ok:
            return check.valid
        valid = check.valid
        fallbacks.append("pick_repair")
        out2 = await acts.pick(inp.model_copy(update={"repair_feedback": "; ".join(check.errors)}))
        stats.append(out2.stats)
        check2 = guardrails.check_picks(out2.picks, cands, n)
        if len(check2.valid) >= len(valid):
            valid = check2.valid
    except ActivityFailed:
        fallbacks.append("pick_failed")
    if len(valid) < n:
        fallbacks.append("template_picks")
        have = tuple(p.product_id for p in valid)
        valid = valid + template_picks(cands, route.preferences, n - len(valid), avoid=have)
    return valid[:n]


async def run_turn(state: SessionState, req: TurnRequest, acts: TurnActivities) -> tuple[TurnResult, SessionState]:
    s = state.model_copy(deep=True)
    clean = guardrails.sanitize(req.message)
    flags = list(clean.flags)
    stats: list[CallStats] = []
    fallbacks: list[str] = []
    raw_picks: list[Pick] = []

    # ---- model slot 1: understand ------------------------------------------
    u_in = UnderstandInput(
        message=clean.text, summary=s.summary, preferences=s.preferences,
        last_recommended_names=[f"{i}: {n}" for i, n in zip(s.last_recommended_ids, s.last_recommended_names, strict=False)],
        recent_messages=s.recent_messages[-4:],
    )
    try:
        u_out = await acts.understand(u_in)
    except ActivityFailed:
        fallbacks.append("understand_rules")
        u_out = await acts.understand_fallback(u_in)
    stats.append(u_out.stats)
    u = u_out.understanding

    # ---- code: route -------------------------------------------------------
    route = decide(u, s, set(u_out.named_phone_ids))
    products: list[ShownProduct] = []
    relaxed: list[str] = []
    candidate_ids: list[str] = []

    if route.path == Path.RECOMMEND:
        assert route.preferences is not None
        prefs = route.preferences
        r = await acts.retrieve(RetrieveInput(preferences=prefs, exclude_ids=route.exclude_ids, k=CANDIDATES_K))
        stats.append(r.stats)
        candidate_ids = [c.id for c in r.candidates]
        relaxed = r.relaxed
        if not r.candidates:
            reply = responses.no_match_reply(prefs, r.blockers)
            flags.append("no_match")
        else:
            # ---- model slot 2: pick and explain, then code validators ------
            picks = await _pick_validated(acts, route, r.candidates, clean.text, s.summary, stats, fallbacks, raw_picks)
            by_id = {c.id: c for c in r.candidates}
            # ---- code: live price, inserted by code, re-checked against budget
            pr = await acts.prices(PriceInput(ids=[p.product_id for p in picks], lines=prefs.lines or 1))
            stats.append(pr.stats)
            limit = prefs.budget_max * (1.15 if "budget" in relaxed else 1.0) if prefs.budget_max else None
            if limit is not None and any(pr.prices.get(p.product_id, 0) > limit for p in picks):
                fallbacks.append("price_changed")
                keep = [p for p in picks if pr.prices.get(p.product_id, 0) <= limit]
                spare = [c for c in r.candidates if c.id not in {p.product_id for p in keep}]
                pr2 = await acts.prices(PriceInput(ids=[c.id for c in spare], lines=prefs.lines or 1))
                stats.append(pr2.stats)
                ok_spare = [c for c in spare if pr2.prices.get(c.id, 1e9) <= limit]
                keep += template_picks(ok_spare, prefs, len(picks) - len(keep))
                picks = keep
                pr.prices.update(pr2.prices)
            for p in picks:
                c = by_id[p.product_id]
                price = pr.prices.get(p.product_id)
                label = responses.money(price)
                if c.product_type == ProductType.PLAN:
                    label += f"/mo for {prefs.lines or 1} line" + ("s" if (prefs.lines or 1) > 1 else "")
                products.append(ShownProduct(id=c.id, name=c.name, product_type=c.product_type,
                                             price=price, price_label=label, reason=p.reason,
                                             cited_features=p.cited_features))
            unchanged = route.intent == Intent.REFINE and {p.id for p in products} == set(s.last_recommended_ids)
            reply = responses.recommendation_reply(products, prefs, relaxed, route.intent == Intent.MORE_OPTIONS,
                                                   unchanged)
            s.shown_ids = list(dict.fromkeys([*s.shown_ids, *[p.id for p in products]]))
            s.last_recommended_ids = [p.id for p in products]
            s.last_recommended_names = [p.name for p in products]
            s.last_prices = {p.id: p.price for p in products if p.price is not None}
            s.last_candidate_ids = candidate_ids
        s.preferences = prefs

    elif route.path == Path.CLARIFY:
        reply = responses.CLARIFY[route.clarify_for]
        s.clarified = list(dict.fromkeys([*s.clarified, route.clarify_for]))
        if route.preferences is not None:
            s.preferences = route.preferences

    elif route.path == Path.COMPARE:
        lk = await acts.lookup(LookupInput(ids=route.product_ids))
        stats.append(lk.stats)
        pr = await acts.prices(PriceInput(ids=[c.id for c in lk.candidates]))
        stats.append(pr.stats)
        if len(lk.candidates) >= 2:
            reply = responses.compare_reply(lk.candidates, pr.prices)
        else:
            reply = responses.CLARIFY["compare"]

    elif route.path == Path.PRODUCT_ANSWER and not route.product_ids:
        reply = responses.unknown_product_reply(u.unknown_product or "that model")
        flags.append("unknown_product")

    elif route.path == Path.PRODUCT_ANSWER:
        lk = await acts.lookup(LookupInput(ids=route.product_ids))
        stats.append(lk.stats)
        if not lk.candidates:
            reply = responses.FALLBACK
        else:
            c = lk.candidates[0]
            pr = await acts.prices(PriceInput(ids=[c.id]))
            stats.append(pr.stats)
            if u.unknown_product:
                flags.append("unknown_product")
                reply = (f"I can't find the {u.unknown_product} in our catalog, so I can't compare it. "
                         + responses.product_summary(c, pr.prices.get(c.id)))
            elif route.asked_feature is not None and c.product_type == ProductType.PHONE:
                reply = responses.feature_answer(c, route.asked_feature, pr.prices.get(c.id))
            else:
                oq = await acts.open_question(OpenQuestionInput(message=clean.text, preferences=s.preferences,
                                                                product_ids=[c.id]))
                stats.extend(oq.stats)
                reply = guardrails.strip_price_text(oq.answer) or responses.product_summary(c, pr.prices.get(c.id))

    elif route.path == Path.OPEN_QUESTION:
        oq = await acts.open_question(OpenQuestionInput(message=clean.text, preferences=s.preferences,
                                                        product_ids=route.product_ids))
        stats.extend(oq.stats)
        reply = guardrails.strip_price_text(oq.answer) or responses.FALLBACK

    elif route.path == Path.GREETING:
        reply = responses.GREETING
    elif route.path == Path.OUT_OF_SCOPE:
        reply = responses.OUT_OF_SCOPE
    else:
        reply = responses.FALLBACK
        fallbacks.append("unrouted")

    s.turn_count += 1
    s.recent_messages = [*s.recent_messages, Message(role="shopper", text=clean.text),
                         Message(role="assistant", text=reply[:400])][-RECENT_MESSAGES:]
    result = TurnResult(
        session_id=s.session_id, turn_id=req.turn_id, turn_number=s.turn_count, path=route.path,
        intent=route.intent, reply=reply, products=products, relaxed=relaxed, fallbacks=fallbacks,
        flags=flags, stats=stats, understanding=u, candidate_ids=candidate_ids, raw_picks=raw_picks,
    )
    return result, s


def summary_input(state: SessionState) -> SummarizeInput:
    return SummarizeInput(previous_summary=state.summary, preferences=state.preferences,
                          shown_names=[*state.last_recommended_names],
                          recent_messages=state.recent_messages[-4:])


def carry_summary(new: SessionState, current: SessionState) -> SessionState:
    """A summary can land while a turn is awaiting activities. Keep it when the turn writes back."""
    if current.summary_turn > new.summary_turn:
        new = new.model_copy(update={"summary": current.summary, "summary_turn": current.summary_turn})
    return new


def apply_summary(state: SessionState, summary: str, for_turn: int) -> SessionState:
    """Apply a summary only if it is newer than the one we have."""
    if for_turn <= state.summary_turn:
        return state
    s = state.model_copy()
    s.summary = summary
    s.summary_turn = for_turn
    return s
