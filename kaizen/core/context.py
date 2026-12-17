"""Context engine: assembles the message list sent to a model.

Builds: persona block (ADR 0014 — identity prior + curator-approved learned
traits + per-turn tone hint) → who you are talking to (ADR 0003) → memory
recall (ADR 0002) → recent turns.

With an identity graph, recall is limited to facts about the current speaker,
and the speaker block names them and nobody else. In a shared place (a server
channel other people read) nothing private is recalled at all: no facts, and a
speaker block with only a name and a platform. Without an identity graph
nothing is recalled either, since there is no way to tell whose facts are whose.
Compression and semantic (pgvector) recall arrive later; the interface stays
the same.
"""
from __future__ import annotations

from datetime import tzinfo
from typing import TYPE_CHECKING

from kaizen.core.models import Message, Role, Session
from kaizen.identity.attribution import attribute, is_operator, recall_subjects, speaker_block
from kaizen.identity.store import IdentityGraph
from kaizen.memory.base import MemoryStore
from kaizen.persona import classify_tone, render_prior, tone_hint

if TYPE_CHECKING:
    from kaizen.world.watcher import WorldContext


class ContextEngine:
    def __init__(
        self,
        memory: MemoryStore,
        system_prompt: str | None = None,
        learned_traits: list[str] | None = None,
        use_persona: bool = True,
        max_turns: int = 20,
        tz: tzinfo | None = None,
        identity: IdentityGraph | None = None,
        world: WorldContext | None = None,
    ):
        self.memory = memory
        self.identity = identity
        self.world = world  # ADR 0011: the operator's upcoming dated events
        # ``system_prompt`` overrides persona when explicitly set; otherwise the
        # persona stack composes the system block. ``learned_traits`` is a
        # mutable list shared with the operator-side approval handler — when a
        # proposal is approved, the new trait is appended here and takes
        # effect on the next ``build()`` without restarting the agent.
        self.system_prompt = system_prompt
        self.learned_traits = learned_traits if learned_traits is not None else []
        self.use_persona = use_persona
        self.max_turns = max_turns
        self.tz = tz  # operator's time zone for time-of-day cues; None = local

    def _system_block(self, session: Session) -> str:
        if not self.use_persona and self.system_prompt:
            return self.system_prompt
        prior = render_prior(self.learned_traits)
        tone = classify_tone(session.messages, tz=self.tz)
        hint = tone_hint(tone)
        return f"{prior}\n\n{hint}" if hint else prior

    async def build(self, session: Session) -> list[Message]:
        messages: list[Message] = []
        block = self._system_block(session)
        if block:
            messages.append(Message(role=Role.SYSTEM, content=block))

        last_user = next(
            (m for m in reversed(session.messages) if m.role == Role.USER), None
        )
        operator_private = False
        if last_user and self.identity is not None:
            speaker = attribute(self.identity, session, last_user)
            operator_private = not session.shared and is_operator(self.identity, speaker.entity)
            messages.append(
                Message(
                    role=Role.SYSTEM,
                    content=speaker_block(
                        self.identity, speaker, last_user.content, shared=session.shared
                    ),
                )
            )
            if session.shared:
                facts = []
            else:
                subjects = recall_subjects(self.identity, speaker.entity)
                facts = await self.memory.search(last_user.content, k=5, subjects=subjects)
        else:
            # No identity graph means no way to tell whose facts are whose, so
            # recall nothing rather than hand anyone every stored fact.
            facts = []
        if facts:
            recalled = "; ".join(f.value for f in facts)
            messages.append(Message(role=Role.SYSTEM, content=f"Relevant memory: {recalled}"))
        if self.world is not None and last_user is not None and operator_private:
            # The operator, in private: note any dates they state, then list
            # what is coming up. Re-noting on a later tool round is a no-op.
            self.world.observe(last_user)
            for dated in (self.world.block(last_user), self.world.feed_block(last_user)):
                if dated:
                    messages.append(Message(role=Role.SYSTEM, content=dated))

        messages.extend(session.recent(self.max_turns))
        return messages
