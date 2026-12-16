"""Who said this? Attribute a message to an account and entity, and say so in the prompt.

The account key is ``(platform, platform_id)``: the platform is the session's
surface ("cli", "discord", "api", ...) and the platform id is the message's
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

from dataclasses import dataclass

from kaizen.core.models import Message, Session
from kaizen.identity.models import Account, Entity
from kaizen.identity.store import IdentityGraph

DEFAULT_PLATFORM_ID = "local"
OPERATOR_ACCOUNT = ("cli", "local")
LEGACY_SUBJECT = "user"
SELF_SUBJECTS = frozenset({"user", "the user", "me", "i", "myself", "speaker"})
SPEAKER_BLOCK_PREFIX = "Who you are talking to:"
MAX_PROFILE_FACTS = 5
MAX_BELIEFS = 5


@dataclass(slots=True)
class Speaker:
    account: Account
    own: Entity  # the entity the account links to directly (facts are written here)
    entity: Entity  # its canonical entity after merges (facts are read from here)


def account_key(session: Session, message: Message) -> tuple[str, str]:
    """The ``(platform, platform_id)`` a message came from."""
    return session.surface or "unknown", message.author_id or DEFAULT_PLATFORM_ID


def attribute(graph: IdentityGraph, session: Session, message: Message) -> Speaker:
    """Resolve a message's speaker, creating the account and entity on first sight."""
    platform, platform_id = account_key(session, message)
    account = graph.observe(platform, platform_id, message.name)
    assert account.entity_id is not None  # observe always links
    own = graph.entities[account.entity_id]
    return Speaker(account=account, own=own, entity=graph.canonical(own.id))


def is_operator(graph: IdentityGraph, entity: Entity) -> bool:
    return any(
        (a.platform, a.platform_id) == OPERATOR_ACCOUNT for a in graph.accounts_of(entity.id)
    )


def recall_subjects(graph: IdentityGraph, entity: Entity) -> list[str]:
    """Memory-store subjects the speaker may recall: their own facts only."""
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


def speaker_block(graph: IdentityGraph, speaker: Speaker, text: str) -> str:
    """A short prompt block about the current speaker and nobody else.

    Holds their name, their platform, up to a few observed facts, and what they
    themselves have said about people they name in ``text``. Other people's
    opinions of the speaker (their reputation) are left out on purpose.
    """
    lines = [f"{SPEAKER_BLOCK_PREFIX} {_name(speaker)} ({speaker.account.platform})."]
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
