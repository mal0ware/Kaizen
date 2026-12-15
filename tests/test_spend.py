"""Daily spend cap (eval row budget-cap, built 2026-12-15)."""
from __future__ import annotations

from kaizen.orchestration.router import Difficulty, Router
from kaizen.orchestration.spend import SpendTracker
from kaizen.providers.base import CompletionResponse, Tier

PRICES = {Tier.CHEAP: (1.0, 5.0), Tier.FRONTIER: (5.0, 25.0)}


class P:
    def __init__(self, tier: Tier) -> None:
        self.tier, self.name = tier, tier.name.lower()


def resp(tokens: int) -> CompletionResponse:
    return CompletionResponse(text="x", input_tokens=tokens, output_tokens=tokens)


def test_cost_counts_paid_tiers_only():
    s = SpendTracker(1.0, PRICES)
    assert s.cost(Tier.LOCAL, resp(10**6)) == 0.0
    assert s.cost(Tier.FRONTIER, resp(10**6)) == 30.0
    assert s.record(Tier.CHEAP, resp(100_000)) == 0.6
    assert not s.over_cap()
    s.record(Tier.CHEAP, resp(100_000))
    assert s.over_cap()


def test_no_cap_records_but_never_blocks():
    s = SpendTracker(None, PRICES)
    s.record(Tier.FRONTIER, resp(10**7))
    assert s.spent_today() > 0 and not s.over_cap()


def test_spend_survives_restart_and_resets_next_day(tmp_path, monkeypatch):
    path = tmp_path / "spend.json"
    SpendTracker(1.0, PRICES, path).record(Tier.FRONTIER, resp(100_000))
    again = SpendTracker(1.0, PRICES, path)
    assert again.over_cap()
    monkeypatch.setattr(again, "_today", lambda: "2099-01-01")
    assert not again.over_cap()


def test_router_degrades_to_local_and_keeps_paid_tier_without_a_free_one():
    spend = SpendTracker(0.0, PRICES)  # a $0 cap: paid tiers are always over
    router = Router({t: P(t) for t in Tier}, spend=spend)  # type: ignore[misc]
    assert router.capped(Difficulty.HARD)
    assert router.choose(Difficulty.HARD).tier is Tier.LOCAL
    assert all(p.tier is Tier.LOCAL for p in router.fallbacks(P(Tier.FRONTIER)))  # type: ignore[arg-type]
    paid_only = Router({Tier.FRONTIER: P(Tier.FRONTIER)}, spend=spend)  # type: ignore[dict-item]
    assert not paid_only.capped(Difficulty.HARD)
    assert paid_only.choose(Difficulty.HARD).tier is Tier.FRONTIER


def test_two_processes_share_one_total(tmp_path):
    """Review finding 2026-12-15: each tracker kept its own copy and the last
    write won. CLI, daemon and Discord each build one on the same file."""
    path = tmp_path / "spend.json"
    a = SpendTracker(1.0, PRICES, path)
    b = SpendTracker(1.0, PRICES, path)
    a.record(Tier.FRONTIER, resp(25_000))  # $0.75
    b.record(Tier.FRONTIER, resp(25_000))  # $0.75
    assert round(a.spent_today(), 2) == 1.5 and a.over_cap() and b.over_cap()
    assert not path.with_suffix(".lock").exists()


def test_damaged_file_counts_as_no_spend(tmp_path):
    path = tmp_path / "spend.json"
    for text in ('{"2026-12-15": null}', '"abc"', "[1]", "{not json", '{"2099-01-01": NaN}'):
        path.write_text(text, encoding="utf-8")
        s = SpendTracker(1.0, PRICES, path)
        assert s.spent_today() == 0.0
        s.record(Tier.FRONTIER, resp(1000))  # still writable afterwards


def test_failed_save_does_not_lose_the_reply(tmp_path, monkeypatch):
    import asyncio

    from kaizen.core.context import ContextEngine
    from kaizen.core.loop import AgentLoop
    from kaizen.core.models import Message, Role, Session
    from kaizen.memory.inmemory import InMemoryStore
    from kaizen.tools.base import ToolRegistry

    class Paid:
        tier, name = Tier.FRONTIER, "paid"

        async def complete(self, request):
            return resp(1000)

    spend = SpendTracker(None, PRICES, tmp_path / "spend.json")
    monkeypatch.setattr(spend, "_save", lambda: (_ for _ in ()).throw(OSError("disk full")))
    loop = AgentLoop(Router({Tier.FRONTIER: Paid()}, spend=spend), ContextEngine(InMemoryStore()), ToolRegistry())  # type: ignore[dict-item]
    reply = asyncio.run(loop.handle(Session(), Message(role=Role.USER, content="hi")))
    assert reply.content == "x"
