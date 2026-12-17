"""World awareness and proactive initiation (ADR 0011).

- :mod:`kaizen.world.feed`: feed items from RSS/Atom files on disk; an HTTP
  source exists only as a refusing placeholder behind an explicit opt-in.
- :mod:`kaizen.world.relevance`: deterministic scoring against the watchlist
  and the operator's own facts (an optional local-model blend, off by default).
- :mod:`kaizen.world.temporal`: dated events from the operator's messages and
  from relevant items; ``upcoming(n_days)``.
- :mod:`kaizen.world.initiation`: the high-bar, rate-limited policy and the
  queue of proposed proactive messages. Nothing is sent.
- :mod:`kaizen.world.watcher`: one pass over all of it, plus the context
  engine's "Coming up" block.

Everything is off unless ``KAIZEN_WORLD_ENABLED`` is set. :func:`build_world`
wires it from settings; the daemon's scheduler runs the pass.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from kaizen.config import Settings
from kaizen.identity.store import IdentityGraph
from kaizen.memory.base import MemoryStore
from kaizen.persona.tone import resolve_timezone
from kaizen.providers.base import Provider
from kaizen.world.feed import FeedSource, FileFeedSource
from kaizen.world.initiation import (
    InitiationConfig,
    InitiationPolicy,
    ProactiveQueue,
    parse_quiet_hours,
)
from kaizen.world.relevance import ModelRelevance, parse_watchlist
from kaizen.world.temporal import TemporalStore
from kaizen.world.watcher import WorldContext, WorldWatcher

__all__ = ["World", "build_world"]


@dataclass(slots=True)
class World:
    watcher: WorldWatcher
    context: WorldContext
    temporal: TemporalStore
    queue: ProactiveQueue


def world_dir(settings: Settings) -> Path | None:
    """``<state_dir>/world``, or None (keep everything in memory) when state_dir is empty."""
    if not settings.state_dir:
        return None
    return Path(settings.state_dir).expanduser() / "world"


def build_world(
    settings: Settings,
    identity: IdentityGraph | None,
    memory: MemoryStore | None,
    local: Provider | None = None,
) -> World:
    """Wire the world pieces from settings. Reads files only; never the network."""
    tz = resolve_timezone(settings.timezone)
    folder = world_dir(settings)
    temporal = TemporalStore(folder / "events.json" if folder else None)
    queue = ProactiveQueue(folder / "proactive.json" if folder else None)
    policy = InitiationPolicy(
        InitiationConfig(
            bar=settings.world_initiation_bar,
            max_per_day=settings.world_max_per_day,
            min_gap_minutes=settings.world_min_gap_minutes,
            quiet_hours=parse_quiet_hours(settings.world_quiet_hours),
        ),
        tz=tz,
    )
    sources: list[FeedSource] = []
    if settings.world_feed_dir:
        sources.append(FileFeedSource(settings.world_feed_dir))
    model = (ModelRelevance(local)
             if settings.world_model_relevance and local is not None else None)
    watcher = WorldWatcher(
        sources, temporal, queue, policy,
        watchlist=parse_watchlist(settings.world_watchlist),
        identity=identity, memory=memory, model=model, tz=tz,
        lead_days=settings.world_event_lead_days,
    )
    context = WorldContext(temporal, tz=tz, window_days=settings.world_context_days)
    return World(watcher=watcher, context=context, temporal=temporal, queue=queue)
