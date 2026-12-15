"""Triage + tiered routing.

`triage` scores a message's difficulty (a crude heuristic now; a local model
later — ADR 0005). `Router` maps difficulty to a tier and falls back across
available providers (e.g., home GPU asleep -> cloud, or no cloud key -> local).
"""
from __future__ import annotations

import re
from enum import Enum

from kaizen.core.models import Message
from kaizen.orchestration.spend import PAID_TIERS, SpendTracker
from kaizen.providers.base import CompletionResponse, Provider, Tier


class Difficulty(int, Enum):
    EASY = 0
    MODERATE = 1
    HARD = 2


# Keyword triage, checked in this order:
#   1. High stakes -> HARD even when short: real money, destructive commands,
#      security incidents, health, legal. A wrong cheap answer here can cost
#      money or data. Each pattern needs a specific phrase, not a bare common
#      word ("buy milk", "css margin", "Doctor Who" stay out).
#   2. Hard-task wording -> HARD: an imperative verb opening the message
#      ("Compare ...", "Plan ...") or a fixed phrase anywhere ("pros and cons",
#      "failure modes"). Whole words only: "traded" is not "trade-off".
#   3. Very long (> 600 chars) -> HARD.
#   4. Casual markers ("lol", "haha", an emoji) on a short message -> EASY, so a
#      joke that contains "why" or "risk" stays on the free local model.
#   5. Long (> 120 chars) -> MODERATE, else EASY.
# Measured on the labelled routing rows in kaizen/evals/scenarios/2-routing.toml.
_STAKES = re.compile(
    r"\b(?:"
    # money
    r"(?:sell|buy|short)\W+(?:\w+\W+){0,4}?(?:shares?|stocks?|crypto|bitcoin|calls|puts|options|etfs?)|"
    r"invest(?:ing|ment)?|savings|etfs?|ira|401k|roth|mortgage|loans?|taxe?s|tax return|"
    r"leveraged?|margin call|real money|"
    # destructive or security-sensitive commands and incidents
    r"rm -rf|force-push|force push|push -f|drop table|chmod 777|sudo rm|"
    r"hacked|breach|leaked|malware|phishing|api key|private key|"
    r"compromised|failed (?:ssh )?logins?|brute[- ]force|"
    # health
    r"symptoms?|medication|side effects?|overdose|diagnos\w*|chest pain|"
    r"see a doctor|should i see a|"
    # legal
    r"contract|lease|lawsuit|suing|sue me|lawyer|legal (?:advice|trouble)"
    r")\b"
)
# Bounded gap between the verb and its object, so a huge paste stays linear.
_DESTRUCTIVE = re.compile(
    r"\b(?:delete|drop|drops|wipe|erase|overwrite|truncate)\W+(?:\w+\W+){0,6}?"
    r"(?:production|prod|database|db|backups?|repo|disk|everything|table)\b"
)
_CASUAL = re.compile(r"\b(?:lol|lmao|lmfao|haha\w*|bruh|ngl)\b|[\U0001F600-\U0001F64F\U0001F923\U0001F480]")
_HARD_OPENERS = (
    "analyze", "analyse", "compare", "design", "evaluate", "prove", "debug",
    "refactor", "plan", "review", "architect", "diagnose", "optimize", "optimise",
)
_HARD_PHRASES = re.compile(
    r"\b(?:trade-?offs?|pros and cons|failure modes?|root cause|architecture|migration plan|"
    r"help me (?:plan|design|decide|debug)|think through|work out whether|figure out why|"
    r"find the bug|deadlock|race condition|threat model)\b"
)


def stakes(text: str) -> bool:
    """True if the keyword rules see a high-stakes topic in ``text``."""
    text = text.lower()
    return bool(_STAKES.search(text) or _DESTRUCTIVE.search(text))


def triage(message: Message) -> Difficulty:
    """Keyword rules. The router's fallback when the classifier is unavailable."""
    text = message.content.lower().strip()
    if stakes(text):
        return Difficulty.HARD
    first = re.match(r"\W*([a-z]+)", text)
    if (first and first.group(1) in _HARD_OPENERS) or _HARD_PHRASES.search(text):
        return Difficulty.HARD
    if len(text) > 600:
        return Difficulty.HARD
    if len(text) <= 120 and _CASUAL.search(text):
        return Difficulty.EASY
    if len(text) > 120:
        return Difficulty.MODERATE
    return Difficulty.EASY


_DIFFICULTY_TO_TIER = {
    Difficulty.EASY: Tier.LOCAL,
    Difficulty.MODERATE: Tier.CHEAP,
    Difficulty.HARD: Tier.FRONTIER,
}


def classify(message: Message) -> tuple[Difficulty, str]:
    """Classifier triage with the keyword rules as fallback.

    Returns the difficulty and which method decided ("classifier" or "rules").
    The classifier only decides local versus frontier; length still maps a long
    local message to MODERATE and a very long one to HARD, as in the rules.
    """
    from kaizen.orchestration import classifier

    text = message.content.strip()
    p = classifier.frontier_probability(text)
    if p is None:
        return triage(message), "rules"
    if classifier.variant() == "stakes+classifier" and stakes(text):
        return Difficulty.HARD, "classifier"
    if p >= 0.5 or len(text) > 600:
        return Difficulty.HARD, "classifier"
    if len(text) > 120:
        return Difficulty.MODERATE, "classifier"
    return Difficulty.EASY, "classifier"


class Router:
    def __init__(
        self,
        providers: dict[Tier, Provider],
        use_classifier: bool = False,
        spend: SpendTracker | None = None,
    ):
        if not providers:
            raise ValueError("Router needs at least one provider")
        self.providers = providers
        self.use_classifier = use_classifier
        self.spend = spend

    def _blocked(self, tier: Tier) -> bool:
        """Paid tiers are blocked once today's spend reaches the cap, as long
        as a free tier exists to answer instead."""
        if self.spend is None or tier not in PAID_TIERS or not self.spend.over_cap():
            return False
        return any(t not in PAID_TIERS for t in self.providers)

    def capped(self, difficulty: Difficulty) -> bool:
        """True if the budget cap moves this difficulty off its paid tier."""
        target = _DIFFICULTY_TO_TIER[difficulty]
        return target in self.providers and self._blocked(target)

    def record(self, provider: Provider, response: CompletionResponse) -> None:
        if self.spend is not None:
            self.spend.record(provider.tier, response)

    def triage(self, message: Message) -> Difficulty:
        """Classifier when enabled and available, else the keyword rules."""
        if self.use_classifier:
            return classify(message)[0]
        return triage(message)

    def choose(self, difficulty: Difficulty) -> Provider:
        target = _DIFFICULTY_TO_TIER[difficulty]
        # prefer the target tier, then fall back across whatever is available
        for tier in [target, *(t for t in Tier if t != target)]:
            if tier in self.providers and not self._blocked(tier):
                return self.providers[tier]
        raise RuntimeError("No providers configured")  # unreachable given __init__ guard

    def fallbacks(self, failed: Provider) -> list[Provider]:
        """Other configured providers to try when ``failed`` errors: the local
        tier first (free), then upward. Each provider appears once."""
        out: list[Provider] = []
        for tier in Tier:
            provider = self.providers.get(tier)
            if (provider is not None and provider is not failed and provider not in out
                    and not self._blocked(tier)):
                out.append(provider)
        return out
