"""Shared session store for the headless core.

Sessions live in memory (the working set) and snapshot to the
:class:`~kaizen.state.base.StateStore` after every mutation, so a daemon
restart picks the conversations back up. Every surface that talks to the
service shares this one store — that is the "one mind" property.

Surfaces can open a session by id (``create``) or attach by who is talking
(``attach``). Attaching resolves a conversation key from the owner mapping:

- the owner, in a private place (the terminal, the local web client, a Discord
  DM), always gets the one ``"owner"`` conversation, so it follows them
  between surfaces;
- anyone else in a private place gets their own ``<surface>:user:<id>``;
- a shared place (a Discord server channel) gets ``<surface>:channel:<id>``,
  owner included, so terminal history never shows up in a public channel.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass

from kaizen.config import Settings
from kaizen.core.models import Session
from kaizen.state.base import StateStore

OWNER_KEY = "owner"


@dataclass(frozen=True, slots=True)
class Owners:
    """Which (surface, author) pairs are the owner. Config-driven."""

    discord_ids: frozenset[str] = frozenset()
    terminal: bool = True

    @classmethod
    def from_settings(cls, settings: Settings) -> Owners:
        ids = frozenset(
            part.strip() for part in settings.owner_discord_ids.split(",") if part.strip()
        )
        return cls(discord_ids=ids, terminal=settings.terminal_is_owner)

    def is_owner(self, surface: str, author_id: str | None) -> bool:
        if surface in ("cli", "web"):
            # The web client is served to this machine only, like the terminal.
            return self.terminal
        if surface == "discord":
            return author_id is not None and author_id in self.discord_ids
        return False


def conversation_key(
    owners: Owners,
    surface: str,
    author_id: str | None,
    channel_id: str | None = None,
    private: bool = True,
) -> str:
    """The conversation a turn belongs to. Raises ``ValueError`` when the id
    the rule needs is missing."""
    if not private:
        if not channel_id:
            raise ValueError("a shared channel needs channel_id")
        return f"{surface}:channel:{channel_id}"
    if owners.is_owner(surface, author_id):
        return OWNER_KEY
    if not author_id:
        raise ValueError("a private conversation needs author_id")
    return f"{surface}:user:{author_id}"


def describe_surfaces(surfaces: list[str]) -> str:
    """One line for ``/where`` and ``!where``."""
    if not surfaces:
        return "no turns in this conversation yet"
    return "this conversation has been on: " + ", ".join(surfaces)


class SessionStore:
    def __init__(self, state: StateStore) -> None:
        self._state = state
        self._sessions: dict[str, Session] = {s.id: s for s in state.load_sessions()}
        self._by_key: dict[str, str] = {
            s.key: s.id for s in self._sessions.values() if s.key is not None
        }
        # Turn-serialization locks. Keyed by (session, event loop) because
        # asyncio primitives bind to the loop that first awaits them and the
        # test client runs each request on a fresh loop; under uvicorn there
        # is exactly one loop, so this behaves as one lock per session.
        self._locks: dict[tuple[str, int], asyncio.Lock] = {}

    def create(
        self, surface: str = "api", key: str | None = None, shared: bool = False
    ) -> Session:
        session = Session(surface=surface, key=key, shared=shared)
        self._sessions[session.id] = session
        if key is not None:
            self._by_key[key] = session.id
        self.snapshot()
        return session

    def attach(self, key: str, surface: str, shared: bool = False) -> Session:
        """The session for ``key``, created on first use. ``shared`` marks a
        place other people read (a server channel)."""
        session_id = self._by_key.get(key)
        if session_id is not None and session_id in self._sessions:
            return self._sessions[session_id]
        return self.create(surface=surface, key=key, shared=shared)

    def get(self, session_id: str) -> Session | None:
        return self._sessions.get(session_id)

    def list(self) -> list[Session]:
        return list(self._sessions.values())

    def lock(self, session_id: str) -> asyncio.Lock:
        key = (session_id, id(asyncio.get_running_loop()))
        lock = self._locks.get(key)
        if lock is None:
            lock = self._locks[key] = asyncio.Lock()
        return lock

    def snapshot(self) -> None:
        self._state.save_sessions(list(self._sessions.values()))
