"""Identity graph node/edge models.

Reputation != reality: an Entity holds objective, Kaizen-observed facts; each
observer's view of a subject lives on a Belief edge keyed by observer.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone


def _uid() -> str:
    return uuid.uuid4().hex


def _now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(slots=True)
class Entity:
    """A real person/thing. May be absent (discussed but never present).

    ``merged_into`` points at the entity this one was merged with. A merge never
    moves accounts or facts, so clearing it undoes the merge exactly.
    ``mentioned_by`` is set on an absent entity that exists because someone
    talked about it: the id of the observer whose mention created it.
    """

    id: str = field(default_factory=_uid)
    display_name: str | None = None
    facts: dict[str, str] = field(default_factory=dict)  # objective, observed
    merged_into: str | None = None
    merge_confidence: float = 0.0
    mentioned_by: str | None = None

    @property
    def subject_key(self) -> str:
        """The ``Fact.subject`` this entity's facts carry in the memory store."""
        return f"entity:{self.id}"


@dataclass(slots=True)
class Account:
    """An observed identity on some platform, linked to an Entity with confidence.

    ``handle`` is the latest display name seen on the account. Names are
    attributes of accounts, never a key for finding or merging entities.
    """

    id: str = field(default_factory=_uid)
    platform: str = "discord"
    handle: str = ""
    platform_id: str | None = None  # e.g., Discord snowflake (stable)
    entity_id: str | None = None
    link_confidence: float = 0.0


@dataclass(slots=True)
class Belief:
    """An observer's point of view about a subject entity (reputation lives here)."""

    observer_entity_id: str
    subject_entity_id: str
    statement: str
    confidence: float = 0.5


@dataclass(slots=True)
class LinkEvent:
    """One change to the graph's links, kept so every decision can be audited."""

    action: str  # "link" | "unlink" | "merge" | "unmerge"
    subject_id: str  # the account (link/unlink) or the absorbed entity (merge/unmerge)
    from_id: str | None
    to_id: str | None
    confidence: float
    reason: str = ""
    at: datetime = field(default_factory=_now)
