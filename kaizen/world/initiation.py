"""Proactive initiation: may this item or event open a conversation? (ADR 0011)

Silence is not a reason to stay silent, but the bar is high and the rate is
low. :class:`InitiationPolicy` lets a candidate through only if all of these
hold, checked in this order:

1. **not a duplicate**: its key was never proposed before (feed items are keyed
   by their normalised title, so one story from two feeds counts once);
2. **over the bar**: its score is at least ``bar``;
3. **not quiet hours** in the operator's time zone (``KAIZEN_TIMEZONE``);
4. **under the daily limit**: fewer than ``max_per_day`` proposals so far on
   the operator's local day;
5. **spaced out**: at least ``min_gap_minutes`` since the last proposal;
6. **not interrupting**: if the operator spoke in the last ``busy_minutes``,
   the proposal must still be relevant to what they are talking about, judged
   by the interjection governor's pre-send re-check (ADR 0005). Otherwise it
   waits.

Checks 3 to 6 defer rather than drop: the candidate stays eligible and is
tried again on the next pass. A candidate that passes goes into the
:class:`ProactiveQueue` as a *proposed* message. Nothing is sent from here:
delivery to a surface is a separate step that does not exist yet
(:class:`NullDelivery` is the stub). The web client's world tab lists the
queue read-only; a command to approve or dismiss an entry is still to be
built.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Protocol

from kaizen.core.models import Message, Role
from kaizen.realtime.governor import GovernorConfig, InterjectionGovernor
from kaizen.world.temporal import local_day

PROPOSED = "proposed"
DELIVERED = "delivered"


def parse_quiet_hours(raw: str) -> tuple[int, int] | None:
    """``"22-8"`` -> (22, 8). Empty, ``"off"`` or malformed -> None (no quiet hours)."""
    raw = (raw or "").strip().lower()
    if not raw or raw in {"off", "none", "0"}:
        return None
    m = re.fullmatch(r"(\d{1,2})\s*-\s*(\d{1,2})", raw)
    if m is None:
        return None
    start, end = int(m[1]), int(m[2])
    if not (0 <= start <= 23 and 0 <= end <= 23) or start == end:
        return None
    return start, end


def in_quiet_hours(hour: int, quiet: tuple[int, int] | None) -> bool:
    if quiet is None:
        return False
    start, end = quiet
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end  # wraps midnight, e.g. 22-8


@dataclass(slots=True)
class InitiationConfig:
    bar: float = 0.65
    max_per_day: int = 2
    min_gap_minutes: float = 60.0
    quiet_hours: tuple[int, int] | None = (22, 8)
    busy_minutes: float = 10.0
    # The governor's pre-send bar when the operator is mid-conversation.
    on_topic: float = 0.3


@dataclass(slots=True)
class Candidate:
    key: str
    kind: str  # "item" or "event"
    score: float
    text: str
    reasons: list[str] = field(default_factory=list)
    topic: str = ""  # the headline the governor re-checks against the conversation


@dataclass(slots=True)
class Decision:
    allowed: bool
    reason: str
    defer: bool = False  # might pass on a later pass (quiet hours, limits, busy)


@dataclass(slots=True)
class ProactiveMessage:
    key: str
    kind: str
    text: str
    score: float
    reasons: list[str] = field(default_factory=list)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    status: str = PROPOSED
    id: str = ""

    def __post_init__(self) -> None:
        if not self.id:
            self.id = hashlib.sha1(
                f"{self.key}|{self.created_at.isoformat()}".encode("utf-8")
            ).hexdigest()[:12]

    def to_dict(self) -> dict:
        data = asdict(self)
        data["created_at"] = self.created_at.isoformat()
        return data

    @classmethod
    def from_dict(cls, data: dict) -> ProactiveMessage:
        data = dict(data)
        data["created_at"] = datetime.fromisoformat(data["created_at"])
        return cls(**data)


class ProactiveQueue:
    """Proposed proactive messages, kept (and saved) so limits and dedup survive restarts."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else None
        self.messages: list[ProactiveMessage] = []
        if self.path is not None and self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                self.messages = [ProactiveMessage.from_dict(r) for r in raw
                                 if isinstance(raw, list)]
            except (ValueError, KeyError, TypeError):
                self.messages = []

    def _save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = json.dumps([m.to_dict() for m in self.messages], indent=2)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".proactive-", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(data)
        os.replace(tmp, self.path)

    def has_key(self, key: str) -> bool:
        return any(m.key == key for m in self.messages)

    def add(self, message: ProactiveMessage) -> ProactiveMessage:
        self.messages.append(message)
        self._save()
        return message

    def proposed(self) -> list[ProactiveMessage]:
        return [m for m in self.messages if m.status == PROPOSED]

    def count_on(self, day: date, tz: tzinfo | None) -> int:
        return sum(1 for m in self.messages if local_day(m.created_at, tz) == day)

    def last_at(self) -> datetime | None:
        return max((m.created_at for m in self.messages), default=None)

    def mark_delivered(self, message_id: str) -> bool:
        for m in self.messages:
            if m.id == message_id and m.status == PROPOSED:
                m.status = DELIVERED
                self._save()
                return True
        return False


class Delivery(Protocol):
    async def deliver(self, message: ProactiveMessage) -> bool: ...


class NullDelivery:
    """Delivers nothing. Real delivery (a Discord DM, a terminal notice) is not built."""

    async def deliver(self, message: ProactiveMessage) -> bool:
        return False


class InitiationPolicy:
    def __init__(self, config: InitiationConfig | None = None, tz: tzinfo | None = None) -> None:
        self.config = config or InitiationConfig()
        self.tz = tz
        self.governor = InterjectionGovernor(GovernorConfig(min_relevance=self.config.on_topic))

    def decide(
        self,
        candidate: Candidate,
        queue: ProactiveQueue,
        now: datetime,
        recent: list[Message] | None = None,
    ) -> Decision:
        cfg = self.config
        if queue.has_key(candidate.key):
            return Decision(False, "already proposed")
        if candidate.score < cfg.bar:
            return Decision(False, f"score {candidate.score:.2f} below the bar {cfg.bar:.2f}")
        local = now.astimezone(self.tz)
        if in_quiet_hours(local.hour, cfg.quiet_hours):
            return Decision(False, f"quiet hours ({local:%H:%M} local)", defer=True)
        if queue.count_on(local.date(), self.tz) >= cfg.max_per_day:
            return Decision(False, f"daily limit of {cfg.max_per_day} reached", defer=True)
        last = queue.last_at()
        if last is not None and now - last < timedelta(minutes=cfg.min_gap_minutes):
            return Decision(False, f"less than {cfg.min_gap_minutes:g} min since the last one",
                            defer=True)
        window = timedelta(minutes=cfg.busy_minutes)
        talking = [m for m in (recent or []) if m.role is Role.USER
                   and timedelta(0) <= now - _aware(m.created_at) <= window]
        if talking and not self.governor.still_relevant(
            candidate.topic or candidate.text, talking
        ):
            return Decision(False, "operator is mid-conversation on something else", defer=True)
        return Decision(True, "clears the bar")

    def propose(
        self,
        candidate: Candidate,
        queue: ProactiveQueue,
        now: datetime,
        recent: list[Message] | None = None,
    ) -> tuple[Decision, ProactiveMessage | None]:
        decision = self.decide(candidate, queue, now, recent)
        if not decision.allowed:
            return decision, None
        message = ProactiveMessage(
            key=candidate.key, kind=candidate.kind, text=candidate.text,
            score=candidate.score, reasons=list(candidate.reasons), created_at=now,
        )
        return decision, queue.add(message)


def _aware(stamp: datetime) -> datetime:
    return stamp if stamp.tzinfo is not None else stamp.replace(tzinfo=timezone.utc)
