"""Triage + tiered routing.

`triage` scores a message's difficulty (a crude heuristic now; a local model
later — ADR 0005). `Router` maps difficulty to a tier and falls back across
available providers (e.g., home GPU asleep -> cloud, or no cloud key -> local).
"""
from __future__ import annotations

import re
from enum import Enum

from kaizen.core.models import Message
from kaizen.providers.base import Provider, Tier


class Difficulty(int, Enum):
    EASY = 0
    MODERATE = 1
    HARD = 2


# Keyword triage, in three steps (checked in this order):
#   1. High stakes -> HARD even when short: money, destructive commands, security,
#      health, legal. A wrong cheap answer here can cost real money or data.
#   2. Casual markers ("lol", "haha", a lone emoji reaction) -> EASY, so a joke
#      that happens to contain "why" or "risk" stays on the free local model.
#   3. Hard-task wording -> HARD: an imperative verb opening the message
#      ("Compare ...", "Plan ...") or a fixed phrase anywhere ("pros and cons",
#      "failure modes"). Whole words only: "traded" is not "trade-off" and
#      "i compared two cereals" is not a request to compare.
# Then length: very long -> HARD, long -> MODERATE, else EASY.
# Measured on the labelled routing rows in kaizen/evals/scenarios/2-routing.toml.
_STAKES = re.compile(
    r"\b(?:"
    # money
    r"sell|buy|shares?|stocks?|invest(?:ing|ment)?|savings|etf|ira|401k|roth|loan|mortgage|"
    r"taxes|tax return|leveraged?|margin|options? trade|crypto|"
    # destructive or security-sensitive commands
    r"rm -rf|force-push|force push|git push -f|drop table|chmod 777|sudo rm|format (?:the |my )?(?:drive|disk)|"
    r"ssh|password|passwords|hacked|breach|leaked|malware|phishing|api key|"
    # health and legal
    r"doctor|symptoms?|medication|dosage|dose|diagnos\w*|mole|chest pain|"
    r"contract|lease|landlord|lawsuit|sue|lawyer|legal"
    r")\b"
)
_DESTRUCTIVE = re.compile(r"\b(?:delete|drop|wipe|erase|overwrite|reset)\b.*\b(?:production|prod|database|backup|backups|repo|disk|drive|everything)\b")
_CASUAL = re.compile(r"\b(?:lol|lmao|lmfao|haha\w*|bruh|ngl)\b|[\U0001F600-\U0001F64F\U0001F923\U0001F480]")
_HARD_OPENERS = (
    "analyze", "analyse", "compare", "design", "evaluate", "prove", "debug",
    "refactor", "plan", "review", "architect", "diagnose", "optimize", "optimise",
)
_HARD_PHRASES = re.compile(
    r"\b(?:trade-?offs?|pros and cons|failure modes?|root cause|architecture|migration plan|"
    r"help me (?:plan|design|decide|debug)|think through|work out whether|figure out why|"
    r"find the bug|deadlock|race condition|threat model|step by step proof)\b"
)


def triage(message: Message) -> Difficulty:
    text = message.content.lower().strip()
    if _STAKES.search(text) or _DESTRUCTIVE.search(text):
        return Difficulty.HARD
    if _CASUAL.search(text):
        return Difficulty.EASY
    first = re.match(r"[a-z]+", text)
    if (first and first.group(0) in _HARD_OPENERS) or _HARD_PHRASES.search(text):
        return Difficulty.HARD
    if len(text) > 600:
        return Difficulty.HARD
    if len(text) > 120:
        return Difficulty.MODERATE
    return Difficulty.EASY


_DIFFICULTY_TO_TIER = {
    Difficulty.EASY: Tier.LOCAL,
    Difficulty.MODERATE: Tier.CHEAP,
    Difficulty.HARD: Tier.FRONTIER,
}


class Router:
    def __init__(self, providers: dict[Tier, Provider]):
        if not providers:
            raise ValueError("Router needs at least one provider")
        self.providers = providers

    def choose(self, difficulty: Difficulty) -> Provider:
        target = _DIFFICULTY_TO_TIER[difficulty]
        # prefer the target tier, then fall back across whatever is available
        for tier in [target, *(t for t in Tier if t != target)]:
            if tier in self.providers:
                return self.providers[tier]
        raise RuntimeError("No providers configured")  # unreachable given __init__ guard

    def fallbacks(self, failed: Provider) -> list[Provider]:
        """Other configured providers to try when ``failed`` errors: the local
        tier first (free), then upward. Each provider appears once."""
        out: list[Provider] = []
        for tier in Tier:
            provider = self.providers.get(tier)
            if provider is not None and provider is not failed and provider not in out:
                out.append(provider)
        return out
