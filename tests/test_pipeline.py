import pytest

from shopassist.activities import DirectActivities, ShopActivities
from shopassist.local import LocalSession
from shopassist.models import CallStats, Pick, PickOutput


class FailingUnderstand(DirectActivities):
    async def understand(self, inp):
        from shopassist.pipeline import ActivityFailed
        raise ActivityFailed("model down")


class BadPicker(DirectActivities):
    """First pick invents an ID and a price; the repair is still bad."""
    calls = 0

    async def pick(self, inp):
        BadPicker.calls += 1
        return PickOutput(picks=[Pick(product_id="made-up-phone", reason="Only $1!")],
                          stats=CallStats(name="pick", backend="fake", model_slot=True))


@pytest.mark.asyncio
async def test_two_model_slots_on_recommend(services):
    s = LocalSession("p1", services)
    r = await s.send("I need a durable phone with parental controls for my 10 year old")
    assert r.path.value == "recommend" and len(r.products) == 2
    assert r.model_slot_calls == 2
    assert all(p.price is not None for p in r.products)


@pytest.mark.asyncio
async def test_understand_falls_back_to_rules(services):
    s = LocalSession("p2", services, FailingUnderstand(ShopActivities(services)))
    r = await s.send("rugged android phone under $500")
    assert "understand_rules" in r.fallbacks and r.path.value == "recommend" and r.products


@pytest.mark.asyncio
async def test_invalid_picks_repair_then_template(services):
    s = LocalSession("p3", services, BadPicker(ShopActivities(services)))
    r = await s.send("gaming phone under $700")
    assert r.fallbacks[:2] == ["pick_repair", "template_picks"]
    ids = {c for c in r.candidate_ids}
    assert all(p.id in ids for p in r.products)  # never an invented product
    assert "$1" not in r.reply


@pytest.mark.asyncio
async def test_state_survives_restart(services):
    s = LocalSession("p4", services)
    await s.send("phone for my daughter with parental controls")
    await s.flush()
    blob = s.snapshot()
    s2 = LocalSession("p4", services)
    s2.restore(blob)
    r = await s2.send("show me something else")
    assert r.intent.value == "more_options"
    assert not set(p.id for p in r.products) & set(SessionStateIds(blob))


def SessionStateIds(blob):
    from shopassist.models import SessionState
    st = SessionState.model_validate_json(blob)
    return st.last_recommended_ids


@pytest.mark.asyncio
async def test_no_match_explains_the_trade(services):
    s = LocalSession("p5", services)
    r = await s.send("I want an iOS phone with a stylus")
    assert "no_match" in r.flags and "stylus" in r.reply


@pytest.mark.asyncio
async def test_summary_after_reply_and_pii_never_stored(services):
    s = LocalSession("p6", services)
    r = await s.send("my email is a.b@example.com, I need a phone with a big screen for my dad")
    assert s.state.summary == "" and r.products  # the reply came back before the summary ran
    await s.flush()
    st = s.state
    assert st.summary and st.summary_turn == 1
    assert "example.com" not in st.model_dump_json()


def test_workflow_loads_in_temporal_sandbox():
    """Determinism and import restrictions, checked without a server."""
    import asyncio

    from temporalio import workflow
    from temporalio.worker.workflow_sandbox import SandboxedWorkflowRunner

    from shopassist.workflow import ShoppingSessionWorkflow

    async def prepare():
        SandboxedWorkflowRunner().prepare_workflow(workflow._Definition.must_from_class(ShoppingSessionWorkflow))

    asyncio.run(prepare())
