"""Cross-surface sessions: the owner's conversation follows them between the
terminal and Discord DMs; everyone else keeps their own. Driven through the
real ASGI app in-process, with the same HTTP client the surfaces use."""
from __future__ import annotations

import httpx
import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from kaizen.cli.main import handle_remote_command  # noqa: E402
from kaizen.config import Settings  # noqa: E402
from kaizen.core.models import Message, Role, Session  # noqa: E402
from kaizen.service.app import create_app  # noqa: E402
from kaizen.service.client import ServiceClient  # noqa: E402
from kaizen.service.sessions import (  # noqa: E402
    OWNER_KEY,
    Owners,
    SessionStore,
    conversation_key,
    describe_surfaces,
)
from kaizen.state import FileStateStore, InMemoryStateStore  # noqa: E402
from kaizen.state.serde import session_from_dict, session_to_dict  # noqa: E402

OWNERS = Owners(discord_ids=frozenset({"user_a"}))

# The daemon listens on loopback, so it answers only to a loopback Host.
LOCAL = "http://127.0.0.1:8420"


def _client(app) -> ServiceClient:
    return ServiceClient("http://127.0.0.1:8420", transport=httpx.ASGITransport(app=app))


def _app(**settings) -> object:
    return create_app(settings=Settings(owner_discord_ids="user_a", **settings))


# --- owner mapping and keys ---------------------------------------------------


def test_owners_from_settings_parses_ids():
    owners = Owners.from_settings(Settings(owner_discord_ids=" 111, 222 ,,"))
    assert owners.discord_ids == frozenset({"111", "222"})
    assert owners.terminal is True
    assert Owners.from_settings(Settings()).discord_ids == frozenset()


def test_conversation_keys():
    assert conversation_key(OWNERS, "cli", "local") == OWNER_KEY
    assert conversation_key(OWNERS, "discord", "user_a") == OWNER_KEY
    assert conversation_key(OWNERS, "discord", "user_b") == "discord:user:user_b"
    # A shared channel is per channel, owner included.
    assert conversation_key(OWNERS, "discord", "user_a", "c1", private=False) == "discord:channel:c1"
    # The terminal can be opted out of ownership.
    not_owner = Owners(discord_ids=frozenset({"user_a"}), terminal=False)
    assert conversation_key(not_owner, "cli", "local") == "cli:user:local"


def test_conversation_key_needs_the_right_id():
    with pytest.raises(ValueError):
        conversation_key(OWNERS, "discord", None)
    with pytest.raises(ValueError):
        conversation_key(OWNERS, "discord", "user_b", None, private=False)


def test_describe_surfaces():
    assert "no turns" in describe_surfaces([])
    assert describe_surfaces(["cli", "discord"]).endswith("cli, discord")


# --- the store ------------------------------------------------------------------


def test_attach_reuses_the_session_for_a_key():
    store = SessionStore(InMemoryStateStore())
    first = store.attach(OWNER_KEY, surface="cli")
    assert store.attach(OWNER_KEY, surface="discord") is first
    assert first.surface == "cli" and first.key == OWNER_KEY
    assert store.attach("discord:user:user_b", surface="discord") is not first


def test_touch_records_each_surface_once():
    session = Session()
    for surface in ["cli", "discord", "cli"]:
        session.touch(surface)
    assert session.surfaces == ["cli", "discord"]


def test_key_and_surfaces_survive_a_restart(tmp_path):
    store = SessionStore(FileStateStore(tmp_path))
    session = store.attach(OWNER_KEY, surface="cli")
    session.touch("cli")
    session.add(Message(role=Role.USER, content="hello"))
    store.snapshot()

    reloaded = SessionStore(FileStateStore(tmp_path))
    again = reloaded.attach(OWNER_KEY, surface="discord")
    assert again.id == session.id
    assert again.surfaces == ["cli"]
    assert [m.content for m in again.messages] == ["hello"]


def test_old_snapshots_without_key_still_load():
    data = session_to_dict(Session(surface="discord"))
    del data["key"], data["surfaces"]
    restored = session_from_dict(data)
    assert restored.key is None and restored.surfaces == []


# --- the daemon API ---------------------------------------------------------------


def test_attach_endpoint_shares_the_owner_conversation():
    client = TestClient(_app(), base_url=LOCAL)
    cli = client.post("/sessions/attach", json={"surface": "cli", "author_id": "local"})
    assert cli.status_code == 200, cli.text
    dm = client.post("/sessions/attach", json={"surface": "discord", "author_id": "user_a"})
    other = client.post("/sessions/attach", json={"surface": "discord", "author_id": "user_b"})
    assert dm.json()["id"] == cli.json()["id"]
    assert cli.json()["key"] == OWNER_KEY
    assert other.json()["id"] != cli.json()["id"]


def test_attach_endpoint_rejects_missing_ids():
    client = TestClient(_app(), base_url=LOCAL)
    resp = client.post("/sessions/attach", json={"surface": "discord"})
    assert resp.status_code == 422
    resp = client.post("/sessions/attach", json={"surface": "discord", "private": False})
    assert resp.status_code == 422


async def test_terminal_then_discord_dm_share_history():
    app = _app()
    cli, bot = _client(app), _client(app)
    session = await cli.attach(surface="cli", author_id="local")
    await cli.send(session["id"], "the codeword is heron", author_id="local", surface="cli")

    pytest.importorskip("discord")
    from kaizen.surfaces.discord_bot import remote_turn, remote_where

    session_ids: dict[int, str] = {}
    await remote_turn(bot, session_ids, 900, "what was it?", "user_a", "A", private=True)
    assert session_ids[900] == session["id"]

    transcript = await cli.get_session(session["id"])
    contents = [m["content"] for m in transcript["messages"] if m["role"] == "user"]
    assert contents == ["the codeword is heron", "what was it?"]
    assert transcript["surfaces"] == ["cli", "discord"]
    assert "cli, discord" in await remote_where(bot, session_ids, 900, "user_a", True)
    out = await handle_remote_command("/where", cli, session["id"])
    assert out is not None and "cli, discord" in out

    # Someone else's DM is a separate conversation that never saw the codeword.
    await remote_turn(bot, session_ids, 901, "what was it?", "user_b", "B", private=True)
    theirs = await bot.get_session(session_ids[901])
    assert all("heron" not in m["content"] for m in theirs["messages"])
    assert "discord" in await remote_where(bot, session_ids, 901, "user_b", True)
    await cli.close()
    await bot.close()


async def test_where_without_a_session():
    client = _client(_app())
    assert await handle_remote_command("/where", client) == "(no conversation attached)\n"
    await client.close()


def test_owner_conversation_survives_daemon_restart(tmp_path):
    first = TestClient(_app(state_dir=str(tmp_path)), base_url=LOCAL)
    sid = first.post("/sessions/attach", json={"surface": "cli", "author_id": "local"}).json()["id"]
    first.post(
        f"/sessions/{sid}/messages",
        json={"content": "the codeword is heron", "surface": "cli"},
    )

    second = TestClient(_app(state_dir=str(tmp_path)), base_url=LOCAL)
    body = second.post(
        "/sessions/attach", json={"surface": "discord", "author_id": "user_a"}
    ).json()
    assert body["id"] == sid
    assert body["surfaces"] == ["cli"]
    assert any("heron" in m["content"] for m in body["messages"])


def test_message_without_surface_counts_the_session_surface():
    client = TestClient(_app(), base_url=LOCAL)
    sid = client.post("/sessions", json={"surface": "api"}).json()["id"]
    client.post(f"/sessions/{sid}/messages", json={"content": "hi"})
    assert client.get(f"/sessions/{sid}").json()["surfaces"] == ["api"]
