"""``python -m kaizen.evals``: run the scenario suite and print a table.

    python -m kaizen.evals                         # mock mode, every scenario once
    python -m kaizen.evals --only gate,routing     # by group or scenario id
    python -m kaizen.evals --live qwen2.5:7b-instruct --runs 3
    python -m kaizen.evals --json out.json --markdown out.md

Exit code 1 only when a scenario that is expected to pass fails (a
regression). Known gaps are printed as GAP and do not fail the run.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path

from kaizen.evals import load_scenarios
from kaizen.evals.harness import Scenario, ScenarioResult, Status, run_scenario

_FAILING = {Status.FAIL}


def _combine(scenario: Scenario, results: list[ScenarioResult]) -> tuple[Status, int, int]:
    """Fold N runs into one status plus (passes, runs)."""
    statuses = [r.status for r in results]
    if statuses[0] in (Status.NOT_BUILT, Status.SKIP):
        return statuses[0], 0, 0
    passes = sum(s in (Status.PASS, Status.FIXED) for s in statuses)
    n = len(statuses)
    if passes == n:
        status = Status.FIXED if scenario.known_gap else Status.PASS
    elif passes == 0 or scenario.known_gap:
        status = Status.GAP if scenario.known_gap else Status.FAIL
    else:
        status = Status.FAIL  # flaky on a must-pass scenario counts as failing
    return status, passes, n


def _markdown(rows: list[dict], header: dict) -> str:
    lines = [
        f"Kaizen scenario evals, {header['mode']} mode"
        + (f" ({header['model']})" if header.get("model") else "")
        + f", {header['when']}",
        "",
        "| Scenario | Group | Result | Passes | Why / note |",
        "|---|---|---|---|---|",
    ]
    for row in rows:
        why = row["known_gap"] or row["not_built"] or row["note"] or ""
        passes = f"{row['passes']}/{row['runs']}" if row["runs"] else "-"
        lines.append(
            f"| {row['title']} | {row['group']} | {row['status']} | {passes} | {why} |"
        )
    counts = header["counts"]
    lines += [
        "",
        "Totals: " + ", ".join(f"{k} {v}" for k, v in counts.items() if v),
    ]
    return "\n".join(lines) + "\n"


async def _main(args: argparse.Namespace) -> int:
    scenarios = load_scenarios()
    if args.only:
        wanted = {w.strip() for w in args.only.split(",") if w.strip()}
        scenarios = [s for s in scenarios if s.id in wanted or s.group in wanted]
    mode = "live" if args.live else "mock"

    rows: list[dict] = []
    exit_code = 0
    for scenario in scenarios:
        runs = [
            await run_scenario(scenario, mode=mode, live_model=args.live)
            for _ in range(max(1, args.runs))
        ]
        status, passes, n = _combine(scenario, runs)
        if status in _FAILING:
            exit_code = 1
        row = runs[-1].to_dict()
        row.update(status=status.value, passes=passes, runs=n)
        row["all_runs"] = [r.to_dict() for r in runs] if n > 1 else None
        rows.append(row)
        print(f"{status.value:10s} {scenario.group:9s} {scenario.id}")
        if args.verbose or status in _FAILING:
            for c in runs[-1].checks:
                print(f"    {'ok ' if c.ok else 'NO '} {c.name}: {c.detail}")
            if runs[-1].note:
                print(f"    note: {runs[-1].note}")

    counts = {s.value: sum(r["status"] == s.value for r in rows) for s in Status}
    header = {
        "mode": mode,
        "model": args.live,
        "runs_per_scenario": max(1, args.runs),
        "when": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "python": platform.python_version(),
        "counts": counts,
    }
    print()
    print(", ".join(f"{k} {v}" for k, v in counts.items() if v))
    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(
            json.dumps({"header": header, "results": rows}, indent=2), encoding="utf-8"
        )
    if args.markdown:
        Path(args.markdown).parent.mkdir(parents=True, exist_ok=True)
        Path(args.markdown).write_text(_markdown(rows, header), encoding="utf-8")
    return exit_code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kaizen.evals", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only", help="comma-separated scenario ids or groups")
    parser.add_argument("--live", metavar="MODEL",
                        help="run the LOCAL tier (and scribe) on this Ollama model")
    parser.add_argument("--runs", type=int, default=1, help="runs per scenario (default 1)")
    parser.add_argument("--json", help="write full results as JSON here")
    parser.add_argument("--markdown", help="write the summary table as Markdown here")
    parser.add_argument("-v", "--verbose", action="store_true", help="print every check")
    return asyncio.run(_main(parser.parse_args(argv)))


if __name__ == "__main__":
    sys.exit(main())
