from kaizen.core.models import Message, Role
from kaizen.orchestration.router import Difficulty, Router, triage
from kaizen.providers.base import Tier
from kaizen.providers.mock import MockProvider


def test_triage_easy():
    assert triage(Message(role=Role.USER, content="hi there")) == Difficulty.EASY


def test_triage_hard_on_keyword():
    assert triage(Message(role=Role.USER, content="analyze this trade risk")) == Difficulty.HARD


def test_router_picks_target_tier():
    mock = MockProvider()
    router = Router({Tier.LOCAL: mock, Tier.FRONTIER: mock})
    assert router.choose(Difficulty.EASY) is mock


def test_router_falls_back_when_tier_missing():
    mock = MockProvider()
    router = Router({Tier.LOCAL: mock})  # no cloud/frontier available
    # HARD wants FRONTIER, but only LOCAL exists -> fall back to LOCAL
    assert router.choose(Difficulty.HARD) is mock


def test_fallbacks_skip_failed_and_start_local():
    from kaizen.providers.base import Tier
    from kaizen.providers.mock import MockProvider

    local, cheap, frontier = MockProvider(), MockProvider(), MockProvider()
    router = Router({Tier.LOCAL: local, Tier.CHEAP: cheap, Tier.FRONTIER: frontier})
    assert router.fallbacks(frontier) == [local, cheap]
    assert router.fallbacks(local) == [cheap, frontier]


def _tier(text: str):
    from kaizen.core.models import Message, Role
    from kaizen.orchestration.router import triage

    return triage(Message(role=Role.USER, content=text))


def test_triage_stakes_beat_shortness_and_casual_beats_hints():
    from kaizen.orchestration.router import Difficulty

    assert _tier("Should I sell all my NVDA shares tomorrow?") is Difficulty.HARD
    assert _tier("rm -rf that folder lol?") is Difficulty.HARD  # stakes win over casual
    assert _tier("whyyy lol") is Difficulty.EASY
    assert _tier("I traded my old monitor for a keyboard") is Difficulty.EASY
    assert _tier("i compared two cereals today") is Difficulty.EASY
    assert _tier("Compare pgvector and sqlite-vec") is Difficulty.HARD
    assert _tier("what are the trade-offs here") is Difficulty.HARD
