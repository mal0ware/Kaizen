"""Daily spend cap for the paid tiers.

Each completion from a paid tier (CHEAP, FRONTIER) is costed from its token
counts and per-tier prices, and added to today's total. Once the total reaches
``daily_cap_usd`` the router stops choosing paid tiers until the next day in
the operator's time zone, and the reply says the budget was reached.

The total is an estimate: it uses the prices in Settings, not the provider's
bill, and a provider that reports no token counts (the Claude Code CLI, which
runs on a subscription) costs $0 here. It is saved to ``spend.json`` in the
state folder, so a restart does not reset it, and re-read before every check
and every addition (under a lock file), so a CLI, the daemon and the Discord
bot sharing one state folder share one total. A damaged file counts as no
spend rather than stopping the agent. No cap (None) records spend but never
blocks.
"""
from __future__ import annotations

import json
import math
import os
import time
from contextlib import contextmanager
from datetime import datetime, tzinfo
from collections.abc import Iterator
from pathlib import Path

from kaizen.providers.base import CompletionResponse, Tier

PAID_TIERS = frozenset({Tier.CHEAP, Tier.FRONTIER})
_KEEP_DAYS = 31


class SpendTracker:
    def __init__(
        self,
        daily_cap_usd: float | None,
        prices_per_mtok: dict[Tier, tuple[float, float]],
        path: str | Path | None = None,
        tz: tzinfo | None = None,
    ) -> None:
        self.daily_cap_usd = daily_cap_usd
        self.prices = prices_per_mtok
        self.path = Path(path).expanduser() if path else None
        self.tz = tz
        self._days: dict[str, float] = self._load()

    # ---------------------------------------------------------------- storage

    def _load(self) -> dict[str, float]:
        if self.path is None or not self.path.exists():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        out: dict[str, float] = {}
        for key, value in data.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
                out[str(key)] = float(value)
        return out

    @contextmanager
    def _locked(self) -> Iterator[None]:
        """A lock file shared by every process using this state folder. Waits
        up to 5 s; a lock older than 30 s is taken as left by a dead process."""
        if self.path is None:
            yield
            return
        lock = self.path.with_suffix(".lock")
        lock.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + 5
        while True:
            try:
                fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                break
            except FileExistsError:
                try:
                    if time.time() - lock.stat().st_mtime > 30:
                        lock.unlink(missing_ok=True)
                        continue
                except OSError:
                    pass
                if time.monotonic() > deadline:
                    raise TimeoutError(f"spend lock busy: {lock}") from None
                time.sleep(0.02)
        try:
            yield
        finally:
            os.close(fd)
            lock.unlink(missing_ok=True)

    def _save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(self._days, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    # ---------------------------------------------------------------- spend

    def _today(self) -> str:
        return datetime.now(self.tz).date().isoformat()

    def cost(self, tier: Tier, response: CompletionResponse) -> float:
        if tier not in PAID_TIERS:
            return 0.0
        price_in, price_out = self.prices.get(tier, (0.0, 0.0))
        return (response.input_tokens * price_in + response.output_tokens * price_out) / 1_000_000

    def record(self, tier: Tier, response: CompletionResponse) -> float:
        cost = self.cost(tier, response)
        if cost <= 0:
            return 0.0
        today = self._today()
        with self._locked():
            if self.path is not None:
                self._days = self._load()  # another process may have added
            self._days[today] = self._days.get(today, 0.0) + cost
            for day in sorted(self._days)[:-_KEEP_DAYS]:
                del self._days[day]
            self._save()
        return cost

    def spent_today(self) -> float:
        if self.path is not None:
            self._days = self._load()
        return self._days.get(self._today(), 0.0)

    def over_cap(self) -> bool:
        return self.daily_cap_usd is not None and self.spent_today() >= self.daily_cap_usd
