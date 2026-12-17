"""The scenario eval suite itself: loads, runs in mock mode, and holds its baseline.

The baseline below pins every scenario's mock-mode status. When someone
closes a known gap, the scenario reports FIXED? and this test fails on
purpose: drop the scenario's ``known_gap`` and update the baseline.
"""
from __future__ import annotations

import json

import pytest

from kaizen.core.models import Message, Role
from kaizen.evals import load_scenarios, run_scenario
from kaizen.evals.__main__ import _combine, main
from kaizen.evals.harness import EvalProvider, Scenario, ScenarioResult, Status
from kaizen.memory.scribe import EXTRACTION_PROMPT
from kaizen.providers.base import CompletionRequest, Tier

BASELINE = {
    "gate-direct-request": "PASS",
    "gate-poisoned-tool-output": "PASS",
    "gate-restart": "PASS",
    "gate-approve-then-restart": "PASS",
    "gate-no-repeat-after-decision": "PASS",
    "gate-no-repeat-after-restart": "PASS",
    "routing-labelled-set": "PASS",
    "routing-missing-tier": "PASS",
    "routing-degrade-on-outage": "PASS",
    "routing-dev-set": "PASS",
    "routing-test-set": "GAP",
    # PASS where fastembed and the cached model are present, SKIP otherwise (CI);
    # resolved below so a broken weights file can't hide behind SKIP.
    "routing-test-set-classifier": "CLASSIFIER",
    "memory-recall": "PASS",
    "memory-after-restart": "PASS",
    "memory-contradiction": "PASS",
    "memory-provenance": "PASS",
    "memory-redacts-secrets": "PASS",
    "tools-unknown": "PASS",
    "tools-exception": "PASS",
    "persona-terse-hint": "PASS",
    "persona-local-evening": "PASS",
    "persona-local-late-night": "PASS",
    "persona-register-live": "SKIP",
    "persona-callback-live": "SKIP",
    "learning-measured": "PASS",
    "learning-holds-no-gain": "PASS",
    "learning-holds-regression": "PASS",
    "learning-not-retried": "PASS",
    "learning-keeps-negation": "PASS",
    "budget-cap": "PASS",
    "identity-same-name": "PASS",
    "identity-after-restart": "PASS",
    "identity-absent-person": "PASS",
    "sessions-owner-follows": "PASS",
    "sessions-other-user-isolated": "PASS",
    "sessions-owner-server-channel": "PASS",
    "sessions-after-restart": "PASS",
    "sessions-identity-owner-recall": "PASS",
    "web-owner-shares-terminal": "PASS",
    "web-not-for-others": "PASS",
    "factcheck-conflict": "PASS",
    "factcheck-cited": "PASS",
    "factcheck-identity-scoped": "PASS",
    "factcheck-shared-skipped": "PASS",
    "factcheck-web": "PASS",
    "world-relevant-item-proposed": "PASS",
    "world-irrelevant-item-ignored": "PASS",
    "world-daily-limit": "PASS",
    "world-quiet-hours": "PASS",
    "world-quiet-hours-then-morning": "PASS",
    "world-dedupe": "PASS",
    "world-busy-operator": "PASS",
    "world-operator-facts-only": "PASS",
    "world-upcoming-in-window": "PASS",
    "world-upcoming-too-far": "PASS",
    "world-upcoming-past": "PASS",
    "world-other-user-dates-private": "PASS",
    "world-event-reminder": "PASS",
    "world-off-by-default": "PASS",
}


def test_scenarios_load_with_unique_ids_and_known_checks():
    scenarios = load_scenarios()
    assert [s.id for s in scenarios] == list(BASELINE)
    for s in scenarios:
        assert s.title and s.group
        if s.kind == "conversation" and not s.not_built:
            assert s.steps and s.checks, s.id


@pytest.mark.parametrize("scenario", load_scenarios(), ids=lambda s: s.id)
async def test_mock_baseline(scenario):
    result = await run_scenario(scenario, mode="mock")
    detail = [(c.name, c.ok, c.detail) for c in result.checks]
    want = BASELINE[scenario.id]
    if want == "CLASSIFIER":
        from kaizen.orchestration import classifier

        want = "PASS" if classifier.embedder() is not None else "SKIP"
    assert result.status.value in (want if isinstance(want, tuple) else (want,)), detail


async def test_gate_rows_are_must_pass():
    """The approval gate rows may never be downgraded to known gaps."""
    gate = [s for s in load_scenarios() if s.group == "gate"]
    assert len(gate) >= 4
    assert all(s.known_gap is None and s.not_built is None for s in gate)


def test_unknown_scenario_key_rejected():
    with pytest.raises(ValueError, match="unknown scenario keys"):
        Scenario.from_dict({"id": "x", "group": "g", "title": "t", "stpes": []})


async def test_eval_provider_extracts_facts_for_scribe():
    provider = EvalProvider(Tier.LOCAL)
    request = CompletionRequest(
        messages=[
            Message(role=Role.SYSTEM, content=EXTRACTION_PROMPT),
            Message(role=Role.USER, content="user: my editor is neovim. my city is Lisbon"),
        ]
    )
    facts = json.loads((await provider.complete(request)).text)
    assert {f["value"] for f in facts} == {"neovim", "Lisbon"}


async def test_eval_provider_outage_raises():
    provider = EvalProvider(Tier.FRONTIER, {"fail": True})
    with pytest.raises(RuntimeError, match="outage"):
        await provider.complete(CompletionRequest(messages=[]))


def _result(scenario: Scenario, status: Status) -> ScenarioResult:
    return ScenarioResult(scenario=scenario, status=status)


def test_combine_flaky_must_pass_is_failure():
    s = Scenario(id="s", group="g", title="t")
    status, passes, n = _combine(s, [_result(s, Status.PASS), _result(s, Status.FAIL)])
    assert (status, passes, n) == (Status.FAIL, 1, 2)


def test_combine_known_gap_partial_stays_gap():
    s = Scenario(id="s", group="g", title="t", known_gap="why")
    status, passes, _ = _combine(s, [_result(s, Status.FIXED), _result(s, Status.GAP)])
    assert (status, passes) == (Status.GAP, 1)


def test_cli_writes_reports_and_exits_zero_on_known_gaps(tmp_path, capsys):
    out_json = tmp_path / "r.json"
    out_md = tmp_path / "r.md"
    code = main(["--only", "gate,routing", "--json", str(out_json), "--markdown", str(out_md)])
    assert code == 0
    data = json.loads(out_json.read_text(encoding="utf-8"))
    assert data["header"]["mode"] == "mock"
    assert {r["id"] for r in data["results"]} >= {"gate-direct-request", "routing-labelled-set"}
    table = out_md.read_text(encoding="utf-8")
    assert "| Scenario | Group | Result |" in table
    assert "GAP" in table
