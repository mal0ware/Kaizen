import json
import re

import pytest

from kaizen.bootstrap import load_identity
from kaizen.core.context import ContextEngine
from kaizen.core.models import Message, Role, Session
from kaizen.identity.attribution import (
    SPEAKER_BLOCK_PREFIX,
    account_key,
    attribute,
    link_owner_accounts,
    recall_subjects,
)
from kaizen.identity.models import Account, Belief, Entity
from kaizen.identity.store import IdentityGraph
from kaizen.memory.base import Fact
from kaizen.memory.inmemory import InMemoryStore
from kaizen.memory.scribe import Scribe
from kaizen.memory.sqlite import SQLiteMemoryStore
from kaizen.providers.base import CompletionRequest, CompletionResponse, Tier
from kaizen.state import FileStateStore, InMemoryStateStore
from kaizen.state.serde import session_from_dict, session_to_dict


def test_multiple_accounts_resolve_to_one_entity():
    g = IdentityGraph()
    mal = g.add_entity(Entity(display_name="Mal"))
    a1 = g.add_account(Account(platform="discord", handle="Stroker Ace", platform_id="111"))
    a2 = g.add_account(Account(platform="discord", handle="not_mal", platform_id="222"))
    g.link(a1, mal)
    g.link(a2, mal)
    assert g.resolve("discord", "111") is mal
    assert g.resolve("discord", "222") is mal


def test_reputation_is_separate_from_entity_facts():
    g = IdentityGraph()
    subject = g.add_entity(Entity(display_name="Riley", facts={"field": "pre-med"}))
    observer = g.add_entity(Entity(display_name="Mal"))
    g.record_belief(
        Belief(observer.id, subject.id, "thinks AI won't replace surgeons", confidence=0.8)
    )
    reps = g.reputation(subject.id)
    # the belief lives on the edge, not on the subject's objective facts
    assert reps and "surgeons" in reps[0].statement
    assert "field" in subject.facts and "surgeons" not in str(subject.facts)


# --- linking, merging, persistence (the store the agent now uses) -------------

def test_observe_creates_account_and_entity_once():
    g = IdentityGraph()
    a = g.observe("discord", "111", "user_a")
    again = g.observe("discord", "111", "user_a")
    assert a is again
    assert len(g.accounts) == 1 and len(g.entities) == 1
    assert a.link_confidence == 1.0
    assert g.resolve("discord", "111") is g.entities[a.entity_id]


def test_same_name_is_never_a_merge_key():
    g = IdentityGraph()
    a = g.observe("discord", "111", "user_a")
    b = g.observe("discord", "222", "user_a")
    assert a.entity_id != b.entity_id
    assert len(g.people()) == 2


def test_same_id_on_another_platform_is_another_account():
    g = IdentityGraph()
    a = g.observe("discord", "local", "user_a")
    b = g.observe("cli", "local")
    assert a.id != b.id and a.entity_id != b.entity_id


def test_name_change_updates_the_account_handle_only():
    g = IdentityGraph()
    a = g.observe("discord", "111", "user_a")
    entity_id = a.entity_id
    g.observe("discord", "111", "user_a_renamed")
    assert a.handle == "user_a_renamed"
    assert a.entity_id == entity_id and len(g.entities) == 1


def test_unlink_gives_the_account_its_own_entity_and_relink_reverses_it():
    g = IdentityGraph()
    a = g.observe("discord", "111", "user_a")
    b = g.observe("discord", "222", "user_b")
    person = g.entities[a.entity_id]
    g.link(b, person, confidence=0.7, reason="said it was their alt")
    assert g.resolve("discord", "222") is person
    assert b.link_confidence == 0.7

    fresh = g.unlink(b, reason="wrong guess")
    assert g.resolve("discord", "222") is fresh
    assert fresh is not person
    g.link(b, person, confidence=0.7)
    assert g.resolve("discord", "222") is person
    assert [e.action for e in g.events][-3:] == ["link", "unlink", "link"]


def test_merge_shares_facts_and_unmerge_restores_them_exactly():
    g = IdentityGraph()
    a = g.observe("discord", "111", "user_a")
    b = g.observe("cli", "local")
    ea, eb = g.entities[a.entity_id], g.entities[b.entity_id]
    g.record_fact(ea, "editor", "neovim")
    g.record_fact(eb, "shell", "bash")

    g.merge(ea, eb, confidence=0.9, reason="operator confirmed")
    assert g.resolve("cli", "local") is ea
    assert set(g.subject_keys(ea.id)) == {ea.subject_key, eb.subject_key}
    assert g.profile(ea.id) == {"editor": "neovim", "shell": "bash"}
    assert eb.merge_confidence == 0.9
    with pytest.raises(ValueError):
        g.merge(ea, eb, confidence=0.9)

    g.unmerge(eb)
    assert g.resolve("cli", "local") is eb
    assert g.profile(ea.id) == {"editor": "neovim"}
    assert g.profile(eb.id) == {"shell": "bash"}
    with pytest.raises(ValueError):
        g.unmerge(eb)


def test_merge_rejects_out_of_range_confidence():
    g = IdentityGraph()
    a = g.entities[g.observe("discord", "1").entity_id]
    b = g.entities[g.observe("discord", "2").entity_id]
    with pytest.raises(ValueError):
        g.merge(a, b, confidence=0.0)


def test_mentions_are_scoped_to_the_observer():
    g = IdentityGraph()
    a = g.entities[g.observe("discord", "111", "user_a").entity_id]
    b = g.entities[g.observe("discord", "222", "user_b").entity_id]
    c_by_a = g.mention(a, "user_c")
    assert g.mention(a, "USER_C") is c_by_a
    c_by_b = g.mention(b, "user_c")
    assert c_by_b is not c_by_a  # same name from two observers: two entities
    assert len(g.people()) == 2  # mentioned entities have no account


def test_graph_round_trips_through_the_file_state_store(tmp_path):
    state = FileStateStore(tmp_path)
    g = load_identity(state)
    a = g.observe("discord", "111", "user_a")
    person = g.entities[a.entity_id]
    g.record_fact(person, "editor", "neovim")
    other = g.mention(person, "user_c")
    g.record_belief(Belief(person.id, other.id, "likes: tabs"))

    again = load_identity(FileStateStore(tmp_path))
    assert again.resolve("discord", "111").id == person.id
    assert again.profile(person.id) == {"editor": "neovim"}
    assert [b.statement for b in again.reputation(other.id)] == ["likes: tabs"]
    assert json.loads((tmp_path / "identity.json").read_text(encoding="utf-8"))["accounts"]


def test_a_failed_save_does_not_raise():
    class Broken(InMemoryStateStore):
        def save_identity(self, graph):
            raise OSError("disk full")

    g = load_identity(Broken())
    g.observe("discord", "111", "user_a")  # logged, not raised


def test_legacy_user_facts_belong_to_the_operator_only():
    g = IdentityGraph()
    operator = attribute(g, Session(surface="cli"), Message(role=Role.USER, author_id="local"))
    other = attribute(g, Session(surface="discord"), Message(role=Role.USER, author_id="111"))
    assert "user" in recall_subjects(g, operator.entity)
    assert "user" not in recall_subjects(g, other.entity)


async def test_memory_search_filters_by_subject(tmp_path):
    for store in (InMemoryStore(), SQLiteMemoryStore(tmp_path / "m.sqlite")):
        await store.add_fact(Fact("entity:a", "editor", "neovim"))
        await store.add_fact(Fact("entity:b", "editor", "helix"))
        found = await store.search("editor", subjects=["entity:a"])
        assert [f.value for f in found] == ["neovim"], store.name
        assert await store.search("editor", subjects=[]) == []
        assert len(await store.search("editor")) == 2


class _SelfFacts:
    """Extractor stub: 'my X is Y' -> a fact about the speaker."""

    name = "stub"
    tier = Tier.LOCAL

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        text = request.messages[-1].content
        facts = [{"subject": "user", "attribute": k, "value": v}
                 for k, v in re.findall(r"my (\w+) is (\w+)", text)]
        return CompletionResponse(text=json.dumps(facts), model="stub")


async def test_scribe_splits_a_shared_session_by_speaker_and_context_scopes_recall():
    g = IdentityGraph()
    memory = InMemoryStore()
    scribe = Scribe(_SelfFacts(), memory, identity=g)
    session = Session(surface="discord")
    session.add(Message(role=Role.USER, content="my colour is blue", author_id="111", name="user_a"))
    session.add(Message(role=Role.ASSISTANT, content="noted"))
    session.add(Message(role=Role.USER, content="my colour is green", author_id="222", name="user_a"))
    await scribe.observe(session)

    a = g.resolve("discord", "111")
    b = g.resolve("discord", "222")
    assert a.facts == {"colour": "blue"} and b.facts == {"colour": "green"}
    assert {(f.subject, f.value) for f in memory.all_facts()} == {
        (a.subject_key, "blue"), (b.subject_key, "green"),
    }

    engine = ContextEngine(memory, use_persona=False, identity=g)
    session.add(Message(role=Role.USER, content="what is my colour", author_id="222", name="user_a"))
    built = await engine.build(session)
    system = "\n".join(m.content for m in built if m.role is Role.SYSTEM)
    assert SPEAKER_BLOCK_PREFIX in system
    assert "green" in system and "blue" not in system


def test_the_message_surface_wins_over_the_session_surface():
    owner = Session(surface="cli", key="owner")
    from_dm = Message(role=Role.USER, content="hi", author_id="999", surface="discord")
    from_terminal = Message(role=Role.USER, content="hi", author_id="local")
    assert account_key(owner, from_dm) == ("discord", "999")
    assert account_key(owner, from_terminal) == ("cli", "local")


def test_the_message_surface_survives_a_session_snapshot():
    session = Session(surface="cli", key="owner")
    session.add(Message(role=Role.USER, content="hi", author_id="999", surface="discord"))
    session.add(Message(role=Role.USER, content="old"))
    restored = session_from_dict(json.loads(json.dumps(session_to_dict(session))))
    assert [m.surface for m in restored.messages] == ["discord", None]


def test_owner_discord_ids_join_the_operator_and_come_apart_when_removed():
    g = IdentityGraph()
    stranger = g.observe("discord", "222", "someone")
    earlier = g.observe("discord", "999", "owner")  # seen before it was configured
    earlier_entity = g.entities[earlier.entity_id]
    g.record_fact(earlier_entity, "editor", "helix")  # learned while still separate

    link_owner_accounts(g, ["999", "123"])
    operator = g.resolve("cli", "local")
    assert operator is not None
    assert g.resolve("discord", "999") is operator
    assert g.resolve("discord", "123") is operator  # linked before it is ever seen
    assert g.resolve("discord", "222") is not operator
    assert earlier_entity.merge_confidence == 1.0
    # the earlier entity's facts come along instead of being stranded
    assert g.profile(operator.id)["editor"] == "helix"
    assert earlier_entity.subject_key in recall_subjects(g, operator)
    assert "user" in recall_subjects(g, g.resolve("discord", "999"))  # the operator's old facts

    events = len(g.events)
    link_owner_accounts(g, ["999", "123"])  # startup again: nothing changes
    assert len(g.events) == events

    link_owner_accounts(g, ["123"])  # 999 removed from the config: unmerged
    assert g.resolve("discord", "999") is earlier_entity
    assert earlier_entity.merged_into is None
    assert "editor" not in g.profile(operator.id)
    assert g.resolve("discord", "123") is operator
    assert g.resolve("discord", "222") is g.entities[stranger.entity_id]

    link_owner_accounts(g, [])  # owner ids cleared: 123 gets an entity of its own
    assert g.resolve("discord", "123") is not operator


def test_mentions_made_while_merged_survive_an_unmerge():
    g = IdentityGraph()
    a = g.observe("discord", "111", "user_a")
    b = g.observe("discord", "222", "user_b")
    ea, eb = g.entities[a.entity_id], g.entities[b.entity_id]
    g.merge(ea, eb, 0.9)
    speaker = attribute(g, Session(surface="discord"), Message(
        role=Role.USER, content="x", author_id="222", name="user_b"))
    assert speaker.entity is ea and speaker.own is eb

    scribe = Scribe(_SelfFacts(), InMemoryStore(), identity=g)
    import asyncio
    asyncio.run(scribe._attach(speaker, Fact("user_c", "likes", "tabs")))  # noqa: SLF001
    (c,) = [e for e in g.entities.values() if e.display_name == "user_c"]
    assert c.mentioned_by == eb.id

    g.unmerge(eb)
    assert g.mentions_by(eb) == [c]
    assert g.mentions_by(ea) == []
    assert [x.statement for x in g.beliefs_of(eb, c)] == ["likes: tabs"]
    assert g.beliefs_of(ea, c) == []


def test_shared_places_recall_nothing_private():
    async def run():
        g = IdentityGraph()
        memory = InMemoryStore()
        operator = g.entities[g.observe("cli", "local").entity_id]
        g.record_fact(operator, "bird", "heron")
        await memory.add_fact(Fact(operator.subject_key, "bird", "heron"))
        await memory.add_fact(Fact("user", "bird", "heron"))  # a legacy fact
        link_owner_accounts(g, ["999"])
        engine = ContextEngine(memory, use_persona=False, identity=g)
        out = {}
        for shared in (False, True):
            session = Session(surface="discord", shared=shared)
            session.add(Message(role=Role.USER, content="what is my bird",
                                author_id="999", name="owner"))
            built = await engine.build(session)
            out[shared] = "\n".join(m.content for m in built if m.role is Role.SYSTEM)
        return out

    import asyncio
    out = asyncio.run(run())
    # Check the speaker block's sentence, not the bare word: the terse tone
    # hint ("Match the operator's brevity") also says "operator" outside the
    # late-night hours, which made this test depend on the clock.
    assert "heron" in out[False] and "They are the operator" in out[False]
    assert "heron" not in out[True]
    # In a shared place the speaker block itself must not reveal the operator
    # link. Other system text (such as the tone hint) may use the word, so
    # check only the block.
    shared_block = next(
        line for line in out[True].splitlines() if line.startswith(SPEAKER_BLOCK_PREFIX)
    )
    assert shared_block == f"{SPEAKER_BLOCK_PREFIX} owner (discord)."
    assert "operator" not in shared_block and "linked" not in shared_block


def test_old_snapshots_of_channel_sessions_load_as_shared():
    channel = session_to_dict(Session(surface="discord", key="discord:channel:1"))
    dm = session_to_dict(Session(surface="discord", key="discord:user:2"))
    del channel["shared"], dm["shared"]
    assert session_from_dict(channel).shared is True
    assert session_from_dict(dm).shared is False


def test_a_corrupt_identity_file_is_set_aside(tmp_path, caplog):
    (tmp_path / "identity.json").write_text("{not json", encoding="utf-8")
    state = FileStateStore(tmp_path)
    graph = load_identity(state)
    assert graph.accounts == {}
    assert not (tmp_path / "identity.json").exists()
    assert list(tmp_path.glob("identity.corrupt-*.json"))
    assert "identity graph" in caplog.text
    graph.observe("cli", "local")  # and it saves a fresh one
    assert load_identity(FileStateStore(tmp_path)).find_account("cli", "local") is not None


def test_the_event_log_is_capped_but_keeps_each_latest_change():
    from kaizen.identity import store

    g = IdentityGraph()
    first = g.observe("discord", "1")
    link_owner_accounts(g, ["1"])  # a deliberate change: kept however old
    for i in range(store.MAX_EVENTS + 50):
        g.observe("discord", f"x{i}")
    assert len(g.events) <= store.MAX_EVENTS + 2
    assert any(ev.subject_id == first.entity_id and ev.action == "merge" for ev in g.events)
    link_owner_accounts(g, [])  # so it can still be undone
    assert g.resolve("discord", "1") is not g.resolve("cli", "local")


def test_build_agent_links_the_owner_discord_ids(tmp_path):
    from kaizen.bootstrap import build_agent
    from kaizen.config import Settings

    settings = Settings(
        state_dir=str(tmp_path), anthropic_api_key=None, use_claude_code_auth=False,
        use_local_model=False, database_url=None, redis_url=None,
        owner_discord_ids="999",
    )
    bundle = build_agent(settings)
    assert bundle.identity.resolve("discord", "999") is bundle.identity.resolve("cli", "local")
    off = build_agent(settings.model_copy(update={"terminal_is_owner": False}))
    assert off.identity.resolve("discord", "999") is not off.identity.resolve("cli", "local")


def test_old_unkeyed_discord_snapshots_load_as_shared():
    data = session_to_dict(Session(surface="discord"))
    del data["shared"]
    assert session_from_dict(data).shared is True
    data = session_to_dict(Session(surface="cli"))
    del data["shared"]
    assert session_from_dict(data).shared is False


def test_without_an_identity_graph_nothing_is_recalled():
    async def run():
        memory = InMemoryStore()
        await memory.add_fact(Fact("user", "bird", "heron"))
        engine = ContextEngine(memory, use_persona=False)
        session = Session(surface="cli")
        session.add(Message(role=Role.USER, content="what is my bird"))
        return await engine.build(session)

    import asyncio
    built = asyncio.run(run())
    assert not any("heron" in m.content for m in built if m.role is Role.SYSTEM)
