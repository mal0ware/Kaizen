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


def test_triage_review_cases_2026_12_15():
    """Ordinary messages with common words stay off the paid tier; casual
    markers no longer override hard wording or length."""
    from kaizen.orchestration.router import Difficulty

    for text in ("remind me to buy milk", "call Sue tomorrow", "she shares memes with me",
                 "css margin on the header is off", "how do i ssh into my raspberry pi",
                 "Doctor Who is on tonight", "what's a good password manager",
                 "the mole in chemistry is weird", "any stocks of oat milk left?",
                 "my dosage of vitamin d", "drop me off at the drive-in"):
        assert _tier(text) is Difficulty.EASY, text
    assert _tier("Debug why my asyncio deadlock hangs 😭") is Difficulty.HARD
    assert _tier("Analyze the trade-offs 🙏") is Difficulty.HARD
    assert _tier("x" * 700 + " lol") is Difficulty.HARD
    assert _tier("\"Compare postgres and sqlite\"") is Difficulty.HARD
    assert _tier("can I delete the production database backup") is Difficulty.HARD


def test_triage_is_linear_on_a_huge_paste():
    import time

    start = time.perf_counter()
    _tier("drop " * 20000)
    assert time.perf_counter() - start < 1.0


def test_classify_falls_back_to_rules_and_maps_probability(monkeypatch):
    from kaizen.core.models import Message, Role
    from kaizen.orchestration import classifier
    from kaizen.orchestration.router import Difficulty, Router, classify

    msg = lambda t: Message(role=Role.USER, content=t)  # noqa: E731
    monkeypatch.setattr(classifier, "frontier_probability", lambda text: None)
    assert classify(msg("Should I sell all my NVDA shares tomorrow?")) == (Difficulty.HARD, "rules")

    monkeypatch.setattr(classifier, "variant", lambda: "stakes+classifier")
    monkeypatch.setattr(classifier, "frontier_probability", lambda text: 0.1)
    assert classify(msg("how do i exit vim")) == (Difficulty.EASY, "classifier")
    assert classify(msg("x " * 100)) == (Difficulty.MODERATE, "classifier")
    assert classify(msg("rm -rf the build dir?")) == (Difficulty.HARD, "classifier")  # stakes override
    monkeypatch.setattr(classifier, "frontier_probability", lambda text: 0.9)
    assert classify(msg("hm")) == (Difficulty.HARD, "classifier")

    class P:
        def __init__(self, tier):
            self.tier, self.name = tier, str(tier)

    from kaizen.providers.base import Tier

    router = Router({t: P(t) for t in Tier}, use_classifier=False)  # type: ignore[misc]
    assert router.triage(msg("hm")) is Difficulty.EASY  # rules, classifier ignored when off


def test_weights_file_matches_the_model():
    import json

    from kaizen.orchestration.classifier import EMBED_MODEL, WEIGHTS_PATH

    data = json.loads(WEIGHTS_PATH.read_text(encoding="utf-8"))
    assert data["model"] == EMBED_MODEL and len(data["weights"]) == 384
    assert data["trained_on"] == ["routing-labelled-set", "routing-dev-set"]
