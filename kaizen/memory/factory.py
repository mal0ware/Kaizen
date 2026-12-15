"""Build the memory store from settings.

If DATABASE_URL is set, use the Postgres + pgvector store (with the Ollama
embedder). Otherwise, if a state directory is set, keep facts in SQLite next to
the rest of Kaizen's state, so they survive a restart with no database server.
With neither (tests), fall back to the in-memory store. Heavy deps are imported
lazily.
"""
from __future__ import annotations

from pathlib import Path

from kaizen.config import Settings
from kaizen.memory.base import MemoryStore


def build_memory(settings: Settings, fallback: MemoryStore) -> MemoryStore:
    if settings.database_url:
        from kaizen.memory.embedder import OllamaEmbedder
        from kaizen.memory.postgres import PostgresMemoryStore

        embedder = OllamaEmbedder(settings.embed_model, settings.local_model_endpoint)
        return PostgresMemoryStore(settings.database_url, embedder, settings.vector_dim)
    if settings.state_dir:
        from kaizen.memory.sqlite import SQLiteMemoryStore

        return SQLiteMemoryStore(Path(settings.state_dir).expanduser() / "memory.sqlite")
    return fallback
