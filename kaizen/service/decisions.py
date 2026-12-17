"""One path for an operator's approve/reject decision, shared by every route.

The daemon's ``/proposals/{id}/approve`` and the web client's approve button
both call :func:`decide`, so a decision made in the browser goes through the
same queue, the same :class:`~kaizen.safety.gate.ApprovalGate` and the same
apply step as ``/approve`` in the terminal. Only a person's request reaches
this function: the model has no tool that calls it.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from kaizen.curator.apply import apply_approval

if TYPE_CHECKING:
    from kaizen.bootstrap import AgentBundle
    from kaizen.curator.proposals import Proposal


def decide(bundle: AgentBundle, proposal_id: str, approve: bool) -> tuple[Proposal, str]:
    """Approve (and apply) or reject one proposal. Returns it and a short note.

    Raises ``LookupError`` for an unknown id and ``ValueError`` when the
    proposal was already decided.
    """
    proposal = bundle.queue.get(proposal_id) or bundle.gate.get(proposal_id)
    if proposal is None:
        raise LookupError(f"unknown proposal: {proposal_id}")
    if approve:
        bundle.queue.approve(proposal_id)
        note = apply_approval(
            proposal,
            bundle.learned_traits,
            bundle.skills,
            state=bundle.state,
            instincts=bundle.instincts,
        )
    else:
        bundle.queue.reject(proposal_id)
        note = f"rejected {proposal_id[:8]}"
    return proposal, note
