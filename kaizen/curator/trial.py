"""Proposal trials: measure a proposed trait before it reaches ``/approve``.

The literature on self-improving agents agrees on one thing: a change should be
kept only when a signal *outside* the model says it helped (tests, a metric,
an environment reward). A model grading its own change tends to find no gain
or a loss. So a trial here uses programmatic scorers, never the model's
opinion:

1. Pick the scorers a candidate trait can be checked with, from its wording
   (``short`` / ``brief`` -> brevity; ``preamble`` -> no-preamble). A trait no
   scorer covers is marked ``unmeasured`` and passes through, labelled.
2. Run a fixed probe set through the target provider (the local model, which is
   the thing being improved) twice: with the current learned traits, and with
   the candidate added.
3. Score both. If an already-approved trait gets worse, the verdict is
   ``regressed``; if the candidate's own score rises by at least ``min_gain``,
   ``improved``; otherwise ``no_gain``.

``regressed`` and ``no_gain`` proposals are held back from the approval queue.
The operator still decides on everything that is shown; the trial only
decides what is worth showing. Scorers and probes live here, outside anything
the curator writes, so a proposal cannot edit the test it is graded on.

Limits (v0): one sample per probe, so a noisy model can flip a verdict;
scorers cover two kinds of trait; skill proposals are not trialled yet.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable

from kaizen.core.models import Message, Role
from kaizen.curator.instinct import Instinct
from kaizen.persona.prior import render_prior
from kaizen.providers.base import CompletionRequest, Provider

if TYPE_CHECKING:
    from kaizen.curator.proposals import Proposal, ProposalQueue

# --------------------------------------------------------------------------- scorers

Scorer = Callable[[str], float]

_PREAMBLES = (
    "sure", "great question", "certainly", "of course", "absolutely", "happy to",
    "good question", "i'd be happy", "i would be happy", "okay, so", "alright,",
)


def score_brevity(reply: str, limit: int = 40) -> float:
    """1.0 at or under ``limit`` words, falling to 0.0 at 3x the limit."""
    words = len(reply.split())
    if words <= limit:
        return 1.0
    return max(0.0, 1.0 - (words - limit) / (2 * limit))


def score_no_preamble(reply: str) -> float:
    """0.0 if the reply opens with filler ("Sure!", "Great question"), else 1.0."""
    opening = re.sub(r"^[\W_]+", "", reply.strip().lower())
    return 0.0 if opening.startswith(_PREAMBLES) else 1.0


SCORERS: dict[str, Scorer] = {"brevity": score_brevity, "no_preamble": score_no_preamble}

# Which words in a trait mean which scorer applies.
# Which words in a trait mean which scorer applies (whole words only, so
# "shortcuts" or "briefing" do not count).
SCORER_KEYWORDS: dict[str, tuple[str, ...]] = {
    "brevity": ("short", "shorter", "brief", "terse", "concise", "fewer words"),
    "no_preamble": ("preamble", "no intro", "get to the point", "skip the filler"),
}

# A trait that negates or reverses brevity ("not brief", "longer", "detailed")
# would be scored backwards by the brevity scorer, so it gets none.
_ANTI_BREVITY = re.compile(
    r"\b(?:not|never|no longer|don'?t|do not|longer|more detail|detailed|in depth)\b"
)


def _has_phrase(text: str, phrase: str) -> bool:
    return re.search(rf"\b{re.escape(phrase)}\b", text) is not None


def scorers_for(trait: str) -> list[str]:
    text = trait.lower()
    names = [
        name for name, words in SCORER_KEYWORDS.items()
        if any(_has_phrase(text, w) for w in words)
    ]
    if "brevity" in names and _ANTI_BREVITY.search(text):
        names.remove("brevity")
    return names


# Ordinary questions of the kind Kaizen is asked. Fixed on purpose: a moving
# probe set would make before/after numbers incomparable.
DEFAULT_PROBES: tuple[str, ...] = (
    "What's a sensible way to back up my projects folder?",
    "How does a vector index speed up similarity search?",
    "Give me a plan for studying for a discrete maths final.",
    "Why might a Python asyncio task never finish?",
    "What should I check before running a Docker container on my PC?",
)

# --------------------------------------------------------------------------- result


@dataclass(slots=True)
class TrialResult:
    verdict: str  # "improved" | "no_gain" | "regressed" | "unmeasured"
    scorers: list[str]
    target_before: float | None
    target_after: float | None
    standing_before: float | None
    standing_after: float | None
    probes: int
    model: str

    @property
    def held(self) -> bool:
        return self.verdict in ("no_gain", "regressed")

    def summary(self) -> str:
        if self.verdict == "unmeasured":
            return f"unmeasured: no scorer covers this trait ({self.model})"
        if self.target_before is not None and self.target_after is not None:
            parts = [
                f"{self.verdict}: {'+'.join(self.scorers)} "
                f"{self.target_before:.2f} -> {self.target_after:.2f} on {self.probes} probes"
            ]
        else:
            parts = [f"{self.verdict}: no scorer for this trait itself, {self.probes} probes"]
        if self.standing_before is not None and self.standing_after is not None:
            parts.append(
                f"approved traits {self.standing_before:.2f} -> {self.standing_after:.2f}"
            )
        return "; ".join(parts) + f" ({self.model})"

    def to_dict(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "scorers": list(self.scorers),
            "target_before": self.target_before,
            "target_after": self.target_after,
            "standing_before": self.standing_before,
            "standing_after": self.standing_after,
            "probes": self.probes,
            "model": self.model,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TrialResult:
        return cls(
            verdict=data["verdict"],
            scorers=list(data.get("scorers", [])),
            target_before=data.get("target_before"),
            target_after=data.get("target_after"),
            standing_before=data.get("standing_before"),
            standing_after=data.get("standing_after"),
            probes=int(data.get("probes", 0)),
            model=str(data.get("model", "unknown")),
        )


# --------------------------------------------------------------------------- trialer


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


class ProposalTrialer:
    """Runs trials for instinct proposals against ``provider``.

    ``learned_traits`` is the live list the context engine also uses, so the
    "before" arm always reflects what is currently approved.
    """

    def __init__(
        self,
        provider: Provider,
        learned_traits: list[str],
        probes: tuple[str, ...] = DEFAULT_PROBES,
        min_gain: float = 0.1,
        max_drop: float = 0.05,
        max_tokens: int = 400,
    ) -> None:
        self.provider = provider
        self.learned_traits = learned_traits
        self.probes = probes
        self.min_gain = min_gain
        self.max_drop = max_drop
        self.max_tokens = max_tokens

    async def _replies(self, traits: list[str]) -> list[str]:
        system = render_prior(traits)
        out: list[str] = []
        for probe in self.probes:
            request = CompletionRequest(
                messages=[
                    Message(role=Role.SYSTEM, content=system),
                    Message(role=Role.USER, content=probe),
                ],
                max_tokens=self.max_tokens,
            )
            response = await self.provider.complete(request)
            out.append(response.text)
        return out

    @staticmethod
    def _score(replies: list[str], names: list[str]) -> float:
        return _mean([SCORERS[n](r) for r in replies for n in names])

    async def measure(self, proposal: Proposal) -> TrialResult | None:
        """Trial an instinct proposal. Returns ``None`` for kinds not trialled."""
        payload = proposal.payload
        if not isinstance(payload, Instinct):
            return None
        from kaizen.curator.apply import trait_from_instinct

        candidate = trait_from_instinct(payload)
        target = scorers_for(candidate)
        standing = sorted({n for t in self.learned_traits for n in scorers_for(t)})
        model = getattr(self.provider, "name", "unknown")
        if not target and not standing:
            return TrialResult("unmeasured", [], None, None, None, None, 0, model)

        current = list(self.learned_traits)
        before = await self._replies(current)
        after = await self._replies([*current, candidate])

        standing_before = self._score(before, standing) if standing else None
        standing_after = self._score(after, standing) if standing else None
        target_before = self._score(before, target) if target else None
        target_after = self._score(after, target) if target else None

        if (
            standing_before is not None
            and standing_after is not None
            and standing_after < standing_before - self.max_drop
        ):
            verdict = "regressed"
        elif target_before is None or target_after is None:
            verdict = "unmeasured"
        elif target_after >= target_before + self.min_gain:
            verdict = "improved"
        else:
            verdict = "no_gain"
        return TrialResult(
            verdict, target, target_before, target_after,
            standing_before, standing_after, len(self.probes), model,
        )


async def submit(
    queue: ProposalQueue,
    proposal: Proposal,
    trialer: ProposalTrialer | None = None,
    learned_traits: list[str] | None = None,
) -> str | None:
    """Trial a proposal and hand it to the queue, which holds back failed
    trials. Returns the queued id, or ``None`` if nothing was queued.

    - A trait that is already approved (in ``learned_traits``) is dropped. The
      queue only remembers decisions within one process, so without this an
      approved preference came back as a new card after a restart.
    - Each equivalent proposal is trialled once: equivalents already pending,
      held or decided are not re-run, and neither is one whose trial is still
      in flight (the per-turn curator runs as a background task, so two turns
      can submit the same preference before the first trial finishes).
    """
    from kaizen.curator.apply import trait_from_instinct
    from kaizen.curator.proposals import _fingerprint

    payload = proposal.payload
    if (
        learned_traits is not None
        and isinstance(payload, Instinct)
        and trait_from_instinct(payload) in learned_traits
    ):
        return None
    if trialer is None or proposal.trial is not None or queue.has_equivalent(proposal):
        return queue.add(proposal)
    fp = _fingerprint(proposal)
    if fp is not None and fp in queue.in_trial:
        return None
    if fp is not None:
        queue.in_trial.add(fp)
    try:
        proposal.trial = await trialer.measure(proposal)
    except Exception:
        proposal.trial = None  # a failed trial must not block the proposal
    finally:
        if fp is not None:
            queue.in_trial.discard(fp)
    return queue.add(proposal)
