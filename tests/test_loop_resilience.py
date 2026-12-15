"""Turn-loop resilience: provider fallback, tool errors, redaction scope,
and recency of restated facts. Written from two review passes on 2026-12-15."""
from __future__ import annotations

import asyncio

import pytest

from kaizen.core.context import ContextEngine
from kaizen.core.loop import AgentLoop
from kaizen.core.models import Message, Role, Session, ToolCall
from kaizen.memory.base import Fact
from kaizen.memory.inmemory import InMemoryStore
from kaizen.memory.scribe import Scribe
from kaizen.orchestration.router import Router
from kaizen.providers.base import CompletionRequest, CompletionResponse, Tier
from kaizen.safety.redact import redact
from kaizen.tools.base import ToolRegistry
from kaizen.tools.builtin import EchoTool


class Scripted:
    """Fails on the listed call numbers; otherwise answers with a tool call
    (if ``tool``) until it sees a tool result, then text."""

    def __init__(self, name, tier, fail_calls=(), tool=None, always_tool=False, exc=None):
        self.name, self.tier = name, tier
        self.fail_calls, self.tool, self.always_tool = set(fail_calls), tool, always_tool
        self.exc = exc or RuntimeError(f"{name} down")
        self.calls = 0

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        self.calls += 1
        if self.calls in self.fail_calls or "all" in self.fail_calls:
            raise self.exc
        has_tool = request.messages and request.messages[-1].role is Role.TOOL
        if self.tool and (self.always_tool or not has_tool):
            return CompletionResponse(tool_calls=[ToolCall(name=self.tool, arguments={"text": "x"})])
        return CompletionResponse(text=f"{self.name} says hi")


def _loop(providers, max_tool_rounds=3):
    tools = ToolRegistry()
    tools.register(EchoTool())
    return AgentLoop(
        Router(providers), ContextEngine(InMemoryStore()), tools,
        max_tool_rounds=max_tool_rounds, background_cognition=False,
    )


async def _say(loop, text="analyze this"):
    return await loop.handle(Session(), Message(role=Role.USER, content=text))


async def test_two_failures_in_one_turn_are_both_named():
    # Round 1: frontier fails, local (first fallback) answers with a tool call.
    # Round 2: local fails, cheap answers.
    frontier = Scripted("frontier", Tier.FRONTIER, fail_calls={"all"})
    local = Scripted("local", Tier.LOCAL, fail_calls={2}, tool="echo")
    cheap = Scripted("cheap", Tier.CHEAP)
    reply = await _say(_loop({Tier.LOCAL: local, Tier.CHEAP: cheap, Tier.FRONTIER: frontier}))
    assert reply.name == "cheap"
    assert reply.content == "[frontier, local unavailable; answered by cheap] cheap says hi"


async def test_note_kept_at_tool_round_limit():
    frontier = Scripted("frontier", Tier.FRONTIER, fail_calls={"all"})
    local = Scripted("local", Tier.LOCAL, tool="echo", always_tool=True)
    reply = await _say(_loop({Tier.LOCAL: local, Tier.FRONTIER: frontier}, max_tool_rounds=2))
    assert reply.content == "[frontier unavailable; answered by local] (stopped: tool-round limit)"


async def test_all_providers_failing_raises_first_error():
    first = ValueError("first")
    frontier = Scripted("frontier", Tier.FRONTIER, fail_calls={"all"}, exc=first)
    local = Scripted("local", Tier.LOCAL, fail_calls={"all"})
    with pytest.raises(ValueError, match="first"):
        await _say(_loop({Tier.LOCAL: local, Tier.FRONTIER: frontier}))


async def test_cancellation_is_not_swallowed_by_fallback():
    frontier = Scripted("frontier", Tier.FRONTIER, fail_calls={"all"}, exc=asyncio.CancelledError())
    local = Scripted("local", Tier.LOCAL)
    with pytest.raises(asyncio.CancelledError):
        await _say(_loop({Tier.LOCAL: local, Tier.FRONTIER: frontier}))
    assert local.calls == 0


async def test_failing_tool_becomes_a_message():
    class Boom:
        name, description = "boom", "fails"

        async def run(self, **kwargs):
            raise OSError("disk gone")

    local = Scripted("local", Tier.LOCAL, tool="boom")
    loop = _loop({Tier.LOCAL: local})
    loop.tools.register(Boom())
    session = Session()
    reply = await loop.handle(session, Message(role=Role.USER, content="hi"))
    tool_msg = next(m for m in session.messages if m.role is Role.TOOL)
    assert tool_msg.content == "[tool 'boom' failed: OSError: disk gone]"
    assert reply.content == "local says hi"


async def test_conversation_keeps_shas_paths_and_urls_but_not_keys():
    local = Scripted("local", Tier.LOCAL)
    session = Session()
    text = (
        "revert c916a44c06b1e2f3a4b5c6d7e8f90123456789ab, open "
        "C:/Users/someone/Github Stuff/Kaizen/kaizen/core/loop_resilience_module.py, "
        "see https://github.com/mal0ware/Kaizen/commit/c916a44c06b1e2f3a4b5c6d7e8f90123456789ab "
        "and my key sk-ant-api03-AbCdEfGhIjKlMnOpQrStUvWxYz012345"
    )
    await _loop({Tier.LOCAL: local}).handle(session, Message(role=Role.USER, content=text))
    stored = session.messages[0].content
    assert "c916a44c06b1e2f3a4b5c6d7e8f90123456789ab" in stored
    assert "loop_resilience_module.py" in stored
    assert "sk-ant-api03" not in stored
    # the stricter default is still available to callers that want it
    assert "c916a44c06b1e2f3a4b5c6d7e8f90123456789ab" not in redact(text)


async def test_restated_value_wins_recall_again():
    class Extract:
        name, tier = "x", Tier.LOCAL

        async def complete(self, request):
            last = request.messages[-1].content.rsplit("user: my colour is ", 1)[-1].strip()
            return CompletionResponse(
                text=f'[{{"subject": "user", "attribute": "colour", "value": "{last}"}}]'
            )

    memory = InMemoryStore()
    scribe = Scribe(Extract(), memory)
    session = Session()
    for colour in ("blue", "green", "blue"):
        session.add(Message(role=Role.USER, content=f"my colour is {colour}"))
        await scribe.observe(session)
        await asyncio.sleep(0.002)
    first = (await memory.search("what is my colour"))[0]
    assert isinstance(first, Fact) and first.value == "blue"
