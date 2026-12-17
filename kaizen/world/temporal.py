"""Temporal model: upcoming dated events (ADR 0011).

Dated events come from two places:

- the operator's own messages ("my exam is on Dec 20"), read in private
  conversations only. Other people's messages are not read here, so nobody
  else's dates reach the operator's context;
- feed items that scored relevant to the operator ("SpaceX IPO on December 20").

:func:`extract_dates` is a small deterministic parser: ISO dates, "Dec 20",
"20 December 2026", "tomorrow", "in 3 days", "in 2 weeks", "next Friday". A
date without a year is the next one on or after the reference day, unless it
fell in the last 60 days (then it is this year's, already past, and ignored).

:class:`TemporalStore` keeps events with their date, deduplicated on (owner,
title, date), and saves them as JSON when given a path.
:meth:`TemporalStore.upcoming` answers "what is coming up in the next n days".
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

OPERATOR = "operator"
_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4,
    "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8,
    "august": 8, "sep": 9, "sept": 9, "september": 9, "oct": 10, "october": 10,
    "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_WEEKDAYS = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4,
    "saturday": 5, "sunday": 6,
}
_NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
            "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
_MONTH_ALT = "|".join(sorted(_MONTHS, key=len, reverse=True))
_ORD = r"(?:st|nd|rd|th)?"

_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("iso", re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")),
    ("md", re.compile(rf"\b({_MONTH_ALT})\.?\s+(\d{{1,2}}){_ORD}(?:,?\s+(\d{{4}}))?\b", re.I)),
    ("dm", re.compile(rf"\b(\d{{1,2}}){_ORD}\s+(?:of\s+)?({_MONTH_ALT})\.?(?:,?\s+(\d{{4}}))?\b",
                      re.I)),
    ("tomorrow", re.compile(r"\btomorrow\b", re.I)),
    ("in", re.compile(r"\bin\s+(\d{1,3}|an?|one|two|three|four|five|six|seven|eight|nine|ten)"
                      r"\s+(days?|weeks?)\b", re.I)),
    ("weekday", re.compile(r"\b(?:(next|this|on)\s+)("
                           + "|".join(_WEEKDAYS) + r")\b", re.I)),
]
# Words between the subject and the date that carry no meaning of their own.
_CONNECTOR_RE = re.compile(
    r"(?:\s+(?:is|are|was|will be|it's|happens|falls|lands|due|set|scheduled|planned|"
    r"on|at|by|for|from|until|starts?|begins?|ends?|in))+\s*$", re.I
)
_LEAD_RE = re.compile(r"^(?:and|but|so|also|oh|btw|reminder:?|fyi:?)\s+", re.I)
_SENTENCE_RE = re.compile(r"[^.!?\n]+")
RECENT_PAST_DAYS = 60


@dataclass(slots=True)
class DateMention:
    when: date
    phrase: str
    start: int
    end: int


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _no_year(month: int, day: int, today: date) -> date | None:
    this_year = _safe_date(today.year, month, day)
    if this_year is None:
        return _safe_date(today.year + 1, month, day)
    if this_year >= today or (today - this_year).days <= RECENT_PAST_DAYS:
        return this_year
    return _safe_date(today.year + 1, month, day)


def extract_dates(text: str, today: date) -> list[DateMention]:
    """Every date phrase in ``text``, resolved against ``today``, in text order.

    Overlapping matches keep the first pattern that claimed the span.
    """
    found: list[DateMention] = []
    taken: list[tuple[int, int]] = []
    for kind, pattern in _PATTERNS:
        for m in pattern.finditer(text):
            if any(m.start() < end and start < m.end() for start, end in taken):
                continue
            when: date | None = None
            if kind == "iso":
                when = _safe_date(int(m[1]), int(m[2]), int(m[3]))
            elif kind in ("md", "dm"):
                month_word, day = (m[1], m[2]) if kind == "md" else (m[2], m[1])
                month = _MONTHS[month_word.lower()]
                when = (_safe_date(int(m[3]), month, int(day)) if m[3]
                        else _no_year(month, int(day), today))
            elif kind == "tomorrow":
                when = today + timedelta(days=1)
            elif kind == "in":
                n = int(m[1]) if m[1].isdigit() else _NUMBERS[m[1].lower()]
                when = today + timedelta(days=n * (7 if m[2].lower().startswith("week") else 1))
            elif kind == "weekday":
                target = _WEEKDAYS[m[2].lower()]
                ahead = (target - today.weekday()) % 7
                if ahead == 0:
                    ahead = 7
                when = today + timedelta(days=ahead)
            if when is None:
                continue
            taken.append((m.start(), m.end()))
            found.append(DateMention(when, m.group(0), m.start(), m.end()))
    return sorted(found, key=lambda d: d.start)


def _title_from(sentence: str, mention: DateMention, offset: int) -> str:
    """The words before the date phrase, minus connectors: "my exam is on" -> "exam"."""
    before = sentence[: mention.start - offset].strip(" ,;:-")
    before = _CONNECTOR_RE.sub("", before).strip(" ,;:-")
    before = _LEAD_RE.sub("", before)
    before = re.sub(r"^(?:my|our|the)\s+", "", before, flags=re.I)
    if not before:
        after = sentence[mention.end - offset:].strip(" ,;:-")
        before = re.sub(r"^(?:is|i have|we have|there is)\s+", "", after, flags=re.I)
    return before[:80].strip()


def _event_id(owner: str, title: str, when: date) -> str:
    basis = f"{owner}|{title.casefold()}|{when.isoformat()}"
    return hashlib.sha1(basis.encode("utf-8")).hexdigest()[:16]


@dataclass(slots=True)
class DatedEvent:
    title: str
    when: date
    source: str  # "operator" for the operator's own words, else a feed source
    said: str = ""  # the sentence or item title it came from
    owner: str = OPERATOR
    score: float = 1.0  # how much it matters (feed events: the item's relevance)
    item_id: str = ""
    id: str = ""
    noted_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        if not self.id:
            self.id = _event_id(self.owner, self.title, self.when)

    def days_from(self, today: date) -> int:
        return (self.when - today).days

    def to_dict(self) -> dict:
        data = asdict(self)
        data["when"] = self.when.isoformat()
        data["noted_at"] = self.noted_at.isoformat()
        return data

    @classmethod
    def from_dict(cls, data: dict) -> DatedEvent:
        data = dict(data)
        data["when"] = date.fromisoformat(data["when"])
        data["noted_at"] = datetime.fromisoformat(data["noted_at"])
        return cls(**data)


def events_from_text(text: str, today: date, source: str = OPERATOR,
                     owner: str = OPERATOR, score: float = 1.0,
                     noted_at: datetime | None = None) -> list[DatedEvent]:
    """Dated events stated in ``text``: one per date phrase, titled by its sentence."""
    out: list[DatedEvent] = []
    for sm in _SENTENCE_RE.finditer(text):
        sentence = sm.group(0)
        for mention in extract_dates(sentence, today):
            mention.start += sm.start()
            mention.end += sm.start()
            title = _title_from(sentence, mention, sm.start())
            if not title:
                continue
            event = DatedEvent(title=title, when=mention.when, source=source,
                               said=sentence.strip()[:200], owner=owner, score=score)
            if noted_at is not None:
                event.noted_at = noted_at
            out.append(event)
    return out


def local_day(stamp: datetime, tz: tzinfo | None) -> date:
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(tz).date()


def when_phrase(days: int) -> str:
    if days == 0:
        return "today"
    if days == 1:
        return "tomorrow"
    return f"in {days} days"


class TemporalStore:
    """Dated events, deduplicated, optionally saved to a JSON file."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else None
        self.events: dict[str, DatedEvent] = {}
        if self.path is not None and self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                for row in raw if isinstance(raw, list) else []:
                    event = DatedEvent.from_dict(row)
                    self.events[event.id] = event
            except (ValueError, KeyError, TypeError):
                self.events = {}  # unreadable file: start empty, overwrite on next save

    def _save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = json.dumps([e.to_dict() for e in self.events.values()], indent=2)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".events-", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(data)
        os.replace(tmp, self.path)

    def add(self, event: DatedEvent) -> bool:
        """Store ``event``; False if the same (owner, title, date) is already there."""
        if event.id in self.events:
            existing = self.events[event.id]
            if event.score > existing.score:
                existing.score = event.score
                self._save()
            return False
        self.events[event.id] = event
        self._save()
        return True

    def add_all(self, events: list[DatedEvent]) -> int:
        return sum(self.add(e) for e in events)

    def upcoming(self, n_days: int, today: date, owner: str = OPERATOR) -> list[DatedEvent]:
        """Events for ``owner`` from ``today`` through ``today + n_days``, soonest first."""
        horizon = today + timedelta(days=n_days)
        hits = [e for e in self.events.values()
                if e.owner == owner and today <= e.when <= horizon]
        return sorted(hits, key=lambda e: (e.when, -e.score, e.title))

    def observe_operator_text(self, text: str, stamp: datetime,
                              tz: tzinfo | None) -> list[DatedEvent]:
        """Record the dated events the operator stated; returns the new ones."""
        today = local_day(stamp, tz)
        new = [e for e in events_from_text(text, today, noted_at=stamp) if e.when >= today]
        return [e for e in new if self.add(e)]
