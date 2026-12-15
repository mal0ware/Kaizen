"""Shared test setup.

Force the in-memory state store and keyword routing for every test: the runtime default is the
file-backed store under ``~/.kaizen/state``, and tests must never touch the
operator's real state directory. Tests that exercise the file store pass an
explicit ``tmp_path``-based Settings instead.
"""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _in_memory_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KAIZEN_STATE_DIR", "")
    # Keyword routing in tests: deterministic whether or not fastembed is installed.
    monkeypatch.setenv("KAIZEN_ROUTER_CLASSIFIER", "false")
