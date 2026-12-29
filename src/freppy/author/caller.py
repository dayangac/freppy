from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ValidationError

from ..engine.errors import BudgetExceeded
from ..interfaces import Worker, WorkerError
from ..models import Usage
from . import prompts
from .errors import AuthorStop

Emit = Callable[..., None]
STOPPED = "author.stopped"


class Metered:
    """A worker for another module, whose calls count towards this build."""

    def __init__(self, caller: Caller, step: str) -> None:
        self._caller, self._step = caller, step

    async def run(self, prompt, schema, *, system="", files=None, label=""):
        return await self._caller._call(
            self._step, prompt, schema, system, files=files, label=label
        )


class Caller:
    """Asks the model for data, checks the answer, and sends precise errors back."""

    def __init__(
        self, worker: Worker, emit: Emit, *, max_calls: int, max_cost_usd: float | None,
        tries: int, stop: Callable[[], bool] = lambda: False,
    ) -> None:  # fmt: skip
        self.usage = Usage()
        self._worker = worker
        self._emit = emit
        self._max_calls = max_calls
        self._max_cost = max_cost_usd
        self._tries = tries
        self._stop = stop

    def _refuse(self) -> None:
        if self._stop():
            raise AuthorStop(STOPPED, "Stopped before any candidate was built")
        if self.usage.calls >= self._max_calls:
            raise AuthorStop("author.budget", "Budget used up", f"{self.usage.calls} model calls")
        if self._max_cost is not None and self.usage.cost_usd >= self._max_cost:
            raise AuthorStop(
                "author.budget",
                "Budget used up",
                f"spent ${self.usage.cost_usd:.4f} of ${self._max_cost:.2f}",
            )

    async def _call(self, step: str, prompt: str, schema: dict, system: str, **more) -> Any:
        self._refuse()
        self._emit("model_started", step=step)
        began, spent, error = time.monotonic(), Usage(), None
        try:
            more.setdefault("label", f"author.{step}")
            result = await self._worker.run(prompt, schema, system=system, **more)
            spent = result.usage
            return result
        except asyncio.CancelledError:
            error = "cancelled"
            raise
        except Exception as e:
            error = str(e) or type(e).__name__
            spent = getattr(e, "usage", None) or spent
            raise
        finally:
            for name in ("input_tokens", "output_tokens", "cost_usd", "unpriced"):
                setattr(self.usage, name, getattr(self.usage, name) + getattr(spent, name))
            self.usage.calls += max(spent.calls, 1)
            self._emit(
                "model_finished",
                step=step,
                seconds=round(time.monotonic() - began, 2),
                usage=spent.model_dump(),
                error=error,
            )

    async def ask[M: BaseModel](
        self,
        step: str,
        prompt: str,
        reply: type[M],
        check: Callable[[M], list[str]] = lambda _: [],
        system: str = prompts.SYSTEM,
    ) -> M:
        """A reply that passes `check`, or AuthorStop once the tries are used up."""
        text, problems = prompt, ["no reply"]
        for attempt in range(1, self._tries + 1):
            previous = None
            try:
                previous = (await self._call(step, text, reply.model_json_schema(), system)).data
                parsed = reply.model_validate(previous)
                problems = check(parsed)
                if not problems:
                    return parsed
            except BudgetExceeded as e:
                raise AuthorStop("author.budget", "Budget used up", str(e)) from None
            except ValidationError as e:
                problems = [
                    f"{'.'.join(map(str, p['loc'])) or 'reply'}: {p['msg']}" for p in e.errors()
                ]
            except WorkerError as e:
                problems = [str(e)]
            self._emit("retry", step=step, attempt=attempt, errors=problems[:30])
            text = prompt + prompts.retry(previous if isinstance(previous, dict) else None, problems)
        raise AuthorStop(
            f"author.{step}",
            f"The {step} step gave no usable answer in {self._tries} tries",
            "; ".join(problems[:10]),
        )
