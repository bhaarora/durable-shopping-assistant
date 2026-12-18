"""Temporal integration tests. Need a Temporal dev server (downloaded by the SDK).

They skip when the server cannot be started (for example offline). CI sets
REQUIRE_TEMPORAL=1, so there a missing server fails the build.
"""

from __future__ import annotations

import asyncio
import os
import uuid

import pytest
import pytest_asyncio
from temporalio.client import Client, WithStartWorkflowOperation, WorkflowUpdateFailedError
from temporalio.common import WorkflowIDConflictPolicy
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Replayer, Worker

from shopassist.activities import Services, ShopActivities
from shopassist.codec import data_converter
from shopassist.models import SessionInput, TurnRequest
from shopassist.workflow import ShoppingSessionWorkflow

pytestmark = pytest.mark.asyncio(loop_scope="session")


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def client():
    try:
        env = await asyncio.wait_for(WorkflowEnvironment.start_local(data_converter=data_converter()), 180)
    except Exception as e:  # noqa: BLE001
        if os.environ.get("REQUIRE_TEMPORAL") == "1":
            raise  # in CI a missing server is a failure, not a skip
        pytest.skip(f"Temporal dev server unavailable: {e}")
    yield env.client
    await env.shutdown()


def worker(client: Client, queue: str, services: Services | None = None) -> Worker:
    acts = ShopActivities(services or Services.build("rules"))
    return Worker(client, task_queue=queue, workflows=[ShoppingSessionWorkflow], activities=acts.all())


async def turn(client: Client, queue: str, sid: str, msg: str, turn_id: str | None = None, **inp):
    tid = turn_id or uuid.uuid4().hex
    start = WithStartWorkflowOperation(
        ShoppingSessionWorkflow.run, SessionInput(session_id=sid, **inp), id=f"shop-{sid}", task_queue=queue,
        id_conflict_policy=WorkflowIDConflictPolicy.USE_EXISTING)
    return await client.execute_update_with_start_workflow(
        ShoppingSessionWorkflow.send_message, TurnRequest(session_id=sid, turn_id=tid, message=msg),
        start_workflow_operation=start, id=tid)


async def test_update_with_start_and_follow_up(client):
    q, sid = f"q-{uuid.uuid4().hex}", uuid.uuid4().hex
    async with worker(client, q):
        r1 = await turn(client, q, sid, "I need a durable phone with parental controls for my son")
        r2 = await turn(client, q, sid, "only Android")
    assert r1.path.value == "recommend" and len(r1.products) == 2
    assert r2.turn_number == 2 and r2.intent.value == "refine"


async def test_same_turn_id_runs_once(client):
    q, sid = f"q-{uuid.uuid4().hex}", uuid.uuid4().hex
    async with worker(client, q):
        a = await turn(client, q, sid, "gaming phone under $700", turn_id="fixed-1")
        b = await turn(client, q, sid, "gaming phone under $700", turn_id="fixed-1")
    assert a.turn_number == b.turn_number == 1 and a.products == b.products


async def test_worker_restart_loses_nothing(client):
    q, sid = f"q-{uuid.uuid4().hex}", uuid.uuid4().hex
    async with worker(client, q):
        r1 = await turn(client, q, sid, "phone for my daughter with parental controls")
    async with worker(client, q):  # a fresh worker: no in-process memory
        r2 = await turn(client, q, sid, "show me something else")
        prefs = await client.get_workflow_handle(f"shop-{sid}").query(ShoppingSessionWorkflow.preferences)
    assert not {p.id for p in r1.products} & {p.id for p in r2.products}
    assert "kids" in [u.value for u in prefs.use_cases]


async def test_model_outage_degrades_to_rules(client):
    class Down:
        def understand(self, inp):
            raise RuntimeError("model unavailable")

    services = Services.build("rules")
    services.understander = Down()
    q, sid = f"q-{uuid.uuid4().hex}", uuid.uuid4().hex
    async with worker(client, q, services):
        r = await turn(client, q, sid, "rugged android phone under $500")
    assert "understand_rules" in r.fallbacks and r.products


async def test_summary_runs_after_reply(client):
    q, sid = f"q-{uuid.uuid4().hex}", uuid.uuid4().hex
    async with worker(client, q):
        await turn(client, q, sid, "big screen phone for my dad")
        h = client.get_workflow_handle(f"shop-{sid}")
        for _ in range(50):
            if await h.query(ShoppingSessionWorkflow.summary):
                break
            await asyncio.sleep(0.1)
        assert "phone" in await h.query(ShoppingSessionWorkflow.summary)


async def test_validator_rejects_empty_message(client):
    q, sid = f"q-{uuid.uuid4().hex}", uuid.uuid4().hex
    async with worker(client, q):
        await turn(client, q, sid, "hi")
        h = client.get_workflow_handle(f"shop-{sid}")
        with pytest.raises(WorkflowUpdateFailedError):
            await h.execute_update(ShoppingSessionWorkflow.send_message,
                                   TurnRequest(session_id=sid, turn_id="blank", message="   "))


async def test_idle_session_ends(client):
    q, sid = f"q-{uuid.uuid4().hex}", uuid.uuid4().hex
    async with worker(client, q):
        await turn(client, q, sid, "hi", idle_timeout_s=2)
        # A bare handle has no return type, so the result would decode to a dict. Type it.
        outcome = await client.get_workflow_handle_for(ShoppingSessionWorkflow.run, f"shop-{sid}").result()
    assert outcome.ended_by == "idle" and outcome.turns == 1


async def test_continue_as_new_keeps_state(client):
    q, sid = f"q-{uuid.uuid4().hex}", uuid.uuid4().hex
    async with worker(client, q):
        r1 = await turn(client, q, sid, "phone for my son", max_turns_per_run=2)
        await turn(client, q, sid, "only Android", max_turns_per_run=2)
        await asyncio.sleep(1.0)  # let the run roll over
        r3 = await turn(client, q, sid, "show me something else", max_turns_per_run=2)
    assert r3.turn_number == 3
    assert not {p.id for p in r1.products} & {p.id for p in r3.products}


async def test_history_replays_deterministically(client):
    q, sid = f"q-{uuid.uuid4().hex}", uuid.uuid4().hex
    async with worker(client, q):
        await turn(client, q, sid, "I need a case and a screen protector for the Halo 16")
        await turn(client, q, sid, "what is eSIM?")
        h = client.get_workflow_handle(f"shop-{sid}")
        await h.execute_update(ShoppingSessionWorkflow.end_session)
        await h.result()
    history = await h.fetch_history()
    await Replayer(workflows=[ShoppingSessionWorkflow], data_converter=data_converter()).replay_workflow(history)


async def test_failed_turn_returns_apology_and_session_survives(client):
    class BrokenRanker:
        calls = 0

        def retrieve(self, *a, **k):
            BrokenRanker.calls += 1
            raise RuntimeError("catalog store down")

    broken = Services.build("rules")
    real_ranker = broken.ranker
    broken.ranker = BrokenRanker()
    q, sid = f"q-{uuid.uuid4().hex}", uuid.uuid4().hex
    async with worker(client, q, broken):
        r1 = await turn(client, q, sid, "rugged android phone under $500")
    assert r1.fallbacks == ["turn_failed"] and r1.turn_number == 0
    broken.ranker = real_ranker
    async with worker(client, q, Services.build("rules")):
        r2 = await turn(client, q, sid, "rugged android phone under $500")
    assert r2.products and r2.turn_number == 1


async def test_retried_turn_id_after_continue_as_new_returns_stored_answer(client):
    q, sid = f"q-{uuid.uuid4().hex}", uuid.uuid4().hex
    async with worker(client, q):
        await turn(client, q, sid, "phone for my son", max_turns_per_run=2)
        r2 = await turn(client, q, sid, "only Android", turn_id="dup-2", max_turns_per_run=2)
        await asyncio.sleep(1.0)  # the run rolls over after turn 2
        again = await turn(client, q, sid, "only Android", turn_id="dup-2", max_turns_per_run=2)
    assert again.turn_number == r2.turn_number == 2 and again.products == r2.products
