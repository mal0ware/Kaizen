"""SQLite memory store: facts survive a restart without Postgres (eval row
memory-after-restart, fixed 2026-12-15)."""
from __future__ import annotations

from datetime import timedelta

from kaizen.memory.base import Fact, _now
from kaizen.memory.sqlite import SQLiteMemoryStore


async def test_fact_survives_a_new_store_on_the_same_file(tmp_path):
    path = tmp_path / "memory.sqlite"
    await SQLiteMemoryStore(path).add_fact(Fact("user", "dog name", "Biscuit"))
    found = await SQLiteMemoryStore(path).search("what is my dog called")
    assert [f.value for f in found] == ["Biscuit"]


async def test_same_fact_is_stored_once_and_keeps_higher_confidence(tmp_path):
    store = SQLiteMemoryStore(tmp_path / "m.sqlite")
    await store.add_fact(Fact("user", "editor", "neovim", confidence=0.6))
    await store.add_fact(Fact("user", "editor", "neovim", confidence=0.3))
    assert store.count() == 1
    assert (await store.search("editor"))[0].confidence == 0.6


async def test_tie_goes_to_most_recently_seen(tmp_path):
    store = SQLiteMemoryStore(tmp_path / "m.sqlite")
    old = _now() - timedelta(days=1)
    await store.add_fact(Fact("user", "favourite colour", "blue", first_seen=old, last_seen=old))
    await store.add_fact(Fact("user", "favourite colour", "green"))
    assert (await store.search("favourite colour"))[0].value == "green"
    # Restating blue makes it the newest again.
    await store.touch("user", "favourite colour", "blue")
    assert (await store.search("favourite colour"))[0].value == "blue"


async def test_more_overlap_beats_recency_and_k_limits(tmp_path):
    store = SQLiteMemoryStore(tmp_path / "m.sqlite")
    await store.add_fact(Fact("user", "dog name", "Biscuit"))
    for i in range(6):
        await store.add_fact(Fact("user", "note", f"dog walk {i}"))
    found = await store.search("dog name", k=3)
    assert len(found) == 3 and found[0].value == "Biscuit"
    assert await store.search("   ") == []
    assert await store.search("zebra") == []


async def test_file_is_not_left_locked(tmp_path):
    path = tmp_path / "m.sqlite"
    store = SQLiteMemoryStore(path)
    await store.add_fact(Fact("user", "a", "b"))
    await store.search("a")
    path.unlink()  # fails on Windows if a connection is still open


async def test_long_query_does_not_crash_and_unicode_case_folds(tmp_path):
    """Review findings 2026-12-15: 999+ words overflowed SQLite's expression
    depth; lower() folded ASCII only."""
    store = SQLiteMemoryStore(tmp_path / "m.sqlite")
    await store.add_fact(Fact("user", "school", "ÉCOLE Polytechnique"))
    words = " ".join(f"word{i}" for i in range(3000))
    assert await store.search(words + " école") != []
    assert (await store.search("école"))[0].value == "ÉCOLE Polytechnique"
