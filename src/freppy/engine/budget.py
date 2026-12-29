from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..interfaces import Worker, WorkerError, WorkerResult
from ..models import EventType, Usage
from .errors import BudgetExceeded

Emit = Callable[[EventType, dict[str, Any]], None]


class BudgetWorker:
    """Caps concurrency and spend. Calls already in flight may overshoot the cap."""

    def __init__(
        self, inner: Worker, usage: Usage, max_cost_usd: float, concurrency: int, emit: Emit
    ) -> None:
        self.usage = usage
        self.max_cost_usd = max_cost_usd
        self.refused = False
        self.capped = False
        self._start = usage.cost_usd
        self._ceiling: float | None = None
        self._dearest: float | None = None
        self._running = 0
        self._ended = asyncio.Event()
        self._inner = inner
        self._slots = asyncio.Semaphore(concurrency)
        self._emit = emit
        self._failed: dict[str, str] = {}

    @property
    def exceeded(self) -> bool:
        return self.refused or self.usage.cost_usd > self.max_cost_usd

    def message(self) -> str:
        return f"budget exceeded: spent ${self.usage.cost_usd:.4f} of ${self.max_cost_usd:.2f}"

    def share(self, part: float | None) -> None:
        """Until the next call, spend at most this part of the budget, counting earlier shares."""
        self.capped, self.refused, self._dearest = False, False, None
        left = max(self.max_cost_usd - self._start, 0)
        self._ceiling = None if part is None else self._start + part * left

    def left(self) -> float:
        ceiling = self.max_cost_usd if self._ceiling is None else self._ceiling
        return max(ceiling - self.usage.cost_usd, 0)

    def _refuse_over_budget(self) -> None:
        if self.exceeded or self.usage.cost_usd >= self.max_cost_usd:
            self.refused = True
            raise BudgetExceeded(self.message())

    async def _fit_share(self) -> None:
        # The first call runs alone, because its price is the only guide to what the rest cost.
        while self._running and (
            self._dearest is None or self._dearest * (self._running + 1) > self.left() + 1e-9
        ):
            await self._ended.wait()
        self._refuse_over_budget()
        if self.left() <= 0 or (self._dearest or 0) > self.left() + 1e-9:
            self.capped = True
            raise BudgetExceeded("not read, because the budget of this step was used up")

    def take_failures(self) -> dict[str, str]:
        """Labels whose last call failed since the previous call to this method."""
        failed, self._failed = self._failed, {}
        return failed

    async def run(
        self,
        prompt: str,
        schema: dict[str, Any],
        *,
        system: str = "",
        files: list[Path] | None = None,
        label: str = "",
    ) -> WorkerResult:
        async with self._slots:
            self._refuse_over_budget()
            if self._ceiling is not None:
                await self._fit_share()
            self._running += 1
            self._emit(EventType.worker_started, {"label": label})
            spent, error = Usage(), None
            try:
                result = await self._inner.run(
                    prompt, schema, system=system, files=files, label=label
                )
                spent = result.usage
                self._failed.pop(label, None)
                return result
            except asyncio.CancelledError:
                error = "cancelled"
                raise
            except Exception as exc:
                error = str(exc) or type(exc).__name__
                spent = getattr(exc, "usage", None) or spent
                self._failed[label] = error
                if isinstance(exc, WorkerError):
                    raise
                raise WorkerError(error) from exc
            finally:
                self._running -= 1
                self._charge(spent)
                self._dearest = max(self._dearest or 0, spent.cost_usd)
                ended, self._ended = self._ended, asyncio.Event()
                ended.set()
                data = {"label": label, "usage": spent.model_dump()}
                self._emit(EventType.worker_finished, data | ({"error": error} if error else {}))

    def _charge(self, spent: Usage) -> None:
        self.usage.input_tokens += spent.input_tokens
        self.usage.output_tokens += spent.output_tokens
        self.usage.cost_usd += spent.cost_usd
        self.usage.calls += max(spent.calls, 1)
