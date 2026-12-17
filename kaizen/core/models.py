"""Core domain models: messages, tool calls, and sessions.

Plain dataclasses (no heavy deps) so the core imports cleanly anywhere.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _uid() -> str:
    return uuid.uuid4().hex


class Role(str, Enum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


@dataclass(slots=True)
class ToolCall:
    name: str
    arguments: dict = field(default_factory=dict)
    id: str = field(default_factory=_uid)  # ties a tool result back to its request


@dataclass(slots=True)
class Message:
    role: Role
    content: str = ""
    author_id: str | None = None  # stable platform id (e.g., Discord snowflake)
    name: str | None = None  # display name, or tool name for TOOL messages
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None  # on a TOOL message: which ToolCall it answers
    created_at: datetime = field(default_factory=_now)
    # Surface that sent it ("cli", "discord", ...), when it differs from the
    # session's: a shared owner conversation takes turns from several surfaces.
    surface: str | None = None
    # On an assistant reply: what kaizen.core.factcheck found (a plain dict).
    fact_check: dict | None = None


@dataclass(slots=True)
class Session:
    """A conversation owned by the core. Surfaces attach to it; it outlives them.

    ``surface`` is the surface that opened it. ``key`` names a conversation
    that surfaces look up instead of creating (the owner's is ``"owner"``);
    ``None`` for sessions opened directly by id. ``surfaces`` lists every
    surface that has sent a turn into it, in first-seen order. ``shared`` marks
    a place other people can read (a Discord server channel): nothing private
    about anyone is recalled into it.
    """

    id: str = field(default_factory=_uid)
    surface: str = "cli"
    messages: list[Message] = field(default_factory=list)
    created_at: datetime = field(default_factory=_now)
    key: str | None = None
    surfaces: list[str] = field(default_factory=list)
    shared: bool = False

    def add(self, message: Message) -> Message:
        self.messages.append(message)
        return message

    def touch(self, surface: str) -> None:
        """Record that ``surface`` sent a turn into this conversation."""
        if surface and surface not in self.surfaces:
            self.surfaces.append(surface)

    def recent(self, n: int = 20) -> list[Message]:
        return self.messages[-n:]
