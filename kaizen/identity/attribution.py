"""Who said this? Attribute a message to an account and entity, and say so in the prompt.

The account key is ``(platform, platform_id)``: the platform is the surface
the message came from (its own ``surface``, else the session's: "cli",
"discord", "api", ...) and the platform id is the message's
``author_id`` (a Discord snowflake, "local" for the terminal). A message with no
author id counts as the platform's default speaker, ``"local"``.

Memory facts about a person carry their entity's subject key
(``entity:<id>``), and recall is limited to the current speaker's keys, so two
people never see each other's facts. Facts stored before entities existed carry
the subject ``"user"``; they were learned from the operator, so only the
operator's entity (the one holding the terminal's ``cli``/``local`` account)
recalls them.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from kaizen.core.models import Message, Session
from kaizen.identity.models import Account, Entity, LinkEvent
from kaizen.identity.store import IdentityGraph

DEFAULT_PLATFORM_ID = "local"
OPERATOR_ACCOUNT = ("cli", "local")
LEGACY_SUBJECT = "user"
SELF_SUBJECTS = frozenset({"user", "the user", "me", "i", "myself", "speaker"})
SPEAKER_BLOCK_PREFIX = "Who you are talking to:"
MAX_PROFILE_FACTS = 5
MAX_BELIEFS = 5
OWNER_LINK_REASON = "owner Discord id (KAIZEN_OWNER_DISCORD_IDS)"
OWNER_UNLINK_REASON = "no longer an owner Discord id"


@dataclass(slots=True)
class Speaker:
    account: Account
    own: Entity  # the entity the account links to directly (facts are written here)
    entity: Entity  # its canonical entity after merges (facts are read from here)


def account_key(session: Session, message: Message) -> tuple[str, str]:
    """The ``(platform, platform_id)`` a message came from.

    A shared owner conversation takes turns from several surfaces, so the
    message's own surface wins over the session's.
    """
    platform = message.surface or session.surface or "unknown"
    return platform, message.author_id or DEFAULT_PLATFORM_ID


def attribute(graph: IdentityGraph, session: Session, message: Message) -> Speaker:
    """Resolve a message's speaker, creating the account and entity on first sight."""
    platform, platform_id = account_key(session, message)
    account = graph.observe(platform, platform_id, message.name)
    assert account.entity_id is not None  # observe always links
    own = graph.entities[account.entity_id]
    return Speaker(account=account, own=own, entity=graph.canonical(own.id))


def _last_event(graph: IdentityGraph, subject_id: str, actions: tuple[str, ...]) -> LinkEvent | None:
    return next(
        (ev for ev in reversed(graph.events)
         if ev.subject_id == subject_id and ev.action in actions),
        None,
    )


def link_owner_accounts(graph: IdentityGraph, discord_ids: Iterable[str]) -> None:
    """Join the owner's Discord accounts to the operator's entity.

    The operator is whoever holds the terminal's ``cli``/``local`` account.
    A listed Discord id seen before gets its entity merged into the
    operator's with confidence 1.0, so the facts already learned there come
    along; one not seen yet is linked to the operator directly. Run at
    startup; it changes nothing when the graph already matches. For an id no
    longer listed, the next start undoes what was done here (an unmerge, or
    the account going back to its earlier entity or a fresh one).
    """
    wanted = {pid for pid in discord_ids if pid}
    for account in list(graph.accounts.values()):
        if account.platform != "discord" or account.platform_id in wanted:
            continue
        entity = graph.entities.get(account.entity_id or "")
        unmerged = False
        while entity is not None and entity.merged_into is not None:
            merged = _last_event(graph, entity.id, ("merge", "unmerge"))
            if merged is not None and merged.action == "merge" and (
                merged.reason == OWNER_LINK_REASON
            ):
                graph.unmerge(entity, OWNER_UNLINK_REASON)
                unmerged = True
                break
            entity = graph.entities.get(entity.merged_into)
        if unmerged:
            continue
        last = _last_event(graph, account.id, ("link", "unlink"))
        if last is None or last.action != "link" or last.reason != OWNER_LINK_REASON:
            continue
        if last.from_id is not None and last.from_id in graph.entities:
            graph.link(account, graph.entities[last.from_id], 1.0, OWNER_UNLINK_REASON)
        else:
            graph.unlink(account, OWNER_UNLINK_REASON)
    if not wanted:
        return
    operator_account = graph.observe(*OPERATOR_ACCOUNT)
    assert operator_account.entity_id is not None  # observe always links
    operator = graph.canonical(operator_account.entity_id)
    for pid in sorted(wanted):
        found = graph.find_account("discord", pid)
        if found is None or found.entity_id is None or found.entity_id not in graph.entities:
            account = found or Account(platform="discord", platform_id=pid)
            graph.link(account, operator, 1.0, OWNER_LINK_REASON)
        elif graph.canonical(found.entity_id).id != operator.id:
            graph.merge(operator, graph.entities[found.entity_id], 1.0, OWNER_LINK_REASON)


def is_operator(graph: IdentityGraph, entity: Entity) -> bool:
    return any(
        (a.platform, a.platform_id) == OPERATOR_ACCOUNT for a in graph.accounts_of(entity.id)
    )


def recall_subjects(graph: IdentityGraph, entity: Entity) -> list[str]:
    """Memory-store subjects the speaker may recall: their own facts only.

    Facts stored before entities existed carry the subject ``user`` and no
    record of who said them: the terminal and the Discord bot both stored
    theirs that way. They go to the operator only, and the context engine
    recalls nothing in shared places, so they never reach a server channel.
    Some of them may have come from other Discord users talking to the bot.
    """
    subjects = graph.subject_keys(entity.id)
    if is_operator(graph, entity):
        subjects.append(LEGACY_SUBJECT)
    return subjects


def is_self_subject(subject: str, speaker: Speaker) -> bool:
    """Whether an extracted fact's subject means the speaker themselves."""
    s = subject.strip().casefold()
    return s in SELF_SUBJECTS or (bool(speaker.account.handle)
                                  and s == speaker.account.handle.casefold())


def _name(speaker: Speaker) -> str:
    return (
        speaker.account.handle
        or speaker.entity.display_name
        or f"an unnamed {speaker.account.platform} user"
    )


def speaker_block(
    graph: IdentityGraph, speaker: Speaker, text: str, shared: bool = False
) -> str:
    """A short prompt block about the current speaker and nobody else.

    Holds their name, their platform, up to a few observed facts, and what they
    themselves have said about people they name in ``text``. Other people's
    opinions of the speaker (their reputation) are left out on purpose. In a
    ``shared`` place (a server channel) it holds the name and platform only:
    whether they run Kaizen, their linked accounts and their facts are private.
    """
    lines = [f"{SPEAKER_BLOCK_PREFIX} {_name(speaker)} ({speaker.account.platform})."]
    if shared:
        return lines[0]
    if is_operator(graph, speaker.entity):
        lines.append("They are the operator who runs you.")
    others = len(graph.accounts_of(speaker.entity.id)) - 1
    if others > 0:
        lines.append(f"Same person as {others} other linked account(s).")
    profile = list(graph.profile(speaker.entity.id).items())[-MAX_PROFILE_FACTS:]
    if profile:
        lines.append(
            "What you have observed about them: "
            + "; ".join(f"{attr}: {value}" if attr else value for attr, value in profile)
            + "."
        )
    lowered = text.casefold()
    for mentioned in graph.mentions_by(speaker.entity):
        name = mentioned.display_name or ""
        if not name or name.casefold() not in lowered:
            continue
        said = [b.statement for b in graph.beliefs_of(speaker.entity, mentioned)][-MAX_BELIEFS:]
        if said:
            lines.append(f"What they told you about {name} (their view): " + "; ".join(said) + ".")
    return "\n".join(lines)
