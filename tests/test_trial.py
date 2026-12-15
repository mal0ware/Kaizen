"""Proposal trials: scorers, verdicts, queue hold-back, persistence."""
from __future__ import annotations

from kaizen.core.models import Role
from kaizen.curator.instinct import Instinct
from kaizen.curator.proposals import Proposal, ProposalQueue
from kaizen.curator.trial import (
    ProposalTrialer,
    TrialResult,
    score_brevity,
    score_no_preamble,
    scorers_for,
    submit,
)
from kaizen.providers.base import CompletionRequest, CompletionResponse, Tier
from kaizen.safety.gate import ApprovalGate
from kaizen.state import serde


class StyleProvider:
    """Long, preamble-led replies unless the learned voice mentions 'short'."""

    name = "style"
    tier = Tier.LOCAL

    def __init__(self) -> None:
        self.calls = 0

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        self.calls += 1
        system = request.messages[0].content if request.messages[0].role is Role.SYSTEM else ""
        voice = system.partition("Learned voice:")[2]
        if "short" in voice:
            return CompletionResponse(text="Two copies, one off-site.")
        return CompletionResponse(text="Sure! " + "word " * 120)


def _proposal(action: str) -> Proposal:
    inst = Instinct(trigger=action.split()[0], action=action, confidence=0.6)
    return Proposal(kind="instinct", payload=inst, rationale="test", confidence=0.6)


def test_scorers():
    assert score_brevity("one two three") == 1.0
    assert score_brevity("w " * 120) == 0.0
    assert 0.0 < score_brevity("w " * 60) < 1.0
    assert score_no_preamble("Sure! here you go") == 0.0
    assert score_no_preamble("**Great question** — ...") == 0.0  # markdown does not hide it
    assert score_no_preamble("great question: it depends") == 0.0
    assert score_no_preamble("Back it up twice.") == 1.0


def test_scorers_for_trait_wording():
    assert scorers_for("prefer short answers with no preamble") == ["brevity", "no_preamble"]
    assert scorers_for("likes jazz") == []


async def test_improving_trait_is_measured_and_kept():
    provider = StyleProvider()
    trialer = ProposalTrialer(provider, learned_traits=[])
    result = await trialer.measure(_proposal("prefer short answers"))
    assert result is not None and result.verdict == "improved"
    assert result.target_before == 0.0 and result.target_after == 1.0
    assert provider.calls == 10  # 5 probes x 2 arms


async def test_ignored_trait_is_held():
    class Ignores(StyleProvider):
        async def complete(self, request):
            return CompletionResponse(text="Sure! " + "word " * 120)

    queue = ProposalQueue(gate=ApprovalGate())
    proposal = _proposal("prefer short answers")
    await submit(queue, proposal, ProposalTrialer(Ignores(), learned_traits=[]))
    assert queue.pending() == []
    assert [p.trial.verdict for p in queue.held()] == ["no_gain"]


async def test_unscored_trait_passes_through_labelled():
    queue = ProposalQueue(gate=ApprovalGate())
    provider = StyleProvider()
    await submit(queue, _proposal("likes jazz"), ProposalTrialer(provider, learned_traits=[]))
    [pending] = queue.pending()
    assert pending.trial.verdict == "unmeasured"
    assert provider.calls == 0  # nothing to score, nothing run


async def test_trial_runs_once_per_equivalent_proposal():
    queue = ProposalQueue(gate=ApprovalGate())
    provider = StyleProvider()
    trialer = ProposalTrialer(provider, learned_traits=[])
    for _ in range(3):
        await submit(queue, _proposal("prefer short answers"), trialer)
    assert len(queue.pending()) == 1
    assert provider.calls == 10


async def test_failing_provider_does_not_block_proposal():
    class Broken(StyleProvider):
        async def complete(self, request):
            raise RuntimeError("ollama down")

    queue = ProposalQueue(gate=ApprovalGate())
    await submit(queue, _proposal("prefer short answers"), ProposalTrialer(Broken(), []))
    [pending] = queue.pending()
    assert pending.trial is None


def test_decided_proposal_not_requeued():
    queue = ProposalQueue(gate=ApprovalGate())
    first = _proposal("prefer short answers")
    queue.add(first)
    queue.reject(first.id)
    again = _proposal("prefer short answers")
    assert queue.has_equivalent(again)
    assert queue.add(again) == first.id
    assert queue.pending() == []


def test_trial_survives_serde_roundtrip():
    proposal = _proposal("prefer short answers")
    proposal.trial = TrialResult("improved", ["brevity"], 0.2, 0.9, None, None, 5, "m")
    back = serde.proposal_from_dict(serde.proposal_to_dict(proposal))
    assert back.trial == proposal.trial
    assert "0.20 -> 0.90" in back.trial.summary()
    legacy = serde.proposal_to_dict(proposal)
    legacy.pop("trial")  # files written before trials existed
    assert serde.proposal_from_dict(legacy).trial is None
