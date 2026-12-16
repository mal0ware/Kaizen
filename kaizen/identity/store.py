"""The identity graph: entities, accounts, beliefs, and the links between them.

Resolution here is deterministic: an account is found by its exact
``(platform, platform_id)``, and a new one gets a new entity of its own. Display
names are stored on accounts and never used to find or merge entities, so two
people called the same thing stay two entities (ADR 0003).

Every link is confidence-scored and reversible:

- :meth:`IdentityGraph.link` / :meth:`IdentityGraph.unlink` re-point one account.
- :meth:`IdentityGraph.merge` / :meth:`IdentityGraph.unmerge` join two entities.
  A merge only sets ``merged_into`` on the absorbed entity; accounts and facts
  stay where they were, so an unmerge restores the exact previous state.

Each change is appended to :attr:`IdentityGraph.events` and handed to the
optional ``saver`` so the graph survives a restart (see
:meth:`kaizen.state.base.StateStore.save_identity`). Style-embedding and
cue-based resolution (the background job in ADR 0003) is not built; merges are
explicit calls.
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from kaizen.identity.models import Account, Belief, Entity, LinkEvent

Saver = Callable[["IdentityGraph"], None]

# The event log keeps the newest MAX_EVENTS changes. Older ones are dropped,
# except the latest deliberate change (a link, unlink, merge or unmerge, not a
# "first seen") to each account and entity: startup reads those to undo owner
# links, so the reason for every current link stays on record.
MAX_EVENTS = 1000
FIRST_SEEN = "first seen"


class IdentityGraph:
    def __init__(self, saver: Saver | None = None) -> None:
        self.entities: dict[str, Entity] = {}
        self.accounts: dict[str, Account] = {}
        self.beliefs: list[Belief] = []
        self.events: list[LinkEvent] = []
        self.saver = saver

    def _trim_events(self) -> None:
        if len(self.events) <= MAX_EVENTS:
            return
        latest = {ev.subject_id: i for i, ev in enumerate(self.events)}
        latest = {s: i for s, i in latest.items() if self.events[i].reason != FIRST_SEEN}
        cutoff = len(self.events) - MAX_EVENTS
        keep = set(latest.values())
        self.events = [ev for i, ev in enumerate(self.events) if i >= cutoff or i in keep]

    def _changed(self) -> None:
        self._trim_events()
        if self.saver is not None:
            self.saver(self)

    # ------------------------------------------------------------------ nodes

    def add_entity(self, entity: Entity) -> Entity:
        self.entities[entity.id] = entity
        self._changed()
        return entity

    def add_account(self, account: Account) -> Account:
        self.accounts[account.id] = account
        self._changed()
        return account

    def find_account(self, platform: str, platform_id: str) -> Account | None:
        for account in self.accounts.values():
            if account.platform == platform and account.platform_id == platform_id:
                return account
        return None

    def observe(self, platform: str, platform_id: str, handle: str | None = None) -> Account:
        """The account behind an incoming message, created on first sight.

        A new account gets a new entity, linked with confidence 1.0: the
        platform id is the account's own key. A changed display name updates
        the account's handle and nothing else.
        """
        account = self.find_account(platform, platform_id)
        if account is None:
            entity = Entity(display_name=handle or None)
            self.entities[entity.id] = entity
            account = Account(
                platform=platform,
                handle=handle or "",
                platform_id=platform_id,
                entity_id=entity.id,
                link_confidence=1.0,
            )
            self.accounts[account.id] = account
            self.events.append(LinkEvent("link", account.id, None, entity.id, 1.0, FIRST_SEEN))
            self._changed()
        elif handle and handle != account.handle:
            account.handle = handle
            self._changed()
        return account

    # ------------------------------------------------------------------ resolution

    def canonical(self, entity_id: str) -> Entity:
        """The entity at the end of ``entity_id``'s merge chain."""
        entity = self.entities[entity_id]
        seen = {entity.id}
        while entity.merged_into and entity.merged_into in self.entities:
            nxt = self.entities[entity.merged_into]
            if nxt.id in seen:  # a cycle would be a bug; stop rather than spin
                break
            seen.add(nxt.id)
            entity = nxt
        return entity

    def members(self, entity_id: str) -> list[Entity]:
        """Every entity merged into the same canonical entity (itself included)."""
        root = self.canonical(entity_id).id
        return [e for e in self.entities.values() if self.canonical(e.id).id == root]

    def subject_keys(self, entity_id: str) -> list[str]:
        """Memory-store subjects whose facts belong to this entity."""
        return [e.subject_key for e in self.members(entity_id)]

    def accounts_of(self, entity_id: str) -> list[Account]:
        ids = {e.id for e in self.members(entity_id)}
        return [a for a in self.accounts.values() if a.entity_id in ids]

    def entity_of(self, account: Account) -> Entity | None:
        if account.entity_id is None or account.entity_id not in self.entities:
            return None
        return self.canonical(account.entity_id)

    def resolve(self, platform: str, platform_id: str) -> Entity | None:
        """Find the entity behind an observed account (exact id match)."""
        account = self.find_account(platform, platform_id)
        return self.entity_of(account) if account is not None else None

    def people(self) -> list[Entity]:
        """Canonical entities that have at least one account (present people)."""
        roots = {self.canonical(a.entity_id).id for a in self.accounts.values()
                 if a.entity_id in self.entities}
        return [self.entities[i] for i in roots]

    # ------------------------------------------------------------------ links

    def link(
        self, account: Account, entity: Entity, confidence: float = 1.0, reason: str = ""
    ) -> None:
        """Point ``account`` at ``entity``. Undo with another link or :meth:`unlink`."""
        self.entities.setdefault(entity.id, entity)
        self.accounts.setdefault(account.id, account)
        previous = account.entity_id
        account.entity_id = entity.id
        account.link_confidence = confidence
        self.events.append(LinkEvent("link", account.id, previous, entity.id, confidence, reason))
        self._changed()

    def unlink(self, account: Account, reason: str = "") -> Entity:
        """Detach ``account`` from its entity and give it a fresh entity of its own.

        Facts stay with the entity they were learned for; linking the account
        back restores the previous state.
        """
        previous = account.entity_id
        fresh = Entity(display_name=account.handle or None)
        self.entities[fresh.id] = fresh
        account.entity_id = fresh.id
        account.link_confidence = 1.0
        self.events.append(LinkEvent("unlink", account.id, previous, fresh.id, 1.0, reason))
        self._changed()
        return fresh

    def merge(self, keep: Entity, absorb: Entity, confidence: float, reason: str = "") -> None:
        """Treat ``absorb`` as the same person as ``keep``.

        Nothing moves: ``absorb``'s canonical entity records ``merged_into`` and
        the confidence, so :meth:`unmerge` reverses it exactly.
        """
        if not 0.0 < confidence <= 1.0:
            raise ValueError("merge confidence must be in (0, 1]")
        root_keep = self.canonical(keep.id)
        root_absorb = self.canonical(absorb.id)
        if root_keep.id == root_absorb.id:
            raise ValueError("entities are already the same")
        root_absorb.merged_into = root_keep.id
        root_absorb.merge_confidence = confidence
        self.events.append(
            LinkEvent("merge", root_absorb.id, None, root_keep.id, confidence, reason)
        )
        self._changed()

    def unmerge(self, entity: Entity, reason: str = "") -> None:
        """Undo the merge that made ``entity`` part of another entity."""
        if entity.merged_into is None:
            raise ValueError("entity is not merged")
        previous = entity.merged_into
        entity.merged_into = None
        entity.merge_confidence = 0.0
        self.events.append(LinkEvent("unmerge", entity.id, previous, None, 0.0, reason))
        self._changed()

    # ------------------------------------------------------------------ absent people

    def mention(self, observer: Entity, name: str) -> Entity:
        """The absent entity ``observer`` means by ``name``, created on first mention.

        A name only finds an entity among those this observer introduced. It is
        never matched against accounts or other observers' mentions: two people
        talking about "user_c" may mean two different people.
        """
        wanted = name.strip().casefold()
        observers = {e.id for e in self.members(observer.id)}
        for entity in self.entities.values():
            if (
                entity.mentioned_by in observers
                and (entity.display_name or "").casefold() == wanted
            ):
                return self.canonical(entity.id)
        entity = Entity(display_name=name.strip(), mentioned_by=observer.id)
        self.entities[entity.id] = entity
        self._changed()
        return entity

    def mentions_by(self, observer: Entity) -> list[Entity]:
        observers = {e.id for e in self.members(observer.id)}
        return [e for e in self.entities.values() if e.mentioned_by in observers]

    # ------------------------------------------------------------------ facts and beliefs

    def record_fact(self, entity: Entity, attribute: str, value: str) -> None:
        """An objective, Kaizen-observed fact about ``entity`` (its profile)."""
        if entity.facts.get(attribute) == value:
            return
        entity.facts.pop(attribute, None)  # re-insert so the newest is last
        entity.facts[attribute] = value
        self._changed()

    def profile(self, entity_id: str) -> dict[str, str]:
        """Facts across the entity and everything merged into it."""
        out: dict[str, str] = {}
        for member in self.members(entity_id):
            out.update(member.facts)
        return out

    def record_belief(self, belief: Belief) -> Belief:
        for existing in self.beliefs:
            if (
                existing.observer_entity_id == belief.observer_entity_id
                and existing.subject_entity_id == belief.subject_entity_id
                and existing.statement == belief.statement
            ):
                return existing
        self.beliefs.append(belief)
        self._changed()
        return belief

    def reputation(self, subject_entity_id: str) -> list[Belief]:
        """All observers' beliefs about a subject: the aggregate reputation,
        kept separate from the subject entity's objective facts."""
        ids = {e.id for e in self.members(subject_entity_id)} if (
            subject_entity_id in self.entities
        ) else {subject_entity_id}
        return [b for b in self.beliefs if b.subject_entity_id in ids]

    def beliefs_of(self, observer: Entity, subject: Entity) -> list[Belief]:
        """What one observer has said about one subject."""
        observers = {e.id for e in self.members(observer.id)}
        subjects = {e.id for e in self.members(subject.id)}
        return [
            b for b in self.beliefs
            if b.observer_entity_id in observers and b.subject_entity_id in subjects
        ]

    # ------------------------------------------------------------------ persistence

    def to_dict(self) -> dict[str, Any]:
        return {
            "entities": [
                {
                    "id": e.id,
                    "display_name": e.display_name,
                    "facts": dict(e.facts),
                    "merged_into": e.merged_into,
                    "merge_confidence": e.merge_confidence,
                    "mentioned_by": e.mentioned_by,
                }
                for e in self.entities.values()
            ],
            "accounts": [
                {
                    "id": a.id,
                    "platform": a.platform,
                    "handle": a.handle,
                    "platform_id": a.platform_id,
                    "entity_id": a.entity_id,
                    "link_confidence": a.link_confidence,
                }
                for a in self.accounts.values()
            ],
            "beliefs": [
                {
                    "observer_entity_id": b.observer_entity_id,
                    "subject_entity_id": b.subject_entity_id,
                    "statement": b.statement,
                    "confidence": b.confidence,
                }
                for b in self.beliefs
            ],
            "events": [
                {
                    "action": ev.action,
                    "subject_id": ev.subject_id,
                    "from_id": ev.from_id,
                    "to_id": ev.to_id,
                    "confidence": ev.confidence,
                    "reason": ev.reason,
                    "at": ev.at.isoformat(),
                }
                for ev in self.events
            ],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any], saver: Saver | None = None) -> IdentityGraph:
        graph = cls()
        for d in data.get("entities", []):
            entity = Entity(
                id=d["id"],
                display_name=d.get("display_name"),
                facts=dict(d.get("facts", {})),
                merged_into=d.get("merged_into"),
                merge_confidence=float(d.get("merge_confidence", 0.0)),
                mentioned_by=d.get("mentioned_by"),
            )
            graph.entities[entity.id] = entity
        for d in data.get("accounts", []):
            account = Account(
                id=d["id"],
                platform=d.get("platform", ""),
                handle=d.get("handle", ""),
                platform_id=d.get("platform_id"),
                entity_id=d.get("entity_id"),
                link_confidence=float(d.get("link_confidence", 0.0)),
            )
            graph.accounts[account.id] = account
        graph.beliefs = [
            Belief(
                observer_entity_id=d["observer_entity_id"],
                subject_entity_id=d["subject_entity_id"],
                statement=d["statement"],
                confidence=float(d.get("confidence", 0.5)),
            )
            for d in data.get("beliefs", [])
        ]
        graph.events = [
            LinkEvent(
                action=d["action"],
                subject_id=d["subject_id"],
                from_id=d.get("from_id"),
                to_id=d.get("to_id"),
                confidence=float(d.get("confidence", 0.0)),
                reason=d.get("reason", ""),
                at=datetime.fromisoformat(d["at"]),
            )
            for d in data.get("events", [])
        ]
        graph.saver = saver  # set last so loading does not trigger saves
        return graph
