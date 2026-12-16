"""In-process session runner for tests, evals and a no-server demo.

State is serialized to JSON after every turn and read back before the next,
so anything that would not survive a Temporal worker restart fails here too.
"""

from __future__ import annotations

import asyncio
import itertools

from shopassist.activities import DirectActivities, Services, ShopActivities
from shopassist.models import SessionState, TurnRequest, TurnResult
from shopassist.pipeline import ActivityFailed, apply_summary, carry_summary, run_turn, summary_input


class LocalSession:
    def __init__(self, session_id: str, services: Services | None = None,
                 acts: DirectActivities | None = None) -> None:
        self.services = services or Services.build()
        self.acts = acts or DirectActivities(ShopActivities(self.services))
        self._blob = SessionState(session_id=session_id).model_dump_json()
        self._ids = itertools.count(1)
        self._summary_task: asyncio.Task[None] | None = None

    @property
    def state(self) -> SessionState:
        return SessionState.model_validate_json(self._blob)

    def restore(self, blob: str) -> None:
        self._blob = blob

    def snapshot(self) -> str:
        return self._blob

    async def flush(self) -> None:
        """Wait for the background summary, if one is running."""
        if self._summary_task is not None:
            await self._summary_task
            self._summary_task = None

    async def _summarize(self, turn: int) -> None:
        state = SessionState.model_validate_json(self._blob)
        try:
            out = await self.acts.summarize(summary_input(state))
        except ActivityFailed:
            return  # a missing summary never fails a turn
        latest = SessionState.model_validate_json(self._blob)
        self._blob = apply_summary(latest, out.summary, turn).model_dump_json()

    async def send(self, message: str, run_summary: bool = True) -> TurnResult:
        state = SessionState.model_validate_json(self._blob)  # read from "durable store"
        req = TurnRequest(session_id=state.session_id, turn_id=f"t{next(self._ids)}", message=message)
        result, new_state = await run_turn(state, req, self.acts)
        current = SessionState.model_validate_json(self._blob)  # a summary may have landed meanwhile
        new_state = carry_summary(new_state, current)
        self._blob = new_state.model_dump_json()
        if run_summary:  # runs after the reply is returned, like the workflow's main loop
            self._summary_task = asyncio.ensure_future(self._summarize(new_state.turn_count))
        return result
