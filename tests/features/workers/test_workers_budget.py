import asyncio

import pytest

from freppy.engine.budget import UNPRICED_CALLS, BudgetWorker
from freppy.interfaces import WorkerError
from freppy.models import Usage
from freppy.review.worker import CallFailed, Reply


class Blind:
    """Answers, but tells no price."""

    def __init__(self, tokens=100, fail=False):
        self.count, self.tokens, self.fail = 0, tokens, fail

    async def run(self, prompt, schema, *, system="", files=None, label=""):
        self.count += 1
        await asyncio.sleep(0)
        used = Usage(input_tokens=self.tokens, calls=1, unpriced=1)
        if self.fail:
            raise CallFailed("no", used)
        return Reply({}, used)


async def spend(worker, times=1000, together=1):
    for _ in range(times // together):
        found = await asyncio.gather(
            *(worker.run("p", {}) for _ in range(together)), return_exceptions=True
        )
        if any(isinstance(f, WorkerError) and "budget" in str(f) for f in found):
            return


def budget(inner, usage=None, **limits):
    return BudgetWorker(inner, usage or Usage(), 5.0, 8, lambda *_: None, **limits)


@pytest.mark.parametrize("fail", [False, True])
async def test_a_limit_on_calls_holds_without_a_price(fail):
    inner = Blind(fail=fail)
    worker = budget(inner, max_calls=10)
    await spend(worker, together=4)
    assert inner.count == 10
    assert worker.exceeded
    assert worker.message() == "budget exceeded: used 10 of 10 calls"


async def test_a_limit_on_tokens_holds_without_a_price():
    inner = Blind(tokens=300)
    worker = budget(inner, max_tokens=1000)
    await spend(worker)
    assert inner.count == 4
    assert "1200 of 1000 tokens" in worker.message()


async def test_an_unknown_price_has_a_limit_even_if_nobody_set_one():
    inner = Blind(tokens=1)
    await spend(budget(inner))
    assert inner.count == UNPRICED_CALLS


async def test_known_prices_are_not_limited_in_calls():
    class Priced(Blind):
        async def run(self, *args, **more):
            self.count += 1
            return Reply({}, Usage(calls=1, cost_usd=0.001))

    inner = Priced()
    await spend(budget(inner), times=UNPRICED_CALLS + 50)
    assert inner.count == UNPRICED_CALLS + 50


async def test_a_resumed_job_does_not_start_from_zero():
    inner = Blind()
    await spend(budget(inner, Usage(calls=8, unpriced=8), max_calls=10))
    assert inner.count == 2


async def test_a_step_keeps_to_its_share_of_the_calls():
    inner = Blind()
    worker = budget(inner, max_calls=10)
    worker.share(0.4)
    await spend(worker)
    assert (inner.count, worker.capped, worker.exceeded) == (4, True, False)
    worker.share(None)
    await spend(worker)
    assert inner.count == 10


def test_an_unknown_price_is_never_shown_as_zero():
    assert Usage(calls=3, unpriced=3).price() == "unknown price for 3 calls"
    assert (
        Usage(calls=4, unpriced=1, cost_usd=0.5).price() == "$0.50 plus an unknown price for 1 call"
    )
    assert Usage(calls=4).price() == "$0.00"
