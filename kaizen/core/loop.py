"""The agent loop: assemble context -> route -> complete -> run tools -> repeat.

After producing a reply it kicks off the scribe and the curator (if configured)
as background tasks, so ambient learning and persona-evolution proposals never
add latency to the response. Set ``background_cognition=False`` to await them
inline instead — the headless service does this so every turn's learning is
complete (and snapshot-able) before the reply goes out.

With an identity graph, every incoming message is attributed to an account
and entity first (created on first sight), before anything else sees it.
"""
from __future__ import annotations

import asyncio
import logging

from kaizen.core.context import ContextEngine
from kaizen.core.factcheck import FactCheckReport, FactVerifier, annotate
from kaizen.core.models import Message, Role, Session
from kaizen.curator.trial import submit as submit_proposal
from kaizen.identity.attribution import attribute
from kaizen.identity.store import IdentityGraph
from kaizen.orchestration.router import Router
from kaizen.providers.base import CompletionRequest
from kaizen.safety.redact import redact, scrub_message
from kaizen.tools.base import ToolRegistry

log = logging.getLogger(__name__)


class AgentLoop:
    def __init__(
        self,
        router: Router,
        context: ContextEngine,
        tools: ToolRegistry,
        scribe=None,
        curator=None,
        proposal_queue=None,
        max_tool_rounds: int = 3,
        background_cognition: bool = True,
        trialer=None,
        identity: IdentityGraph | None = None,
        verifier: FactVerifier | None = None,
    ):
        self.router = router
        self.context = context
        self.tools = tools
        self.scribe = scribe
        self.curator = curator
        self.proposal_queue = proposal_queue
        self.max_tool_rounds = max_tool_rounds
        self.background_cognition = background_cognition
        self.trialer = trialer  # optional ProposalTrialer: measure before queueing
        self.identity = identity  # who said what (ADR 0003); None = everyone is "user"
        self.verifier = verifier  # fact-verified reasoning (kaizen.core.factcheck); None = off

    def _maybe_scribe(self, session: Session) -> None:
        if self.scribe is None:
            return
        try:
            asyncio.create_task(self.scribe.observe(session))
        except RuntimeError:
            pass  # no running event loop (e.g. called synchronously) — skip

    def _maybe_curate(self, session: Session) -> None:
        if self.curator is None or self.proposal_queue is None:
            return
        try:
            asyncio.create_task(self._curate(session))
        except RuntimeError:
            pass

    async def _curate(self, session: Session) -> None:
        """Run the curator and push proposals into the queue. Swallows errors —
        a failed curation pass must never break the conversation."""
        try:
            proposals = await self.curator.review(session)
            for proposal in proposals:
                await submit_proposal(
                    self.proposal_queue, proposal, self.trialer,
                    learned_traits=self.context.learned_traits,
                )
        except Exception:
            return

    async def _after_turn(self, session: Session) -> None:
        """Post-turn cognition: fire-and-forget by default, awaited inline
        when ``background_cognition`` is off."""
        if self.background_cognition:
            self._maybe_scribe(session)
            self._maybe_curate(session)
            return
        if self.scribe is not None:
            await self.scribe.observe(session)
        if self.curator is not None and self.proposal_queue is not None:
            await self._curate(session)

    async def _complete(self, provider, request: CompletionRequest):  # type: ignore[no-untyped-def]
        """Call ``provider``; if it fails, try the other configured tiers in
        fallback order. Returns (provider_used, response, names_that_failed).
        If every provider fails, the first error is raised."""
        try:
            response = await provider.complete(request)
        except Exception:
            failed = [provider.name]
            for other in self.router.fallbacks(provider):
                try:
                    response = await other.complete(request)
                except Exception:
                    failed.append(other.name)
                    continue
                self._record(other, response)
                return other, response, failed
            raise
        self._record(provider, response)
        return provider, response, []

    def _record(self, provider, response) -> None:  # type: ignore[no-untyped-def]
        """Count spend; a failure to save it must not lose a reply already paid for."""
        try:
            self.router.record(provider, response)
        except Exception:
            log.warning("could not record spend for %s", provider.name, exc_info=True)

    @staticmethod
    def _fallback_note(failed: list[str], provider) -> str:  # type: ignore[no-untyped-def]
        """A fallback is never silent: the reply names every provider that
        failed this turn and the one that answered."""
        if not failed:
            return ""
        names = ", ".join(dict.fromkeys(failed))
        return f"[{names} unavailable; answered by {provider.name}] "

    async def _run_tool(self, name: str, arguments: dict) -> str:
        """Run a tool; a missing or failing tool becomes a tool message the
        model can read, never an exception that ends the turn."""
        tool = self.tools.get(name)
        if tool is None:
            return f"[tool '{name}' not found]"
        try:
            return str(await tool.run(**arguments))
        except Exception as exc:
            return f"[tool '{name}' failed: {type(exc).__name__}: {exc}]"

    async def _verify(
        self, session: Session, user_message: Message, text: str
    ) -> tuple[str, FactCheckReport | None]:
        """Check the drafted reply's claims about the speaker against their
        stored facts. A failed check leaves the reply as drafted."""
        if self.verifier is None:
            return text, None
        try:
            report = await self.verifier.check(session, user_message, text)
        except Exception:
            log.warning("fact check failed; reply sent unchecked", exc_info=True)
            return text, None
        return annotate(text, report), report

    async def handle(self, session: Session, user_message: Message) -> Message:
        # Redact likely credentials before the message is stored, sent to a
        # model, or seen by the scribe (kaizen.safety.redact).
        # The catch-all "opaque" rule is off here: it would also mask git
        # SHAs, paths and URLs that the conversation needs.
        user_message = scrub_message(user_message, opaque=False)
        session.add(user_message)
        if self.identity is not None:
            attribute(self.identity, session, user_message)
        # Off the event loop: the first classifier call loads an ONNX model.
        difficulty = await asyncio.to_thread(self.router.triage, user_message)
        # The cap is checked once per turn: a turn already on a paid tier may
        # finish its tool rounds there even if it crosses the cap, and turns
        # that start together (Discord) can all pass the check before any of
        # them has recorded spend. It bounds a day's spend, not each call.
        note = "[daily budget reached; answered locally] " if self.router.capped(difficulty) else ""
        provider = self.router.choose(difficulty)
        failed: list[str] = []

        for _ in range(self.max_tool_rounds):
            messages = await self.context.build(session)
            request = CompletionRequest(messages=messages, tools=self.tools.specs())
            provider, response, round_failed = await self._complete(provider, request)
            failed.extend(round_failed)

            if response.tool_calls:
                session.add(
                    Message(
                        role=Role.ASSISTANT,
                        content=response.text,
                        name=provider.name,
                        tool_calls=response.tool_calls,
                    )
                )
                for call in response.tool_calls:
                    result = await self._run_tool(call.name, call.arguments)
                    session.add(
                        Message(
                            role=Role.TOOL,
                            name=call.name,
                            content=redact(result, opaque=False),
                            tool_call_id=call.id,
                        )
                    )
                continue

            text, checked = await self._verify(session, user_message, response.text)
            assistant = session.add(
                Message(
                    role=Role.ASSISTANT,
                    content=note + self._fallback_note(failed, provider) + text,
                    name=provider.name,
                    fact_check=checked.to_dict() if checked else None,
                )
            )
            await self._after_turn(session)
            return assistant

        assistant = session.add(
            Message(
                role=Role.ASSISTANT,
                content=note + self._fallback_note(failed, provider) + "(stopped: tool-round limit)",
                name=provider.name,
            )
        )
        await self._after_turn(session)
        return assistant
