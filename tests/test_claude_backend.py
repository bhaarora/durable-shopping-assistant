"""Claude backend wiring, tested with a fake Messages API (no network, no key)."""

from __future__ import annotations

from types import SimpleNamespace as NS

import anthropic
import httpx
import pytest

from shopassist.backends.claude import (
    ClaudeClient,
    ClaudeOpenQuestion,
    ClaudePicker,
    ClaudeUnderstander,
    ModelConfigError,
    understanding_tool,
)
from shopassist.catalog import load_catalog
from shopassist.models import OpenQuestionInput, PickInput, Preferences, UnderstandInput


def usage():
    return NS(input_tokens=1200, output_tokens=80, cache_read_input_tokens=1000)


class FakeMessages:
    def __init__(self, script):
        self.script, self.calls = list(script), []

    async def create(self, **kw):
        self.calls.append(kw)
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


def tool_use(name, data, id_="tu1"):
    return NS(content=[NS(type="tool_use", name=name, input=data, id=id_,
                          model_dump=lambda: {"type": "tool_use", "id": id_, "name": name, "input": data})],
              usage=usage())


def client_with(script):
    c = ClaudeClient.__new__(ClaudeClient)
    c._anthropic = anthropic
    c.client = NS(messages=FakeMessages(script))
    return c


def _walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def assert_strict_compatible(tool):
    assert tool["strict"] is True
    for node in _walk(tool["input_schema"]):
        assert not {"minimum", "maximum", "minLength", "maxLength", "maxItems", "uniqueItems"} & set(node)
        assert node.get("minItems", 0) <= 1
        if node.get("type") == "object":
            assert node["additionalProperties"] is False
    optional = sum(1 for k in tool["input_schema"]["properties"] if k not in tool["input_schema"].get("required", []))
    assert optional <= 24
    nullable = sum(1 for v in tool["input_schema"]["properties"].values() if "anyOf" in v)
    assert nullable <= 16


def test_schema_constrains_ids_and_labels():
    tool = understanding_tool(load_catalog())
    props = tool["input_schema"]["properties"]
    assert "halo-16" in props["named_product_ids"]["items"]["enum"]
    assert "other" in props["intent"]["enum"]
    assert_strict_compatible(tool)


@pytest.mark.asyncio
async def test_brand_case_is_normalized():
    c = client_with([tool_use("record_understanding", {"intent": "Refine", "brands_exclude": ["halo"], "os": "IOS"})])
    u, _ = await ClaudeUnderstander(c, load_catalog()).understand(UnderstandInput(message="anything but halo"))
    assert u.brands_exclude == ["Halo"] and u.intent.value == "refine" and u.os.value == "ios"


@pytest.mark.asyncio
async def test_understand_parses_and_drops_unknown_ids():
    c = client_with([tool_use("record_understanding",
                              {"intent": "recommend", "product_type": "phone", "use_cases": ["kids"],
                               "must_have": ["rugged"], "named_product_ids": ["halo-16", "not-real"], "os": None})])
    u, stats = await ClaudeUnderstander(c, load_catalog()).understand(UnderstandInput(message="tough phone for my kid"))
    assert u.intent.value == "recommend" and u.named_product_ids == ["halo-16"]
    assert stats.model_slot and stats.cache_read_tokens == 1000
    call = c.client.messages.calls[0]
    assert call["tool_choice"] == {"type": "tool", "name": "record_understanding"}
    assert call["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "<shopper_message>tough phone for my kid</shopper_message>" in call["messages"][0]["content"]


@pytest.mark.asyncio
async def test_picker_schema_is_limited_to_candidates():
    cat = load_catalog()
    cands = [cat.to_candidate("cobalt-trek-r3"), cat.to_candidate("lumen-junior")]
    c = client_with([tool_use("submit_picks", {"picks": [
        {"product_id": "cobalt-trek-r3", "reason": "Built tough.", "cited_features": ["rugged"]},
        {"product_id": "lumen-junior", "reason": "Small and safe.", "cited_features": ["parental_controls"]}]})])
    picks, _ = await ClaudePicker(c).pick(PickInput(preferences=Preferences(), candidates=cands, n=2))
    assert [p.product_id for p in picks] == ["cobalt-trek-r3", "lumen-junior"]
    tool = c.client.messages.calls[0]["tools"][0]
    schema = tool["input_schema"]["properties"]["picks"]
    assert schema["items"]["properties"]["product_id"]["enum"] == ["cobalt-trek-r3", "lumen-junior"]
    assert_strict_compatible(tool)  # the pick count is enforced by the validator, not the schema


@pytest.mark.asyncio
async def test_bad_request_is_not_retryable():
    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    err = anthropic.BadRequestError("bad", response=httpx.Response(400, request=req), body=None)
    c = client_with([err])
    with pytest.raises(ModelConfigError):
        await ClaudeUnderstander(c, load_catalog()).understand(UnderstandInput(message="hi"))


@pytest.mark.asyncio
async def test_open_question_loop_is_bounded():
    cat = load_catalog()
    script = [tool_use("search_guides", {"query": "esim"}, "a"), tool_use("search_guides", {"query": "esim"}, "b"),
              tool_use("answer", {"text": "eSIM is a built-in SIM.", "cited_ids": ["guide-esim", "made-up"]}, "c")]
    c = client_with(script)
    text, cited, stats = await ClaudeOpenQuestion(c, cat).answer(OpenQuestionInput(message="what is esim", max_steps=3))
    assert text.startswith("eSIM") and cited == ["guide-esim"] and len(stats) == 3
    assert c.client.messages.calls[-1]["tool_choice"] == {"type": "tool", "name": "answer"}  # last step forced
    for t in c.client.messages.calls[0]["tools"]:
        assert_strict_compatible(t)
