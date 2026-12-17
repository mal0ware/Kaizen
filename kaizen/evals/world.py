"""World-awareness eval steps and checks (ADR 0011).

Steps (``op`` values the harness hands to :func:`world_step`):

- ``world_feed``: point the watcher at fixture feed files
  (``files = ["news.xml", ...]``, from ``kaizen/evals/fixtures/world``). Files
  on disk only; nothing is fetched.
- ``world_tick``: run one world pass at ``at`` (ISO time). The "don't
  interrupt" check reads the embedded operator conversation.

Checks: ``proactive_count``, ``proactive_texts`` (contains / excludes over
every proposed message) and ``upcoming_block`` (contains / excludes over the
"Coming up" block of the last chat request). With world awareness off the
steps do nothing, so the checks see an empty queue and no block.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from kaizen.core.models import Role
from kaizen.evals.harness import CheckResult, _contains_excludes, _r, _system_part, check
from kaizen.world.feed import FileFeedSource
from kaizen.world.watcher import COMING_UP_PREFIX

if TYPE_CHECKING:
    from kaizen.evals.harness import Run

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "world"


def _at(step: dict) -> datetime:
    return datetime.fromisoformat(step["at"].replace("Z", "+00:00"))


async def world_step(run: Run, step: dict) -> None:
    world = run.bundle.world
    if world is None:
        return
    op = step["op"]
    if op == "world_feed":
        world.watcher.sources = [FileFeedSource(FIXTURES / name) for name in step["files"]]
    elif op == "world_tick":
        session = run.bundle.session
        world.watcher.recent = lambda: [m for m in session.messages[-20:]
                                        if m.role is Role.USER]
        await world.watcher.tick(_at(step))
    else:
        raise ValueError(f"unknown step op: {op}")


def _proposed(run: Run) -> list[str]:
    world = run.bundle.world
    return [m.text for m in world.queue.proposed()] if world is not None else []


@check("proactive_count")
def _proactive_count(run: Run, arg: dict) -> CheckResult:
    texts = _proposed(run)
    return _r("proactive_count", len(texts) == arg["n"],
              f"{len(texts)} proposed, want {arg['n']}: {texts}")


@check("proactive_texts")
def _proactive_texts(run: Run, arg: dict) -> CheckResult:
    return _contains_excludes("proactive_texts", " | ".join(_proposed(run)), arg,
                              "(nothing proposed)")


@check("upcoming_block")
def _upcoming_block(run: Run, arg: dict) -> CheckResult:
    requests = run.chat_requests()
    block = _system_part(requests[-1] if requests else None, COMING_UP_PREFIX)
    return _contains_excludes("upcoming_block", block, arg, "(no coming-up block)")
