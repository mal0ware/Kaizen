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
