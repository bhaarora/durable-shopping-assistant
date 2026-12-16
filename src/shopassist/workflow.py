"""One Temporal workflow per shopping session.

Why a workflow per session:
  * Session state (preferences, products shown, summary) lives in workflow
    state, which Temporal persists as event history. A worker crash or deploy
    loses nothing; no separate session store, no cache expiry to tune.
  * Each turn is a workflow Update: a synchronous, validated, durable
    request-response. The client's turn ID is the update ID, so a retried HTTP
    request returns the same answer instead of running the turn twice.
  * The summary runs after the update returns, from the main loop, so the
    shopper never waits for it.
  * An idle timer ends the session; continue-as-new keeps history bounded
    on long sessions.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from shopassist.activities import ShopActivities
    from shopassist.guardrails import MAX_MESSAGE_CHARS
    from shopassist.models import (
        LookupInput,
        LookupOutput,
        OpenQuestionInput,
        OpenQuestionOutput,
        PickInput,
        PickOutput,
        Preferences,
        PriceInput,
        PriceOutput,
        RetrieveInput,
        RetrieveOutput,
        SessionInput,
        SessionOutcome,
        SessionState,
        SummarizeInput,
        SummarizeOutput,
        TurnRequest,
        TurnResult,
        UnderstandInput,
        UnderstandOutput,
    )
    from shopassist.pipeline import ActivityFailed, apply_summary, carry_summary, run_turn, summary_input
    from shopassist.taxonomy import Intent, Path

RECENT_RESULTS = 5
TURN_FAILED = "Sorry, I couldn't finish that just now. Please try again in a moment."

TASK_QUEUE = "shopping-assistant"

# Model calls: quick retries with backoff, then fall back. Never retry config errors.
MODEL_RETRY = RetryPolicy(
    initial_interval=timedelta(milliseconds=300), backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=2), maximum_attempts=3,
    non_retryable_error_types=["ModelConfigError"],
)
CODE_RETRY = RetryPolicy(initial_interval=timedelta(milliseconds=100), maximum_attempts=3)
MODEL_TIMEOUT = timedelta(seconds=15)
CODE_TIMEOUT = timedelta(seconds=3)


class _WorkflowActivities:
    """The pipeline's activity interface, backed by durable Temporal activities."""

    async def _run(self, fn, arg, result_type, model: bool):  # type: ignore[no-untyped-def]
        try:
            return await workflow.execute_activity_method(
                fn, arg,
                start_to_close_timeout=MODEL_TIMEOUT if model else CODE_TIMEOUT,
                retry_policy=MODEL_RETRY if model else CODE_RETRY,
            )
        except ActivityError as e:
            raise ActivityFailed(str(e.cause or e)) from e

    async def understand(self, inp: UnderstandInput) -> UnderstandOutput:
        return await self._run(ShopActivities.understand, inp, UnderstandOutput, True)

    async def understand_fallback(self, inp: UnderstandInput) -> UnderstandOutput:
        return await self._run(ShopActivities.understand_fallback, inp, UnderstandOutput, False)

    async def retrieve(self, inp: RetrieveInput) -> RetrieveOutput:
        return await self._run(ShopActivities.retrieve, inp, RetrieveOutput, False)

    async def lookup(self, inp: LookupInput) -> LookupOutput:
        return await self._run(ShopActivities.lookup, inp, LookupOutput, False)

    async def pick(self, inp: PickInput) -> PickOutput:
        return await self._run(ShopActivities.pick, inp, PickOutput, True)

    async def prices(self, inp: PriceInput) -> PriceOutput:
        return await self._run(ShopActivities.prices, inp, PriceOutput, False)

    async def open_question(self, inp: OpenQuestionInput) -> OpenQuestionOutput:
        return await self._run(ShopActivities.open_question, inp, OpenQuestionOutput, True)

    async def summarize(self, inp: SummarizeInput) -> SummarizeOutput:
        return await self._run(ShopActivities.summarize, inp, SummarizeOutput, True)


@workflow.defn
class ShoppingSessionWorkflow:
    @workflow.init
    def __init__(self, inp: SessionInput) -> None:
        self._state = inp.state or SessionState(session_id=inp.session_id)
        self._idle = timedelta(seconds=inp.idle_timeout_s)
        self._max_turns = inp.max_turns_per_run
        self._turns_this_run = 0
        self._lock = asyncio.Lock()  # one turn at a time, in arrival order
        self._acts = _WorkflowActivities()
        self._pending_summary_for: int = 0
        self._closed = False
        self._ended_by = ""
        # Temporal dedupes update IDs within one run. Keeping the last few results lets a
        # retried turn that crosses a continue-as-new boundary still return the stored answer.
        self._recent: dict[str, TurnResult] = dict(inp.recent_results)

    # ---- main loop: summaries, idle expiry, continue-as-new ------------------
    @workflow.run
    async def run(self, inp: SessionInput) -> SessionOutcome:
        while True:
            try:
                await workflow.wait_condition(
                    lambda: self._pending_summary_for > 0 or self._closed or self._should_roll(),
                    timeout=self._idle,
                )
            except TimeoutError:
                if not self._lock.locked():
                    self._closed, self._ended_by = True, "idle"

            if self._pending_summary_for:
                turn, self._pending_summary_for = self._pending_summary_for, 0
                try:
                    out = await self._acts.summarize(summary_input(self._state))
                    self._state = apply_summary(self._state, out.summary, turn)
                except ActivityFailed:
                    workflow.logger.warning("summary failed; keeping the previous summary")

            if self._closed:
                await workflow.wait_condition(workflow.all_handlers_finished)
                return SessionOutcome(session_id=self._state.session_id, turns=self._state.turn_count,
                                      shown_ids=self._state.shown_ids, ended_by=self._ended_by)

            if self._should_roll():
                await workflow.wait_condition(
                    lambda: workflow.all_handlers_finished() and self._pending_summary_for == 0)
                workflow.continue_as_new(SessionInput(
                    session_id=self._state.session_id, state=self._state, recent_results=self._recent,
                    idle_timeout_s=int(self._idle.total_seconds()), max_turns_per_run=self._max_turns))

    def _should_roll(self) -> bool:
        return self._turns_this_run >= self._max_turns or workflow.info().is_continue_as_new_suggested()

    # A failed turn (apology) is not stored, so retrying it runs it again, which is what a retry is for.

    # ---- one shopper turn ------------------------------------------------------
    @workflow.update
    async def send_message(self, req: TurnRequest) -> TurnResult:
        async with self._lock:
            if req.turn_id in self._recent:
                return self._recent[req.turn_id]
            try:
                result, new_state = await run_turn(self._state, req, self._acts)
            except (ActivityFailed, ValueError, KeyError, IndexError, TypeError, AssertionError) as e:
                # A plain exception escaping an Update handler fails the workflow task, and Temporal retries
                # the task until the code is fixed: right for bugs, wrong for a waiting shopper. Activity
                # failures and data errors return an apology; state is unchanged. Anything else still fails
                # the task, so a real bug surfaces and the session resumes after a fixed deploy.
                workflow.logger.warning("turn failed: %s: %s", type(e).__name__, e)
                return TurnResult(session_id=req.session_id, turn_id=req.turn_id, turn_number=self._state.turn_count,
                                  path=Path.FALLBACK, intent=Intent.OTHER, reply=TURN_FAILED, fallbacks=["turn_failed"])
            self._state = carry_summary(new_state, self._state)  # the summary may have landed mid-turn
            self._turns_this_run += 1
            self._pending_summary_for = self._state.turn_count
            self._recent[req.turn_id] = result
            while len(self._recent) > RECENT_RESULTS:
                self._recent.pop(next(iter(self._recent)))
            return result

    @send_message.validator
    def _validate_message(self, req: TurnRequest) -> None:
        # Rejected updates never enter history, so bad input costs nothing durable.
        if self._closed:
            raise ValueError("session has ended")
        if not req.message or not req.message.strip():
            raise ValueError("empty message")
        if len(req.message) > MAX_MESSAGE_CHARS * 4:
            raise ValueError("message too long")
        if req.session_id != self._state.session_id:
            raise ValueError("wrong session")

    @workflow.update
    async def end_session(self) -> SessionOutcome:
        self._closed, self._ended_by = True, "shopper"
        return SessionOutcome(session_id=self._state.session_id, turns=self._state.turn_count,
                              shown_ids=self._state.shown_ids, ended_by="shopper")

    @workflow.query
    def preferences(self) -> Preferences:
        return self._state.preferences

    @workflow.query
    def shown_ids(self) -> list[str]:
        return self._state.shown_ids

    @workflow.query
    def summary(self) -> str:
        return self._state.summary
