import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from freppy.chat.chats import Chats
from freppy.engine import Engine, Modules
from freppy.engine.budget import UNPRICED_CALLS, BudgetWorker
from freppy.features.workers import http
from freppy.features.workers.codex import CodexCliWorker
from freppy.interfaces import WorkerError
from freppy.models import ChatConfig, Usage
from freppy.review.worker import CallFailed, ClaudeCliWorker, Reply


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


class Broken(BaseHTTPRequestHandler):
    """Takes a request and gives nothing that can be used."""

    how, seen = "", 0

    def do_POST(self):
        self.rfile.read(int(self.headers["content-length"]))
        type(self).seen += 1
        if self.how == "drop":
            return self.connection.close()
        raw = {"html": b"<html>hi", "list": b"[]", "json": b'{"choices": []}'}.get(self.how, b"{}")
        self.send_response(int(self.how) if self.how.isdigit() else 200)
        if self.how == "307":
            self.send_header("location", "http://127.0.0.1:9/")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):
        pass


@pytest.fixture
def broken(monkeypatch):
    http._known.clear()
    monkeypatch.setattr(http, "WAITS", (0.0, 0.0))
    server = ThreadingHTTPServer(("127.0.0.1", 0), Broken)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def make(how, **more):
        Broken.how, Broken.seen = how, 0
        address = f"http://127.0.0.1:{server.server_port}/v1"
        return http.HttpWorker("m", http.Endpoint(address=address, **more))

    yield make
    server.shutdown()
    server.server_close()


FORM = {"type": "object", "properties": {}, "additionalProperties": False}
WAYS = ["html", "list", "json", "drop", "307", "401", "400", "404", "429", "500", "503"]


@pytest.mark.parametrize("how", WAYS)
async def test_each_request_that_was_sent_counts(broken, how):
    worker = broken(how)
    with pytest.raises(CallFailed) as e:
        await worker.run("p", FORM)
    assert Broken.seen >= 1
    assert e.value.usage.calls == e.value.usage.unpriced == Broken.seen


@pytest.mark.parametrize("how", ["html", "drop", "json"])
async def test_a_text_that_was_read_counts_against_a_token_limit(broken, how):
    with pytest.raises(CallFailed) as e:
        await broken(how).run("p" * 3000, FORM)
    assert e.value.usage.input_tokens > 1000


async def test_a_refusal_with_known_prices_costs_nothing(broken):
    with pytest.raises(CallFailed) as e:
        await broken("429", price_in=1, price_out=1).run("p", FORM)
    assert (e.value.usage.calls, e.value.usage.unpriced, e.value.usage.input_tokens) == (3, 0, 0)


async def test_a_server_that_is_not_there_was_sent_nothing():
    worker = http.HttpWorker("m", http.Endpoint(address="http://127.0.0.1:9/v1"))
    with pytest.raises(CallFailed) as e:
        await worker.run("p", FORM)
    assert e.value.usage == Usage()


@pytest.mark.parametrize("how", ["html", "drop", "404", "503"])
async def test_a_failing_server_reaches_the_limit_of_a_run(broken, how):
    spent = Usage()
    worker = budget(broken(how), spent, max_calls=6)
    await spend(worker, times=50)
    assert spent.calls == spent.unpriced == Broken.seen == 6
    assert "6 of 6 calls" in worker.message()


async def test_a_failing_server_reaches_the_limit_that_nobody_set(broken):
    await spend(budget(broken("html")))
    assert Broken.seen == UNPRICED_CALLS


async def test_a_failing_server_counts_in_a_chat(broken, tmp_path):
    worker = broken("html")
    engine = Engine(tmp_path, Modules(make_worker=lambda config: worker))
    chats = Chats(engine)
    chat = chats.create(ChatConfig(max_calls=2))
    for _ in range(4):
        chats.send(chat.id, "hello")
        await chats.wait(chat.id)
    found = chats.get(chat.id)
    assert Broken.seen == found.usage.calls == found.usage.unpriced == 2
    assert "2 of 2 calls" in found.items[-1].text


@pytest.mark.parametrize(("make", "retries"), [(CodexCliWorker, 1), (ClaudeCliWorker, 1)])
@pytest.mark.parametrize("does", ["exit 1", "echo nonsense", "sleep 30"])
async def test_a_program_that_fails_counts_each_start(tmp_path, make, retries, does):
    exe, log = tmp_path / "tool", tmp_path / "log"
    exe.write_text(f"#!/bin/sh\necho x >> {log}\n{does}\n")
    exe.chmod(0o755)
    worker = make("m", executable=str(exe), timeout=1, retries=retries)
    with pytest.raises(CallFailed) as e:
        await worker.run("p", FORM)
    starts = len(log.read_text().splitlines())
    assert e.value.usage.calls == e.value.usage.unpriced == starts
