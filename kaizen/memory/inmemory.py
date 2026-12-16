"""In-memory store for dev/test — no external infra.

Naive token-overlap scoring stands in for semantic (pgvector) recall (ADR 0002).
The Postgres + pgvector store will implement the same MemoryStore interface.
"""
from __future__ import annotations

from collections.abc import Collection

from kaizen.memory.base import Fact, _now


class InMemoryStore:
    name = "in-memory"

    def __init__(self) -> None:
        self._facts: list[Fact] = []

    async def add_fact(self, fact: Fact) -> None:
        self._facts.append(fact)

    def all_facts(self) -> list[Fact]:
        """Every stored fact (for evals and inspection)."""
        return list(self._facts)

    async def touch(self, subject: str, attribute: str, value: str) -> None:
        """Mark a fact as seen again now, so a restated value outranks one it
        had been replaced by (recall breaks ties by recency)."""
        now = _now()
        for fact in self._facts:
            if (fact.subject, fact.attribute, fact.value) == (subject, attribute, value):
                fact.last_seen = now

    async def search(
        self, query: str, k: int = 5, subjects: Collection[str] | None = None
    ) -> list[Fact]:
        terms = [t for t in query.lower().split() if t]
        allowed = set(subjects) if subjects is not None else None
        scored: list[tuple[int, Fact, int]] = []
        for order, fact in enumerate(self._facts):
            if allowed is not None and fact.subject not in allowed:
                continue
            haystack = f"{fact.subject} {fact.attribute} {fact.value}".lower()
            score = sum(1 for term in terms if term in haystack)
            if score:
                scored.append((score, fact, order))
        # Higher overlap first; on a tie the most recently seen fact wins, so a
        # changed fact ("my colour is green now") outranks the old one. This is
        # a recency tie-break, not real contradiction resolution.
        # Insertion order breaks exact timestamp ties (coarse clocks).
        scored.sort(key=lambda row: (row[0], row[1].last_seen, row[2]), reverse=True)
        return [fact for _, fact, _ in scored[:k]]
