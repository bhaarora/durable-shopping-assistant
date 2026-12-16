"""Temporal activities. Everything with I/O or a model lives here.

Each method does one thing, records its own timing, and raises a typed error.
`DirectActivities` runs the same methods in-process for tests and evals, so
the eval measures the exact code that runs in production.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass

from temporalio import activity
from temporalio.exceptions import ApplicationError

from shopassist.catalog import Catalog, load_catalog
from shopassist.guardrails import strip_unknown_models
from shopassist.models import (
    Blocker,
    CallStats,
    LookupInput,
    LookupOutput,
    OpenQuestionInput,
    OpenQuestionOutput,
    PickInput,
    PickOutput,
    PriceInput,
    PriceOutput,
    RetrieveInput,
    RetrieveOutput,
    SummarizeInput,
    SummarizeOutput,
    UnderstandInput,
    UnderstandOutput,
)
from shopassist.pipeline import ActivityFailed
from shopassist.pricing import PriceService, load_adjustments
from shopassist.ranker import Ranker
from shopassist.taxonomy import ProductType


@dataclass
class Services:
    catalog: Catalog
    prices: PriceService
    ranker: Ranker
    backend: str
    understander: object
    picker: object
    open_question: object
    summarizer: object
    rules_understander: object

    @classmethod
    def build(cls, backend: str | None = None, data_dir: str | None = None) -> Services:
        from shopassist.backends.rules import RulesOpenQuestion, RulesPicker, RulesSummarizer, RulesUnderstander

        backend = backend or os.environ.get("SHOPASSIST_BACKEND", "rules")
        catalog = load_catalog(data_dir)
        prices = PriceService(catalog, load_adjustments(data_dir))
        rules_u = RulesUnderstander(catalog)
        if backend == "claude":
            from shopassist.backends.claude import (
                ClaudeClient,
                ClaudeOpenQuestion,
                ClaudePicker,
                ClaudeSummarizer,
                ClaudeUnderstander,
            )

            client = ClaudeClient()
            return cls(catalog, prices, Ranker(catalog, prices), backend, ClaudeUnderstander(client, catalog),
                       ClaudePicker(client), ClaudeOpenQuestion(client, catalog), ClaudeSummarizer(client), rules_u)
        if backend != "rules":
            raise ValueError(f"unknown backend {backend!r}")
        return cls(catalog, prices, Ranker(catalog, prices), backend, rules_u, RulesPicker(),
                   RulesOpenQuestion(catalog), RulesSummarizer(), rules_u)


def _ms(t0: float) -> float:
    return round((time.perf_counter() - t0) * 1000, 2)


def _classify(e: Exception) -> Exception:
    """Map backend errors to Temporal semantics."""
    from shopassist.backends.claude import ModelConfigError

    if isinstance(e, ModelConfigError):
        return ApplicationError(str(e), type="ModelConfigError", non_retryable=True)
    return e


class ShopActivities:
    def __init__(self, services: Services) -> None:
        self.s = services
        self._phone_ids = {p.id for p in services.catalog.phones}
        self._names = [p.name for p in [*services.catalog.phones, *services.catalog.accessories]]

    def _phones(self, out: UnderstandOutput) -> UnderstandOutput:
        out.named_phone_ids = [i for i in out.understanding.named_product_ids if i in self._phone_ids]
        return out

    @activity.defn(name="understand")
    async def understand(self, inp: UnderstandInput) -> UnderstandOutput:
        t0 = time.perf_counter()
        u = self.s.understander
        try:
            if self.s.backend == "claude":
                understanding, stats = await u.understand(inp)  # type: ignore[attr-defined]
                return self._phones(UnderstandOutput(understanding=understanding, stats=stats))
            understanding = u.understand(inp)  # type: ignore[attr-defined]
        except Exception as e:  # noqa: BLE001
            raise _classify(e) from e
        return self._phones(UnderstandOutput(understanding=understanding,
                            stats=CallStats(name="understand", backend="rules", ms=_ms(t0), model_slot=True)))

    @activity.defn(name="understand_fallback")
    async def understand_fallback(self, inp: UnderstandInput) -> UnderstandOutput:
        t0 = time.perf_counter()
        understanding = self.s.rules_understander.understand(inp)  # type: ignore[attr-defined]
        return self._phones(UnderstandOutput(understanding=understanding,
                            stats=CallStats(name="understand_fallback", backend="rules", ms=_ms(t0))))

    @activity.defn(name="retrieve")
    async def retrieve(self, inp: RetrieveInput) -> RetrieveOutput:
        t0 = time.perf_counter()
        res = self.s.ranker.retrieve(inp.preferences, inp.exclude_ids, inp.k)
        blockers: list[Blocker] = []
        if not res.candidates and inp.preferences.product_type in (None, ProductType.PHONE):
            blockers = [Blocker(constraint=c, matches_without=n)
                        for c, n in self.s.ranker.diagnose_empty(inp.preferences, inp.exclude_ids)]
        return RetrieveOutput(candidates=res.candidates, relaxed=res.relaxed, pool_size=res.pool_size,
                              blockers=blockers, stats=CallStats(name="retrieve", backend="code", ms=_ms(t0)))

    @activity.defn(name="lookup")
    async def lookup(self, inp: LookupInput) -> LookupOutput:
        t0 = time.perf_counter()
        cands = [self.s.catalog.to_candidate(i) for i in inp.ids if self.s.catalog.exists(i)]
        return LookupOutput(candidates=cands, stats=CallStats(name="lookup", backend="code", ms=_ms(t0)))

    @activity.defn(name="pick")
    async def pick(self, inp: PickInput) -> PickOutput:
        t0 = time.perf_counter()
        name = "pick_repair" if inp.repair_feedback else "pick"
        try:
            if self.s.backend == "claude":
                picks, stats = await self.s.picker.pick(inp)  # type: ignore[attr-defined]
                return PickOutput(picks=picks, stats=stats)
            picks = self.s.picker.pick(inp)  # type: ignore[attr-defined]
        except Exception as e:  # noqa: BLE001
            raise _classify(e) from e
        return PickOutput(picks=picks, stats=CallStats(name=name, backend="rules", ms=_ms(t0), model_slot=True))

    @activity.defn(name="prices")
    async def prices(self, inp: PriceInput) -> PriceOutput:
        t0 = time.perf_counter()
        out: dict[str, float] = {}
        for i in inp.ids:
            plan = self.s.catalog.get(i)
            if self.s.catalog.product_type_of(i) == ProductType.PLAN:
                out[i] = self.s.prices.plan_monthly_total(plan, inp.lines)  # type: ignore[arg-type]
            else:
                p = self.s.prices.live_price(i)
                if p is not None:
                    out[i] = p
        return PriceOutput(prices=out, stats=CallStats(name="live_price", backend="code", ms=_ms(t0)))

    @activity.defn(name="open_question")
    async def open_question(self, inp: OpenQuestionInput) -> OpenQuestionOutput:
        t0 = time.perf_counter()
        try:
            if self.s.backend == "claude":
                text, cited, stats = await self.s.open_question.answer(inp)  # type: ignore[attr-defined]
                text = strip_unknown_models(text, self._names, echo=inp.message)  # free text gets the same wall
                return OpenQuestionOutput(answer=text, cited_ids=cited, steps=len(stats), stats=stats)
            text, cited = self.s.open_question.answer(inp)  # type: ignore[attr-defined]
        except Exception as e:  # noqa: BLE001
            raise _classify(e) from e
        return OpenQuestionOutput(answer=text, cited_ids=cited, steps=1,
                                  stats=[CallStats(name="open_question_1", backend="rules", ms=_ms(t0), model_slot=True)])

    @activity.defn(name="summarize")
    async def summarize(self, inp: SummarizeInput) -> SummarizeOutput:
        t0 = time.perf_counter()
        try:
            if self.s.backend == "claude":
                text, stats = await self.s.summarizer.summarize(inp)  # type: ignore[attr-defined]
                return SummarizeOutput(summary=text, stats=stats)
            text = self.s.summarizer.summarize(inp)  # type: ignore[attr-defined]
        except Exception as e:  # noqa: BLE001
            raise _classify(e) from e
        return SummarizeOutput(summary=text, stats=CallStats(name="summarize", backend="rules", ms=_ms(t0), model_slot=True))

    def all(self) -> list:
        return [self.understand, self.understand_fallback, self.retrieve, self.lookup, self.pick, self.prices,
                self.open_question, self.summarize]


class DirectActivities:
    """Runs activities in-process. Converts failures like Temporal would."""

    def __init__(self, acts: ShopActivities) -> None:
        self.a = acts

    async def _call(self, fn, inp):  # type: ignore[no-untyped-def]
        try:
            return await fn(inp)
        except Exception as e:  # noqa: BLE001
            raise ActivityFailed(f"{type(e).__name__}: {e}") from e

    async def understand(self, inp: UnderstandInput) -> UnderstandOutput:
        return await self._call(self.a.understand, inp)

    async def understand_fallback(self, inp: UnderstandInput) -> UnderstandOutput:
        return await self._call(self.a.understand_fallback, inp)

    async def retrieve(self, inp: RetrieveInput) -> RetrieveOutput:
        return await self._call(self.a.retrieve, inp)

    async def lookup(self, inp: LookupInput) -> LookupOutput:
        return await self._call(self.a.lookup, inp)

    async def pick(self, inp: PickInput) -> PickOutput:
        return await self._call(self.a.pick, inp)

    async def prices(self, inp: PriceInput) -> PriceOutput:
        return await self._call(self.a.prices, inp)

    async def open_question(self, inp: OpenQuestionInput) -> OpenQuestionOutput:
        return await self._call(self.a.open_question, inp)

    async def summarize(self, inp: SummarizeInput) -> SummarizeOutput:
        return await self._call(self.a.summarize, inp)
