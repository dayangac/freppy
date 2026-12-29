import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from freppy.features.workers import http
from freppy.features.workers.attach import with_files
from freppy.features.workers.health import check_endpoint
from freppy.features.workers.settings import Endpoint
from freppy.interfaces import WorkerError

SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "integer"}, "note": {"type": "string"}},
    "required": ["answer"],
    "additionalProperties": False,
}
SECRET = "sk-secret-123"


class Server:
    """A real server on this computer whose answers a test scripts."""

    def __init__(self):
        self.seen, self.answers = [], []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _do(self):
                size = int(self.headers.get("content-length", 0))
                body = json.loads(self.rfile.read(size)) if size else None
                outer.seen.append((self.path, dict(self.headers), body))
                status, headers, reply = outer.reply(body)
                raw = reply if isinstance(reply, bytes) else json.dumps(reply).encode()
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                try:
                    self.wfile.write(raw)
                except OSError:
                    pass

            do_GET = do_POST = _do

            def log_message(self, *args):
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.address = f"http://127.0.0.1:{self.http.server_port}/v1"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def reply(self, body):
        found = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        return found(body) if callable(found) else found


def said(text, usage=(100, 20), **message):
    told = {"usage": {"prompt_tokens": usage[0], "completion_tokens": usage[1]}} if usage else {}
    choice = {"message": {"role": "assistant", "content": text, **message}, "finish_reason": "stop"}
    return 200, {}, {"choices": [choice], **told}


@pytest.fixture
def server():
    http._known.clear()
    made = Server()
    yield made
    made.http.shutdown()
    made.http.server_close()


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(http, "WAITS", (0.0, 0.0))


def worker(server, **more):
    return http.HttpWorker("tiny", Endpoint(address=server.address, **more))


async def test_answer_usage_and_no_tools_in_the_request(server):
    server.answers = [said('{"answer": 5}')]
    reply = await worker(server).run("p", SCHEMA, system="sys")
    assert reply.data == {"answer": 5}
    assert reply.usage.model_dump() == {
        "input_tokens": 100, "output_tokens": 20, "cost_usd": 0, "calls": 1, "unpriced": 1,
    }  # fmt: skip
    path, headers, body = server.seen[0]
    assert path == "/v1/chat/completions"
    assert set(body) == {"model", "messages", "stream", "response_format"}
    assert "Authorization" not in headers


async def test_a_price_from_the_user_gives_a_cost(server):
    server.answers = [said('{"answer": 5}')]
    reply = await worker(server, price_in=2, price_out=10).run("p", SCHEMA)
    assert (reply.usage.cost_usd, reply.usage.unpriced) == (pytest.approx(0.0004), 0)


async def test_without_counts_the_tokens_are_estimated_and_the_price_is_unknown(server):
    server.answers = [said('{"answer": 5}', usage=None)]
    reply = await worker(server, price_in=2, price_out=10).run("p" * 3000, SCHEMA)
    assert reply.usage.input_tokens > 1000
    assert (reply.usage.cost_usd, reply.usage.unpriced) == (0, 1)


@pytest.mark.parametrize(
    "text",
    [
        '<think>{"answer": 1} no</think>\n{"answer": 5}',
        'Sure!\n```json\n{"answer": 5}\n```\nDone {ok}',
        'First {"x": 1}, then {"answer": 5}',
    ],
)
async def test_an_answer_is_found_in_other_text(server, text):
    server.answers = [said(text)]
    assert (await worker(server).run("p", SCHEMA)).data == {"answer": 5}


async def test_a_server_without_json_modes_is_asked_in_plain_text_and_remembered(server):
    def pick(body):
        if "response_format" in body:
            return 400, {}, {"error": "response_format is not supported"}
        return said('{"answer": 5}')

    server.answers = [pick]
    w = worker(server)
    # The two requests that the server refused were sent as well.
    assert (await w.run("p", SCHEMA)).usage.calls == len(server.seen) == 3
    assert (await w.run("p", SCHEMA)).usage.calls == 1
    assert len(server.seen) == 4
    assert '"answer"' in server.seen[-1][2]["messages"][0]["content"]


async def test_a_wrong_answer_is_sent_back_a_bounded_number_of_times(server):
    server.answers = [said('{"answer": "five"}')]
    with pytest.raises(WorkerError, match="must be integer") as e:
        await worker(server).run("p", SCHEMA)
    assert len(server.seen) == 3
    assert e.value.usage.calls == e.value.usage.unpriced == 3
    assert "must be integer" in server.seen[1][2]["messages"][1]["content"]


async def test_a_tool_call_is_never_followed(server):
    call = [{"id": "1", "type": "function", "function": {"name": "shell", "arguments": "{}"}}]
    server.answers = [said('{"answer": 5}', tool_calls=call)]
    with pytest.raises(WorkerError, match="asks for a tool"):
        await worker(server).run("p", SCHEMA)


async def test_a_busy_server_is_asked_again_and_a_broken_one_is_not_forever(server):
    server.answers = [(503, {}, {}), said('{"answer": 5}')]
    assert (await worker(server).run("p", SCHEMA)).data == {"answer": 5}
    server.seen.clear()
    server.answers = [(503, {}, {})]
    with pytest.raises(WorkerError, match="503"):
        await worker(server).run("p", SCHEMA)
    assert len(server.seen) == 3


async def test_a_text_that_the_server_cut_is_an_error(server):
    server.answers = [said('{"answer": 5}', usage=(2048, 5))]
    with pytest.raises(WorkerError, match="read only 2048 tokens"):
        await worker(server).run("p" * 60_000, SCHEMA)


async def test_a_redirect_is_not_followed(server):
    other = Server()
    other.answers = [said('{"answer": 5}')]
    server.answers = [(307, {"location": other.address + "/chat/completions"}, {})]
    with pytest.raises(WorkerError, match="another address"):
        await worker(server).run("p", SCHEMA)
    assert other.seen == []
    other.http.shutdown()
    other.http.server_close()


async def test_a_proxy_from_the_environment_is_not_used(server, monkeypatch):
    for name in ("HTTP_PROXY", "ALL_PROXY", "http_proxy", "all_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    server.answers = [said('{"answer": 5}')]
    assert (await worker(server).run("p", SCHEMA)).data == {"answer": 5}


async def test_the_key_is_sent_but_never_repeated(server, monkeypatch):
    monkeypatch.setenv("MY_KEY", SECRET)
    server.answers = [(401, {}, {"error": f"bad key {SECRET}"})]
    w = worker(server, key_env="MY_KEY")
    with pytest.raises(WorkerError) as e:
        await w.run("p", SCHEMA)
    assert server.seen[0][1]["Authorization"] == f"Bearer {SECRET}"
    assert SECRET not in str(e.value)
    assert SECRET not in repr(vars(w)) + repr(w.endpoint)
    state = await check_endpoint("x", w.endpoint)
    assert state.signed_in is False
    assert SECRET not in state.model_dump_json()


async def test_a_missing_key_stops_the_call_before_it_is_sent(server, monkeypatch):
    monkeypatch.delenv("MY_KEY", raising=False)
    with pytest.raises(WorkerError, match="MY_KEY is not set") as e:
        await worker(server, key_env="MY_KEY").run("p", SCHEMA)
    assert server.seen == []
    assert e.value.usage.calls == 0


async def test_a_key_does_not_travel_openly(monkeypatch):
    monkeypatch.setenv("MY_KEY", SECRET)
    w = http.HttpWorker("m", Endpoint(address="http://models.example/v1", key_env="MY_KEY"))
    with pytest.raises(WorkerError, match="only sent over https"):
        await w.run("p", SCHEMA)


async def test_too_much_and_too_late(server, monkeypatch):
    monkeypatch.setattr(http, "MAX_BODY", 1000)
    server.answers = [said("x" * 5000)]
    with pytest.raises(WorkerError, match="too much"):
        await worker(server).run("p", SCHEMA)
    slow = threading.Event()
    server.answers = [lambda body: (slow.wait(5), said("{}"))[1]]
    w = worker(server)
    w.timeout = 0.2
    with pytest.raises(WorkerError, match="timed out") as e:
        await w.run("p", SCHEMA)
    slow.set()
    assert (e.value.usage.calls, e.value.usage.unpriced) == (1, 1)


async def test_text_files_go_into_the_prompt_and_others_are_refused(server, tmp_path):
    sheet, drawing = tmp_path / "U1.txt", tmp_path / "a.pdf"
    sheet.write_text("===== page 1 =====\nEN must not float")
    drawing.write_bytes(b"%PDF")
    server.answers = [said('{"answer": 5}')]
    await worker(server).run("p", SCHEMA, files=[sheet])
    assert "EN must not float" in server.seen[0][2]["messages"][1]["content"]
    assert str(tmp_path) not in json.dumps(server.seen[0][2])
    with pytest.raises(WorkerError, match="reads only text"):
        await worker(server).run("p", SCHEMA, files=[drawing])
    assert len(server.seen) == 1


def test_long_files_keep_the_telling_pages_and_name_the_others(tmp_path):
    pages = [f"===== page {n} =====\n" + "x" * 1000 for n in range(1, 21)]
    pages[13] += "\nAbsolute Maximum Ratings"
    long, short = tmp_path / "long.txt", tmp_path / "short.txt"
    long.write_text("\n".join(pages))
    short.write_text("===== page 1 =====\nshort")
    text = with_files("p", [long, short], 5000)
    assert "Absolute Maximum" in text
    assert "short" in text
    left_out = text.split("Left out of long.txt for lack of room: pages ")[1].split(".")[0]
    assert {"5", "20"} <= set(left_out.split(", "))
    assert "14" not in left_out.split(", ")
    assert len(text) < 6000


async def test_the_list_of_models(server):
    server.answers = [(200, {}, {"data": [{"id": "b"}, {"id": "a"}]})]
    state = await check_endpoint("x", Endpoint(address=server.address))
    assert (state.models, state.reachable, state.ready) == (["a", "b"], True, True)
    assert server.seen[0][0] == "/v1/models"
    server.answers = [(200, {}, ["surprise"])]
    assert (
        "not with a list" in (await check_endpoint("x", Endpoint(address=server.address))).problem
    )


async def test_cancelling_ends_the_call(server):
    hold = threading.Event()
    server.answers = [lambda body: (hold.wait(5), said("{}"))[1]]
    task = asyncio.create_task(worker(server).run("p", SCHEMA))
    await asyncio.sleep(0.1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    hold.set()
