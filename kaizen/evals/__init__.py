"""Behaviour evals for Kaizen: scenarios that check engine state, not wording.

Run ``python -m kaizen.evals`` (mock mode, no keys, no GPU) or
``python -m kaizen.evals --live qwen2.5:7b-instruct`` (LOCAL tier on Ollama).
Scenarios live in ``kaizen/evals/scenarios/*.toml``.
"""
from __future__ import annotations

import tomllib
from pathlib import Path

from kaizen.evals.harness import (
    CHECKS,
    Scenario,
    ScenarioResult,
    Status,
    run_scenario,
)

SCENARIO_DIR = Path(__file__).resolve().parent / "scenarios"


def _file_order(path: Path) -> tuple[int, str]:
    """``9-web.toml`` before ``10-factcheck.toml``: by the leading number, then name."""
    head = path.name.split("-", 1)[0]
    return (int(head) if head.isdigit() else 10**6, path.name)


def load_scenarios(directory: Path = SCENARIO_DIR) -> list[Scenario]:
    """Load every ``[[scenario]]`` from the TOML files in ``directory``, in
    file order (by leading number). Scenario ids must be unique."""
    scenarios: list[Scenario] = []
    seen: set[str] = set()
    for path in sorted(directory.glob("*.toml"), key=_file_order):
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        for raw in data.get("scenario", []):
            scenario = Scenario.from_dict(raw, path=path.name)
            if scenario.id in seen:
                raise ValueError(f"duplicate scenario id {scenario.id!r} in {path.name}")
            seen.add(scenario.id)
            for spec in scenario.checks:
                if spec.get("check") not in CHECKS:
                    raise ValueError(f"{scenario.id}: unknown check {spec.get('check')!r}")
            scenarios.append(scenario)
    by_id = {s.id: s for s in scenarios}
    for s in scenarios:
        if s.cases_from:
            if s.cases_from not in by_id:
                raise ValueError(f"{s.id}: cases_from {s.cases_from!r} not found")
            s.cases = by_id[s.cases_from].cases
    return scenarios


__all__ = [
    "CHECKS",
    "SCENARIO_DIR",
    "Scenario",
    "ScenarioResult",
    "Status",
    "load_scenarios",
    "run_scenario",
]
