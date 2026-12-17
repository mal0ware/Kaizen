"""Build the one agent every surface attaches to.

Wires the core (router + memory + scribe) and the persona/learning stack
(curator + approval gate + proposal queue + skill registry + learned traits),
so it uses real providers/Postgres/ambient learning when configured and falls
back to mock + in-memory when nothing is set up — it always runs, infra or not.

Self-state (learned traits, graduated skills, active instincts, pending
proposals, and the identity graph of who Kaizen has met) rehydrates from the
:class:`~kaizen.state.base.StateStore`: the file-backed store by default, so
approvals and identities survive restarts with zero infra.

Lived in ``kaizen.cli.main`` originally; moved here so the CLI, the Discord
surface, and the headless service all share one wiring path.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from kaizen.config import Settings, load_settings
from kaizen.core.context import ContextEngine
from kaizen.core.factcheck import FactVerifier
from kaizen.core.loop import AgentLoop
from kaizen.core.models import Session
from kaizen.curator import Curator, Instinct, ProposalQueue
from kaizen.curator.trial import ProposalTrialer
from kaizen.identity.attribution import link_owner_accounts
from kaizen.identity.store import IdentityGraph
from kaizen.memory.factory import build_memory
from kaizen.memory.inmemory import InMemoryStore
from kaizen.memory.scribe import Scribe
from kaizen.providers.base import Tier
from kaizen.providers.factory import build_router
from kaizen.providers.mock import MockProvider
from kaizen.safety import ApprovalGate
from kaizen.skills import SkillRegistry, load_skills_dir
from kaizen.persona.tone import resolve_timezone
from kaizen.state import StateStore, build_state
from kaizen.tools.base import ToolRegistry
from kaizen.tools.builtin import CurrentTimeTool, EchoTool
from kaizen.world import World, build_world

log = logging.getLogger(__name__)


@dataclass(slots=True)
class AgentBundle:
    """Everything the CLI / surfaces need handles on. Built once at startup."""

    loop: AgentLoop
    session: Session
    gate: ApprovalGate
    queue: ProposalQueue
    skills: SkillRegistry
    learned_traits: list[str]
    instincts: list[Instinct]
    state: StateStore
    identity: IdentityGraph
    world: World | None = None  # ADR 0011; None unless KAIZEN_WORLD_ENABLED


def load_identity(state: StateStore) -> IdentityGraph:
    """The identity graph from the state store, saving itself back on every change.

    A failed save is logged, not raised: losing one link update must never
    break a conversation. An unreadable graph is moved aside with a warning.

    Each process holds its own copy and writes the whole graph on every
    change, so two embedded processes on one state folder (a REPL and a
    Discord bot, no daemon) do not share it: the last one to write wins. Run
    the daemon when more than one surface is in use.
    """

    def save(graph: IdentityGraph) -> None:
        try:
            state.save_identity(graph.to_dict())
        except Exception:
            log.warning("could not save the identity graph", exc_info=True)

    try:
        return IdentityGraph.from_dict(state.load_identity(), saver=save)
    except Exception:
        # A corrupt identity.json must not stop Kaizen from starting. Keep the
        # file for inspection and start with an empty graph.
        aside = state.set_aside_identity()
        log.warning(
            "could not read the identity graph; moved it to %s and started empty",
            aside or "(nowhere)", exc_info=True,
        )
        return IdentityGraph(saver=save)


def owner_discord_ids(settings: Settings) -> list[str]:
    """The owner's Discord ids, when the terminal user is the owner.

    Those accounts are the operator's, so the identity graph links them to the
    operator entity. If the terminal is not the owner there is no operator
    entity to link them to, and any earlier owner links are undone.
    """
    if not settings.terminal_is_owner:
        return []
    return [part.strip() for part in settings.owner_discord_ids.split(",") if part.strip()]


def build_agent(settings: Settings | None = None) -> AgentBundle:
    settings = settings or load_settings()

    state = build_state(settings)
    memory = build_memory(settings, InMemoryStore())
    tools = ToolRegistry()
    tools.register(CurrentTimeTool())
    tools.register(EchoTool())

    identity = load_identity(state)
    link_owner_accounts(identity, owner_discord_ids(settings))
    router = build_router(settings, MockProvider())
    scribe = (
        Scribe(router.providers[Tier.LOCAL], memory, identity=identity)
        if settings.enable_scribe
        else None
    )

    # Persona + curator wiring (ADR 0014). `learned_traits` is shared by
    # reference: when the operator approves an instinct proposal, the
    # apply-handler appends to this list (and persists it) and the next
    # prompt picks it up. Both lists rehydrate from the state store.
    learned_traits: list[str] = state.load_traits()
    instincts: list[Instinct] = state.load_instincts()
    skills = SkillRegistry()
    # Seed with the bundled example skills if present (active by default).
    try:
        examples = Path(__file__).resolve().parent / "skills" / "examples"
        for skill in load_skills_dir(examples):
            skills.register(skill)
    except Exception:
        pass
    # Then layer on previously approved (curator-graduated) skills.
    for skill in state.load_skills():
        skills.register(skill)

    gate = ApprovalGate(state=state)
    queue = ProposalQueue(gate=gate)
    curator = Curator()

    world = (
        build_world(settings, identity, memory, router.providers.get(Tier.LOCAL))
        if settings.world_enabled
        else None
    )
    context = ContextEngine(
        memory,
        learned_traits=learned_traits,
        tz=resolve_timezone(settings.timezone),
        identity=identity,
        world=world.context if world is not None else None,
    )

    trialer = (
        ProposalTrialer(router.providers[Tier.LOCAL], learned_traits)
        if settings.trial_proposals
        else None
    )
    verifier = (
        FactVerifier(
            memory, identity, claims=settings.fact_check_claims,
            provider=router.providers[Tier.LOCAL], tz=resolve_timezone(settings.timezone),
        )
        if settings.fact_check
        else None
    )
    loop = AgentLoop(
        router, context, tools,
        scribe=scribe, curator=curator, proposal_queue=queue, trialer=trialer,
        identity=identity, verifier=verifier,
    )
    return AgentBundle(
        loop=loop,
        session=Session(surface="cli"),
        gate=gate,
        queue=queue,
        skills=skills,
        learned_traits=learned_traits,
        instincts=instincts,
        state=state,
        identity=identity,
        world=world,
    )
