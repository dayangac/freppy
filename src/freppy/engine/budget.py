from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..interfaces import Worker, WorkerError, WorkerResult
from ..models import EventType, Usage
from .errors import BudgetExceeded

Emit = Callable[[EventType, dict[str, Any]], None]


# Without a price a spending cap never bites, so these hold unless other limits are given.
UNPRICED_CALLS = 200
UNPRICED_TOKENS = 2_000_000


def limits_for(
    usage: Usage, max_calls: int | None, max_tokens: int | None
) -> tuple[int | None, int | None]:
    """The limits on calls and tokens that hold for this usage."""
    if usage.unpriced and max_calls is None and max_tokens is None:
        return UNPRICED_CALLS, UNPRICED_TOKENS
    return max_calls, max_tokens


def used_up(
    usage: Usage, max_calls: int | None, max_tokens: int | None, running: int = 0
) -> str:
    """Which limit on calls or tokens is reached, or an empty text."""
    calls, tokens = limits_for(usage, max_calls, max_tokens)
    used = usage.input_tokens + usage.output_tokens
    if calls is not None and usage.calls + running >= calls:
        return f"{usage.calls + running} of {calls} calls"
    if tokens is not None and used >= tokens:
        return f"{used} of {tokens} tokens"
    return ""


class BudgetWorker:
    """Caps concurrency and spend. Calls already in flight may overshoot the cap."""

    def __init__(
        self, inner: Worker, usage: Usage, max_cost_usd: float, concurrency: int, emit: Emit, *,
        max_calls: int | None = None, max_tokens: int | None = None,
    ) -> None:  # fmt: skip
        self.max_calls, self.max_tokens = max_calls, max_tokens
        self._before = usage.model_copy()
        self._part: float | None = None
        self.usage = usage
        self.max_cost_usd = max_cost_usd
        self.refused = False
        self.capped = False
        self._start = usage.cost_usd
        self._ceiling: float | None = None
        self._reached = ""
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
        if reached := self._reached:
            return f"budget exceeded: used {reached}"
        return f"budget exceeded: spent ${self.usage.cost_usd:.4f} of ${self.max_cost_usd:.2f}"

    def share(self, part: float | None) -> None:
        """Until the next call, spend at most this part of the budget, counting earlier shares."""
        self.capped, self.refused, self._dearest = False, False, None
        self._part, self._reached = part, ""
        left = max(self.max_cost_usd - self._start, 0)
        self._ceiling = None if part is None else self._start + part * left

    def left(self) -> float:
        ceiling = self.max_cost_usd if self._ceiling is None else self._ceiling
        return max(ceiling - self.usage.cost_usd, 0)

    def _share_used(self) -> bool:
        """Whether this step has had its part of the calls or tokens."""
        if self._part is None:
            return False
        calls, tokens = limits_for(self.usage, self.max_calls, self.max_tokens)
        before = self._before.input_tokens + self._before.output_tokens
        used = self.usage.input_tokens + self.usage.output_tokens
        return any(
            limit is not None and now >= start + self._part * max(limit - start, 0)
            for limit, start, now in (
                (calls, self._before.calls, self.usage.calls + self._running),
                (tokens, before, used),
            )
        )

    def _refuse_over_budget(self) -> None:
        self._reached = used_up(self.usage, self.max_calls, self.max_tokens, self._running)
        if self._reached:
            self.refused = True
            raise BudgetExceeded(self.message())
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
        spent = self.left() <= 0 or (self._dearest or 0) > self.left() + 1e-9
        if spent or self._share_used():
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
        self.usage.unpriced += spent.unpriced
