"""Fact-verified reasoning: check what a reply says about the speaker against memory.

ADR 0005 puts fact verification before Kaizen asserts something: retrieve from
memory, and on a conflict say so or ask rather than guess. ADR 0002 says
conflicts between facts resolve by recency. This module is the part of that
which runs on every turn, after the model has drafted a reply and before the
reply is stored or sent:

1. Pull out the claims the reply makes about the person Kaizen is talking to
   ("your favourite colour is blue"). By default a few regular expressions do
   this; ``claims="model"`` asks the LOCAL model instead, and only to list
   claims as JSON. The model never judges whether a claim is true: small local
   models are poor at checking themselves, so programs do the checking.
2. Look each claim up in memory, limited to the current speaker's facts (the
   same identity-scoped recall the context engine uses), plus anything the
   speaker said about themselves in the message being answered.
3. Compare in code: normalised text, numbers, and dates. The newest matching
   fact is the reference.
4. Each claim comes out ``supported`` (cite the stored fact), ``conflict``
   (say what the speaker told Kaizen and when) or ``unverified`` (nothing on
   record, so say it is unconfirmed). The notes are appended to the reply, and
   the whole report is kept on the reply message as ``fact_check``.

Nothing is checked in a shared place (a server channel): citing a private fact
there would leak it. Nothing is checked without an identity graph either,
since there is then no way to tell whose facts are whose.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone, tzinfo

from kaizen.core.models import Message, Role, Session
from kaizen.identity.attribution import attribute, recall_subjects
from kaizen.identity.store import IdentityGraph
from kaizen.memory.base import MemoryStore
from kaizen.providers.base import CompletionRequest, Provider

log = logging.getLogger(__name__)

SUPPORTED = "supported"
CONFLICT = "conflict"
UNVERIFIED = "unverified"

MAX_CLAIMS = 5  # a reply with more claims than this is checked on its first five
SEARCH_K = 20
# The model extractor must not hold up a reply: past this, the patterns decide.
CLAIM_TIMEOUT_SECONDS = 5.0
NOTE_HEADER = "Checked against what you've told me:"
CURRENT_MESSAGE = "current message"

CLAIM_PROMPT = (
    "You list the factual claims a reply makes about the person it is talking to. "
    'Output ONLY a JSON array of objects with keys "attribute" and "value", for '
    'example [{"attribute": "favourite colour", "value": "blue"}]. Only claims about '
    "the person (their preferences, possessions, plans, details), not general facts, "
    "and not questions. If there are none, output []."
)

# ---------------------------------------------------------------------- claims

_VALUE = r"([^.,!?;:\n]+?)(?=\s+and\s+(?:your|you)\b|\s+but\b|[.,!?;:\n]|$)"
# "your favourite colour is blue", "your dog is called Biscuit"
_YOUR_RE = re.compile(
    r"\byour\s+([a-z][a-z' -]{1,40}?)\s+(?:is|are|was|were)\s+" + _VALUE, re.IGNORECASE
)
# "you are 34 years old" / "you're 34 years old"
_AGE_RE = re.compile(r"\byou(?:\s+are|'re)\s+(\d{1,3})\s+years?\s+old\b", re.IGNORECASE)
# The speaker's own statements in the message being answered.
_MY_RE = re.compile(
    r"\bmy\s+([a-z][a-z' -]{1,40}?)\s+(?:is|are|was|were)\s+"
    r"([^.,!?;:\n]+?)(?=\s+and\s+my\b|\s+but\b|[.,!?;:\n]|$)",
    re.IGNORECASE,
)
_SENTENCE_RE = re.compile(r"[^.!?\n]+[.!?]?")
_HEDGE_RE = re.compile(
    r"\b(?:if|maybe|perhaps|might|unless|whether|not sure|i think|i guess)\b", re.IGNORECASE
)
# The reply presents the claim as something the speaker told Kaizen. An
# unverified claim is only called out in the reply when it says this: "your
# best bet is to restart" is advice, not a memory, and needs no note.
_RECALL_RE = re.compile(
    r"\b(?:you(?:'ve| have)?\s+(?:told|said|mentioned)|i\s+(?:remember|recall)|as you said"
    r"|last time|from what you)\b",
    re.IGNORECASE,
)


@dataclass(slots=True)
class Claim:
    attribute: str
    value: str
    text: str = ""  # the sentence it came from
    recalled: bool = False  # presented as something the speaker told Kaizen


def _clean_attribute(raw: str) -> str:
    return re.sub(r"\s+", " ", raw.strip().lower().replace("'s", "")).strip(" -'")


def _clean_value(raw: str) -> str:
    value = raw.strip().strip("\"'`*_ ")
    value = re.sub(r"\s+(?:now|too|as well|though|then)$", "", value, flags=re.IGNORECASE)
    return value.strip()


def extract_claims(reply: str) -> list[Claim]:
    """Claims about the speaker, found by pattern. Questions and hedged
    sentences are skipped: "is your colour blue?" asserts nothing."""
    claims: list[Claim] = []
    seen: set[tuple[str, str]] = set()
    for match in _SENTENCE_RE.finditer(reply):
        sentence = match.group(0).strip()
        if not sentence or sentence.endswith("?"):
            continue
        if _HEDGE_RE.search(sentence):
            continue
        recalled = _RECALL_RE.search(sentence) is not None
        found = [(a, v) for a, v in _YOUR_RE.findall(sentence)]
        found += [("age", n) for n in _AGE_RE.findall(sentence)]
        for raw_attr, raw_value in found:
            attr, value = _clean_attribute(raw_attr), _clean_value(raw_value)
            if not attr or not value or (attr, value.lower()) in seen:
                continue
            seen.add((attr, value.lower()))
            claims.append(Claim(attr, value, sentence, recalled))
    return claims[:MAX_CLAIMS]


def statements_in(message: str) -> list[Claim]:
    """What the speaker says about themselves in ``message`` ("my X is Y")."""
    return [
        Claim(_clean_attribute(a), _clean_value(v), message)
        for a, v in _MY_RE.findall(message)
        if _clean_attribute(a) and _clean_value(v)
    ]


def parse_claims(text: str) -> list[Claim]:
    """A JSON claim list out of model output, defensively."""
    match = re.search(r"\[.*\]", text, re.DOTALL)
    if not match:
        return []
    try:
        data = json.loads(match.group(0))
    except (json.JSONDecodeError, ValueError):
        return []
    claims: list[Claim] = []
    if isinstance(data, list):
        for item in data:
            if not isinstance(item, dict):
                continue
            attr = _clean_attribute(str(item.get("attribute", "")))
            value = _clean_value(str(item.get("value", "")))
            if attr and value:
                claims.append(Claim(attr, value))
    return claims[:MAX_CLAIMS]


def mentions_speaker(reply: str) -> bool:
    """Cheap gate before a model call: a reply that never says "you" makes no
    claim about the speaker, and very short replies are chitchat."""
    return len(reply) >= 20 and re.search(r"\byou(?:r|'re)?\b", reply, re.IGNORECASE) is not None


# ---------------------------------------------------------------------- comparing

_SPELLING = {"color": "colour", "favorite": "favourite", "colors": "colour", "colours": "colour"}
_FILLER = {"the", "a", "an", "my", "your", "of", "is"}
# Words that qualify an attribute without changing what it is about.
_MODIFIERS = {
    "favourite", "current", "main", "preferred", "primary", "usual", "name", "names",
    "called", "named", "new",
}
_VALUE_LEAD = re.compile(r"^(?:called|named|a|an|the|now)\s+", re.IGNORECASE)
_NUMBER_RE = re.compile(r"-?\d+(?:\.\d+)?")
_MONTHS = {
    m: i + 1
    for i, names in enumerate(
        [("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"),
         ("may",), ("jun", "june"), ("jul", "july"), ("aug", "august"),
         ("sep", "sept", "september"), ("oct", "october"), ("nov", "november"),
         ("dec", "december")]
    )
    for m in names
}
_ISO_DATE = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
_MONTH_DAY = re.compile(r"\b([a-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?\b")
_DAY_MONTH = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?([a-z]{3,9})(?:,?\s+(\d{4}))?\b")


def _tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", text.lower().replace("'s ", " ").replace("'s", ""))
    return [_SPELLING.get(w, w) for w in words if w not in _FILLER]


def attributes_match(a: str, b: str) -> bool:
    """Whether two attribute names mean the same thing: the same words once
    qualifiers ("favourite", "name", ...) are dropped. "dog's name" matches
    "dog"; "name" does not match "dog name"."""
    ta, tb = set(_tokens(a)), set(_tokens(b))
    ca, cb = ta - _MODIFIERS, tb - _MODIFIERS
    if ca or cb:
        return ca == cb
    return bool(ta) and ta == tb


def normalise_value(value: str) -> str:
    text = value.strip().lower()
    previous = None
    while previous != text:
        previous = text
        text = _VALUE_LEAD.sub("", text)
    return " ".join(_tokens(text))


def parse_date(text: str) -> tuple[int | None, int, int] | None:
    """(year or None, month, day) from ISO or "March 3[, 1990]" / "3 March"."""
    lowered = text.lower()
    if m := _ISO_DATE.search(lowered):
        y, mo, d = (int(g) for g in m.groups())
        return (y, mo, d) if 1 <= mo <= 12 and 1 <= d <= 31 else None
    if (m := _MONTH_DAY.search(lowered)) and m.group(1) in _MONTHS:
        d = int(m.group(2))
        return (int(m.group(3)) if m.group(3) else None, _MONTHS[m.group(1)], d) if d <= 31 else None
    if (m := _DAY_MONTH.search(lowered)) and m.group(2) in _MONTHS:
        d = int(m.group(1))
        return (int(m.group(3)) if m.group(3) else None, _MONTHS[m.group(2)], d) if d <= 31 else None
    return None


def values_agree(claimed: str, stored: str) -> bool:
    """Compare in code. Dates by (year, month, day), ignoring a year only one
    side gives; numbers by value; text by normalised words, where one side
    containing the other counts as agreement ("neovim" vs "neovim with lazyvim")."""
    dc, ds = parse_date(claimed), parse_date(stored)
    if dc and ds:
        same_day = dc[1:] == ds[1:]
        return same_day and (dc[0] is None or ds[0] is None or dc[0] == ds[0])
    nc = [float(n) for n in _NUMBER_RE.findall(claimed)]
    ns = [float(n) for n in _NUMBER_RE.findall(stored)]
    if nc and ns:
        return sorted(nc) == sorted(ns)
    a, b = normalise_value(claimed), normalise_value(stored)
    if not a or not b:
        return False
    if a == b:
        return True
    short, long = sorted((a, b), key=len)
    return re.search(rf"(?:^| ){re.escape(short)}(?: |$)", long) is not None


# ---------------------------------------------------------------------- report


@dataclass(slots=True)
class ClaimCheck:
    attribute: str
    claimed: str
    verdict: str  # supported | conflict | unverified
    stored: str = ""  # the value Kaizen has on record, if any
    stored_attribute: str = ""
    told_on: str = ""  # ISO date the speaker last said it
    source: str = ""  # "memory" or "current message"
    recalled: bool = False  # the reply said the speaker had told Kaizen this


@dataclass(slots=True)
class FactCheckReport:
    status: str  # "checked" | "skipped"
    reason: str = ""
    extractor: str = "rules"
    claims: list[ClaimCheck] = field(default_factory=list)
    ms: float = 0.0

    def counts(self) -> dict[str, int]:
        out = {SUPPORTED: 0, CONFLICT: 0, UNVERIFIED: 0}
        for c in self.claims:
            out[c.verdict] += 1
        return out

    def to_dict(self) -> dict:
        data = asdict(self)
        data["counts"] = self.counts()
        return data


def render_notes(checks: Sequence[ClaimCheck]) -> str:
    """The lines appended to the reply. A claim supported only by the message
    being answered needs no note (the speaker just said it), and an unverified
    claim gets one only when the reply presented it as something the speaker
    had said."""
    lines: list[str] = []
    for c in checks:
        claimed = _display(c.claimed)
        attribute = _one_line(c.attribute)
        stored = _display(c.stored)
        if c.verdict == CONFLICT and c.source == CURRENT_MESSAGE:
            lines.append(f"- {attribute}: you just told me {stored}, not {claimed}.")
        elif c.verdict == CONFLICT:
            lines.append(f"- {attribute}: you told me {stored} on {c.told_on}, not {claimed}.")
        elif c.verdict == SUPPORTED and c.source != CURRENT_MESSAGE:
            lines.append(f"- {attribute}: {stored} (you told me on {c.told_on}).")
        elif c.verdict == UNVERIFIED and c.recalled:
            lines.append(f"- {attribute}: you haven't told me that, so {claimed} is unconfirmed.")
    return "\n".join([NOTE_HEADER, *lines]) if lines else ""


def annotate(reply: str, report: FactCheckReport) -> str:
    notes = render_notes(report.claims)
    return f"{reply.rstrip()}\n\n{notes}" if notes else reply


# ---------------------------------------------------------------------- verifier


def _one_line(text: str) -> str:
    """Collapse line breaks and runs of whitespace into single spaces, so a
    stored value or attribute can't add lines of its own to a note."""
    return " ".join("".join(ch if ch.isprintable() else " " for ch in text).split())


def _display(value: str) -> str:
    """A stored value as it reads in a note: "called Biscuit" -> "Biscuit",
    always on one line."""
    value = _one_line(value)
    previous = None
    while previous != value:
        previous = value
        value = _VALUE_LEAD.sub("", value.strip())
    return value


class FactVerifier:
    """Checks a drafted reply's claims about the speaker against their facts.

    ``claims`` picks the extractor: ``"rules"`` (default, no model call) or
    ``"model"`` (one LOCAL completion, only when the reply mentions the
    speaker). Any failure inside the check leaves the reply as drafted.
    """

    def __init__(
        self,
        memory: MemoryStore,
        identity: IdentityGraph | None,
        claims: str = "rules",
        provider: Provider | None = None,
        tz: tzinfo | None = None,
        claim_timeout: float = CLAIM_TIMEOUT_SECONDS,
    ) -> None:
        if claims not in ("rules", "model"):
            raise ValueError(f"fact-check claims must be 'rules' or 'model', not {claims!r}")
        if claims == "model" and provider is None:
            raise ValueError("model claim extraction needs a provider")
        self.memory = memory
        self.identity = identity
        self.claims = claims
        self.provider = provider
        self.claim_timeout = claim_timeout
        self.tz = tz  # dates in notes are the operator's local dates; None = this machine's

    def _day(self, moment: datetime) -> str:
        return _aware(moment).astimezone(self.tz).date().isoformat()

    async def _claims(self, reply: str) -> list[Claim]:
        if self.claims == "rules":
            return extract_claims(reply)
        if not mentions_speaker(reply):
            return []
        assert self.provider is not None
        request = CompletionRequest(
            messages=[
                Message(role=Role.SYSTEM, content=CLAIM_PROMPT),
                Message(role=Role.USER, content=reply),
            ],
            max_tokens=256,
        )
        try:
            response = await asyncio.wait_for(self.provider.complete(request),
                                              timeout=self.claim_timeout)
        except Exception:  # a timeout or a failed call: the patterns still run
            log.warning("model claim extraction failed; using the patterns", exc_info=True)
            return extract_claims(reply)
        claims = parse_claims(response.text)
        recalled = _RECALL_RE.search(reply) is not None
        for claim in claims:
            claim.recalled = recalled
        return claims

    async def check(self, session: Session, message: Message, reply: str) -> FactCheckReport:
        started = time.perf_counter()
        report = await self._check(session, message, reply)
        report.ms = round((time.perf_counter() - started) * 1000, 2)
        return report

    async def _check(self, session: Session, message: Message, reply: str) -> FactCheckReport:
        if session.shared:
            return FactCheckReport("skipped", "shared place", self.claims)
        if self.identity is None:
            return FactCheckReport("skipped", "no identity graph", self.claims)
        claims = await self._claims(reply)
        if not claims:
            return FactCheckReport("skipped", "no claims about the speaker", self.claims)
        speaker = attribute(self.identity, session, message)
        subjects = recall_subjects(self.identity, speaker.entity)
        said_now = statements_in(message.content)
        checks = [await self._verify(claim, subjects, said_now) for claim in claims]
        return FactCheckReport("checked", "", self.claims, checks)

    async def _verify(
        self, claim: Claim, subjects: list[str], said_now: list[Claim]
    ) -> ClaimCheck:
        # What the speaker says in this very message is the newest word on it.
        for stated in said_now:
            if attributes_match(claim.attribute, stated.attribute):
                verdict = SUPPORTED if values_agree(claim.value, stated.value) else CONFLICT
                return ClaimCheck(
                    claim.attribute, claim.value, verdict, _display(stated.value),
                    stated.attribute, self._day(datetime.now(timezone.utc)), CURRENT_MESSAGE,
                    claim.recalled,
                )
        if not subjects:
            return ClaimCheck(claim.attribute, claim.value, UNVERIFIED, recalled=claim.recalled)
        query = " ".join(dict.fromkeys([*_tokens(claim.attribute), *_tokens(claim.value)]))
        found = await self.memory.search(query or claim.attribute, k=SEARCH_K, subjects=subjects)
        allowed = set(subjects)
        matching = [
            f for f in found
            if f.subject in allowed and attributes_match(claim.attribute, f.attribute)
        ]
        if not matching:
            return ClaimCheck(claim.attribute, claim.value, UNVERIFIED, recalled=claim.recalled)
        newest = max(matching, key=lambda f: (_aware(f.last_seen), f.confidence))
        verdict = SUPPORTED if values_agree(claim.value, newest.value) else CONFLICT
        return ClaimCheck(
            claim.attribute, claim.value, verdict, _display(newest.value), newest.attribute,
            self._day(newest.last_seen), "memory", claim.recalled,
        )


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=timezone.utc)
