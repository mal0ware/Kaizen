"""SQLite memory store — user facts survive a restart with no database server.

The default install has no Postgres, so facts used to live only in process
memory and were lost on restart while traits and proposals (JSON files in
``state_dir``) were kept. This store keeps facts in ``state_dir/memory.sqlite``
using the standard library only.

Recall is the same token-overlap ranking as :class:`InMemoryStore` (no vectors):
overlap first, then the most recently seen fact, then the newest row. A fact
already stored is not duplicated; storing it again refreshes ``last_seen`` and
keeps the higher confidence. Calls run in a worker thread so the event loop is
never blocked on disk.
"""
from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Collection, Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from kaizen.memory.base import Fact, _now

_SCHEMA = """
CREATE TABLE IF NOT EXISTS facts (
    id          INTEGER PRIMARY KEY,
    subject     TEXT NOT NULL,
    attribute   TEXT NOT NULL,
    value       TEXT NOT NULL,
    confidence  REAL NOT NULL,
    source      TEXT NOT NULL,
    first_seen  TEXT NOT NULL,
    last_seen   TEXT NOT NULL,
    UNIQUE (subject, attribute, value)
);
"""


_MAX_TERMS = 64


class SQLiteMemoryStore:
    name = "sqlite"

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.executescript(_SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """A fresh connection per call (cheap for SQLite, and safe across the
        worker threads asyncio.to_thread uses), committed and then closed so
        no handle keeps the file locked on Windows."""
        db = sqlite3.connect(self.path, timeout=10)
        # SQLite's lower() folds ASCII only; use Python's so "École" matches "école"
        # the same way it does in the in-memory store.
        db.create_function("pylower", 1, lambda v: v.lower() if isinstance(v, str) else v,
                           deterministic=True)
        try:
            with db:
                yield db
        finally:
            db.close()

    # ------------------------------------------------------------------ writes

    def _add(self, fact: Fact) -> None:
        with self._connect() as db:
            db.execute(
                """
                INSERT INTO facts (subject, attribute, value, confidence, source, first_seen, last_seen)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (subject, attribute, value) DO UPDATE SET
                    last_seen = excluded.last_seen,
                    confidence = MAX(confidence, excluded.confidence)
                """,
                (fact.subject, fact.attribute, fact.value, fact.confidence, fact.source,
                 fact.first_seen.isoformat(), fact.last_seen.isoformat()),
            )

    async def add_fact(self, fact: Fact) -> None:
        await asyncio.to_thread(self._add, fact)

    def _touch(self, subject: str, attribute: str, value: str) -> None:
        with self._connect() as db:
            db.execute(
                "UPDATE facts SET last_seen = ? WHERE subject = ? AND attribute = ? AND value = ?",
                (_now().isoformat(), subject, attribute, value),
            )

    async def touch(self, subject: str, attribute: str, value: str) -> None:
        """Mark a fact as seen again now (see InMemoryStore.touch)."""
        await asyncio.to_thread(self._touch, subject, attribute, value)

    # ------------------------------------------------------------------- reads

    def _search(self, query: str, k: int, subjects: Collection[str] | None = None) -> list[Fact]:
        terms = list(dict.fromkeys(t for t in query.lower().split() if t))
        if not terms:
            return []
        allowed = set(subjects) if subjects is not None else None
        if allowed is not None and not allowed:
            return []
        cols = "SELECT id, subject, attribute, value, confidence, source, first_seen, last_seen FROM facts"
        with self._connect() as db:
            if len(terms) <= _MAX_TERMS:
                # One SQL clause per term narrows the rows read from disk.
                hay = "pylower(subject || ' ' || attribute || ' ' || value)"
                where = " OR ".join(f"instr({hay}, ?) > 0" for _ in terms)
                rows = db.execute(f"{cols} WHERE {where}", terms).fetchall()
            else:
                # SQLite refuses an expression tree deeper than 1000, so a long
                # pasted message would crash the turn: score every row instead.
                rows = db.execute(cols).fetchall()
        scored: list[tuple[int, datetime, int, Fact]] = []
        for row_id, subject, attribute, value, confidence, source, first, last in rows:
            if allowed is not None and subject not in allowed:
                continue
            haystack = f"{subject} {attribute} {value}".lower()
            score = sum(1 for term in terms if term in haystack)
            if not score:
                continue
            fact = Fact(subject=subject, attribute=attribute, value=value, confidence=confidence,
                        source=source, first_seen=datetime.fromisoformat(first),
                        last_seen=datetime.fromisoformat(last))
            scored.append((score, fact.last_seen, row_id, fact))
        scored.sort(key=lambda row: (row[0], row[1], row[2]), reverse=True)
        return [row[3] for row in scored[:k]]

    async def search(
        self, query: str, k: int = 5, subjects: Collection[str] | None = None
    ) -> list[Fact]:
        return await asyncio.to_thread(self._search, query, k, subjects)

    def all_facts(self) -> list[Fact]:
        """Every stored fact, oldest row first (for evals and inspection)."""
        with self._connect() as db:
            rows = db.execute(
                "SELECT subject, attribute, value, confidence, source, first_seen, last_seen "
                "FROM facts ORDER BY id"
            ).fetchall()
        return [Fact(subject=s, attribute=a, value=v, confidence=c, source=src,
                     first_seen=datetime.fromisoformat(f), last_seen=datetime.fromisoformat(last))
                for s, a, v, c, src, f, last in rows]

    def count(self) -> int:
        with self._connect() as db:
            return int(db.execute("SELECT COUNT(*) FROM facts").fetchone()[0])
