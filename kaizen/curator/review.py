"""Curator review pass: session -> instinct proposals; instincts -> skill proposals.

A first-pass heuristic extractor runs locally and is fast; the real value comes
from an LLM-backed extractor plugging into the same shape (provider call goes
where :meth:`Curator._extract_from_message` is now).

Known limitation (deliberate, unresolved): clustering in :meth:`Curator.evolve`
groups by shared trigger keywords only. The planned upgrade is embedding cosine
similarity via the ``Embedder`` protocol (``kaizen.memory.embedder``), which
requires making ``evolve`` async and injecting an embedder — deferred until the
local embedding path (Ollama) is running in deployment. The surface is stable,
so the swap stays local to ``_cluster_by_keyword_overlap``.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from kaizen.core.models import Message, Role, Session
from kaizen.curator.instinct import Instinct, InstinctStatus
from kaizen.curator.proposals import Proposal
from kaizen.skills.base import Skill

# Patterns that signal a stated preference / correction worth capturing.
# Kept narrow on purpose — false positives become low-confidence pending
# proposals that the operator can drop in one click.
#
# A negative pattern keeps its negation in the captured action ("don't give
# short answers", not "give short answers"): dropping it would propose the
# opposite of what was asked. Patterns are tried in order and a later match that
# overlaps an earlier one is skipped, so one phrase yields one action.
_NEG = r"(?:never|don't|don’t|dont|do not|stop)"
_PREFERENCE_PATTERNS: tuple[tuple[re.Pattern[str], bool], ...] = (
    # "I don't want/like X" -> "don't want X"
    (re.compile(rf"\bI ({_NEG} (?:want|like) [^.!?\n]+)", re.IGNORECASE), True),
    # "I always/usually/prefer to X" -> "X"
    (re.compile(r"\bI (?:always|usually|prefer(?: to)?|like to) ([^.!?\n]+)", re.IGNORECASE), False),
    # "(please) don't/never/stop X" -> "don't X"
    (re.compile(rf"\b(?:please )?({_NEG} [^.!?\n]+)", re.IGNORECASE), True),
    # "(please) always X" -> "X"
    (re.compile(r"\b(?:please )?always ([^.!?\n]+)", re.IGNORECASE), False),
)
# A sentence can hold several preferences ("always reply in English and never
# use emoji"). Split before a joining "and"/"but"/comma that introduces another
# marker, so each clause yields its own action.
_MARKER = r"(?:never|don't|don’t|dont|do not|stop|always|please)\b"
_CLAUSE_SPLIT = re.compile(rf"(?:,\s*|\s+)(?:(?:and|but)\s+)?(?={_MARKER})|,?\s+(?:and|but)\s+(?={_MARKER})", re.IGNORECASE)
# Negated phrases that are conversation, not preferences.
_NOT_PREFERENCES = re.compile(
    r"^(?:don't|never|stop) (?:know|worry|mind|care|think|remember|understand|get it|have|need|see|forget)\b"
    r"|^stop (?!\w+ing\b)",  # "stop" must be followed by a gerund: "stop apologising"
    re.IGNORECASE,
)
_NEG_SPELLINGS = re.compile(r"^(?:don’t|dont|do not)\b", re.IGNORECASE)


def _normalise_negation(phrase: str) -> str:
    """One spelling for the negation, so "dont"/"do not" match "don't"."""
    phrase = _NEG_SPELLINGS.sub("don't", phrase)
    head, _, rest = phrase.partition(" ")
    return f"{head.lower()} {rest}" if rest else phrase

_STOPWORDS = frozenset(
    {
        "the", "a", "an", "to", "of", "and", "or", "is", "are", "was", "were",
        "be", "been", "being", "this", "that", "these", "those", "it", "in",
        "on", "at", "for", "with", "as", "by", "from", "into", "about", "you",
        "your", "i", "me", "my", "we", "our", "they", "them",
    }
)


def _keywords(text: str) -> set[str]:
    tokens = re.findall(r"[a-z0-9]{3,}", text.lower())
    return {t for t in tokens if t not in _STOPWORDS}


@dataclass(slots=True)
class Curator:
    """Reviews sessions and emits proposals. Stateless across calls."""

    min_confidence: float = 0.3
    extracted_source: str = "session"

    async def review(self, session: Session) -> list[Proposal]:
        """Scan a session's user messages for repeated preferences/corrections.

        Returns one proposal per extracted instinct. Repetition across messages
        raises confidence (each extra hit adds 0.15, capped at 1.0).
        """
        hits: dict[str, _Hit] = {}
        for msg in session.messages:
            if msg.role is not Role.USER:
                continue
            for action in self._extract_from_message(msg):
                key = action.lower().strip()
                bucket = hits.get(key)
                if bucket is None:
                    hits[key] = _Hit(action=action, count=1, evidence=[msg.content])
                else:
                    bucket.count += 1
                    bucket.evidence.append(msg.content)

        proposals: list[Proposal] = []
        for hit in hits.values():
            confidence = min(1.0, 0.4 + 0.15 * (hit.count - 1))
            if confidence < self.min_confidence:
                continue
            instinct = Instinct(
                trigger=" ".join(sorted(_keywords(hit.action))[:4]) or hit.action[:40],
                action=hit.action,
                confidence=confidence,
                source=self.extracted_source,
                evidence=hit.evidence[:5],
            )
            proposals.append(
                Proposal(
                    kind="instinct",
                    payload=instinct,
                    rationale=(
                        f"Observed {hit.count} time(s) in this session as a stated preference."
                    ),
                    confidence=confidence,
                )
            )
        return proposals

    def evolve(self, instincts: list[Instinct]) -> list[Proposal]:
        """Cluster related high-confidence instincts into proposed skills.

        Trivial keyword-overlap clustering: two instincts share a cluster if
        they share any trigger keyword. Embedding-based similarity is the
        planned replacement — see the module docstring for why it's deferred.
        """
        active = [i for i in instincts if i.status is InstinctStatus.ACTIVE]
        clusters = _cluster_by_keyword_overlap(active)

        proposals: list[Proposal] = []
        for cluster in clusters:
            if len(cluster) < 2:
                continue
            confidence = sum(i.confidence for i in cluster) / len(cluster)
            shared = set.intersection(*(_keywords(i.trigger) for i in cluster))
            name = "-".join(sorted(shared)[:3]) or f"cluster-{len(cluster)}"
            body_lines = ["When this skill applies, the operator has shown they want to:"]
            body_lines += [f"- {i.action}" for i in cluster]
            skill = Skill(
                name=name,
                description=f"Operator preference cluster: {', '.join(sorted(shared)) or name}",
                body="\n".join(body_lines),
                source="curator",
            )
            proposals.append(
                Proposal(
                    kind="skill",
                    payload=skill,
                    rationale=f"Graduated from {len(cluster)} related active instincts.",
                    confidence=confidence,
                )
            )
        return proposals

    def _extract_from_message(self, msg: Message) -> list[str]:
        out: list[str] = []
        for clause in _CLAUSE_SPLIT.split(msg.content):
            taken: list[tuple[int, int]] = []
            for pattern, negative in _PREFERENCE_PATTERNS:
                for match in pattern.finditer(clause):
                    start, end = match.span()
                    if any(start < t_end and t_start < end for t_start, t_end in taken):
                        continue
                    phrase = match.group(1).strip(" ,.;:")
                    if negative:
                        phrase = _normalise_negation(phrase)
                        if _NOT_PREFERENCES.search(phrase):
                            continue
                    if phrase:
                        taken.append((start, end))
                        out.append(phrase)
        return out


@dataclass(slots=True)
class _Hit:
    action: str
    count: int
    evidence: list[str] = field(default_factory=list)


def _cluster_by_keyword_overlap(instincts: list[Instinct]) -> list[list[Instinct]]:
    """Union-find by shared trigger keyword (single-link clustering)."""
    parent: dict[int, int] = {i: i for i in range(len(instincts))}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        parent[find(a)] = find(b)

    keyword_to_indices: dict[str, list[int]] = defaultdict(list)
    for idx, inst in enumerate(instincts):
        for kw in _keywords(inst.trigger):
            keyword_to_indices[kw].append(idx)

    for indices in keyword_to_indices.values():
        for i in indices[1:]:
            union(indices[0], i)

    groups: dict[int, list[Instinct]] = defaultdict(list)
    for idx, inst in enumerate(instincts):
        groups[find(idx)].append(inst)
    return list(groups.values())
