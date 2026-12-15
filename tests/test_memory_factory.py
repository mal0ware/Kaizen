from kaizen.config import Settings
from kaizen.memory.factory import build_memory
from kaizen.memory.inmemory import InMemoryStore


def test_falls_back_to_in_memory_without_database_url():
    fallback = InMemoryStore()
    assert build_memory(Settings(database_url=None), fallback) is fallback


def test_uses_sqlite_in_state_dir_without_database_url(tmp_path):
    from kaizen.memory.sqlite import SQLiteMemoryStore

    store = build_memory(Settings(database_url=None, state_dir=str(tmp_path)), InMemoryStore())
    assert isinstance(store, SQLiteMemoryStore)
    assert store.path == tmp_path / "memory.sqlite"
