import asyncio
import json
import stat
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from freppy.cli import app
from freppy.engine import Engine, Modules
from freppy.engine.report import render, unmeasured
from freppy.engine.store import State
from freppy.features.workers import health
from freppy.features.workers.choose import job_of
from freppy.features.workers.codex import CodexCliWorker
from freppy.features.workers.health import places
from freppy.features.workers.http import HttpWorker
from freppy.features.workers.settings import (
    Endpoint,
    Settings,
    config_file,
    load_settings,
    place_of,
    save_settings,
)
from freppy.models import BuildConfig, RunConfig, WorkerChoice
from freppy.review import ClaudeCliWorker
from freppy.server import create_app

LOCAL = "http://127.0.0.1:9/v1"


@pytest.fixture(autouse=True)
def own_config(tmp_path, monkeypatch):
    monkeypatch.setenv("FREPPY_CONFIG", str(tmp_path / "config"))

    async def program():
        return health.WorkerState(
            worker="claude-cli", title="x", kind="program", model_runs="internet"
        )

    monkeypatch.setattr(health, "_claude", program)
    monkeypatch.setattr(health, "_codex", program)
    monkeypatch.setattr(health, "_agy", program)
    monkeypatch.setattr(health, "_seen", {})


def saved(**more):
    choice = WorkerChoice(worker="http:lm", model="tiny")
    save_settings(Settings(endpoints={"lm": Endpoint(address=LOCAL)}, default=choice, **more))


def call(engine, method, path, body=None):
    async def ask():
        transport = httpx.ASGITransport(app=create_app(engine))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            return await client.request(method, "/api/x/workers" + path, json=body)

    return asyncio.run(ask())


def test_without_settings_nothing_changes():
    config = RunConfig()
    assert Modules().settle(config) == config
    assert isinstance(Modules().make_worker(config), ClaudeCliWorker)


def test_the_default_does_what_nobody_named():
    saved(jobs={"review": WorkerChoice(worker="codex-cli", model="m")}, max_calls=7)
    config = Modules().settle(RunConfig())
    assert (config.worker, config.model, config.max_calls) == ("http:lm", "tiny", 7)
    worker = Modules().make_worker(config)
    assert isinstance(worker.default, HttpWorker)
    assert isinstance(worker.jobs["review"], CodexCliWorker)
    named = Modules().settle(RunConfig(worker="codex-cli", model="m", jobs={}, max_calls=3))
    assert (named.worker, named.model, named.max_calls, named.jobs) == ("codex-cli", "m", 3, {})
    assert Modules().settle(RunConfig(model="other")).worker == "http:lm"
    assert Modules().settle(RunConfig(model="claude-x")).worker == "claude-cli"


def test_every_label_belongs_to_a_job():
    labels = {"review:board": "review", "facts:U1": "facts", "pins:U1": "facts", "more:U1": "facts",
              "footprint:SOT": "facts", "verify:m1": "verify", "fix:m1": "verify",
              "author.netlist": "build", "chat.step": "chat", "chat.consent": "chat", "": None}  # fmt: skip
    assert {name: job_of(name) for name in labels} == labels


async def test_each_job_goes_to_its_own_model():
    from freppy.features.workers.choose import JobWorker
    from freppy.review import FakeWorker

    one, two = FakeWorker(lambda c: {}), FakeWorker(lambda c: {})
    worker = JobWorker(one, {"facts": two}, None)
    for label in ("review:board", "facts:U1", "verify:x"):
        await worker.run("p", {}, label=label)
    assert [c.label for c in one.calls] == ["review:board", "verify:x"]
    assert [c.label for c in two.calls] == ["facts:U1"]


@pytest.mark.parametrize("worker", ["http:gone", "http:", "sh -c x", "http:../x", ""])
def test_an_unknown_worker_is_refused(worker, tmp_path):
    with pytest.raises(ValueError, match="unknown worker"):
        Engine(tmp_path).create_run("x", RunConfig(worker=worker))


@pytest.mark.parametrize("name", ["--dangerously-bypass-approvals-and-sandbox", "a b", "$(x)"])
def test_a_model_name_cannot_be_an_option(name):
    choice = WorkerChoice(worker="codex-cli", model=name)
    with pytest.raises(ValueError, match="unexpected characters"):
        Modules().make_worker(BuildConfig(jobs={"build": choice}))


@pytest.mark.parametrize(
    "address",
    ["file:///etc/passwd", "ftp://x", "http://", "http://u:p@h/v1", "http://h/v1?key=1",
     "http://h/v1#x", "http://h/\nHost: x", "localhost:1234"],
)  # fmt: skip
def test_bad_addresses(address):
    with pytest.raises(ValueError):
        Endpoint(address=address)


def test_where_an_address_is():
    assert place_of("http://localhost:1/v1") == place_of("http://[::1]/v1") == "this computer"
    assert place_of("http://192.168.1.4/v1") == "your network"
    assert place_of("https://localhost.example.com/v1") == "internet"


def test_settings_are_private_and_a_broken_file_is_not_passed_over():
    saved()
    assert stat.S_IMODE(config_file().stat().st_mode) == 0o600
    assert load_settings().default.model == "tiny"
    config_file().write_text("{")
    with pytest.raises(ValueError, match="cannot be used"):
        Modules().settle(RunConfig())


def test_the_listing_contacts_no_address_and_shows_no_key(tmp_path, monkeypatch):
    monkeypatch.setenv("MY_KEY", "sk-secret")

    async def never(*args, **more):
        raise AssertionError("an address was contacted")

    monkeypatch.setattr(health, "fetch", never)
    save_settings(Settings(endpoints={"lm": Endpoint(address=LOCAL, key_env="MY_KEY")}))
    found = call(Engine(tmp_path), "GET", "")
    assert found.status_code == 200
    assert "sk-secret" not in found.text
    lm = found.json()["workers"][-1]
    assert (lm["address"], lm["signed_in"], lm["reachable"]) == (LOCAL, True, None)
    assert (lm["price"], lm["model_runs"]) == ("unknown", "this computer")


def test_an_address_is_only_checked_as_the_user_saw_it(tmp_path, monkeypatch):
    saved()
    asked = []

    async def fetch(endpoint, *args, **more):
        asked.append(endpoint.address)
        return {"data": [{"id": "m"}]}

    monkeypatch.setattr(health, "fetch", fetch)
    engine = Engine(tmp_path)
    assert (
        call(
            engine, "POST", "/check", {"worker": "http:lm", "address": "http://old/v1"}
        ).status_code
        == 400
    )
    assert asked == []
    assert call(engine, "POST", "/check", {"worker": "http:lm", "address": LOCAL}).json()[
        "models"
    ] == ["m"]


def test_saving_checks_the_names_and_does_not_repeat_a_key(tmp_path):
    engine = Engine(tmp_path)
    typed = {"endpoints": {"lm": {"address": LOCAL, "key_env": "sk-secret-1"}}}
    found = call(engine, "POST", "/settings", typed)
    assert found.status_code == 400
    assert "sk-secret" not in found.text
    lost = {"default": {"worker": "http:none", "model": "m"}}
    assert call(engine, "POST", "/settings", lost).status_code == 400
    assert not config_file().exists()
    good = {"endpoints": {"lm": {"address": LOCAL}}, "default": {"worker": "http:lm", "model": "m"}}
    assert call(engine, "POST", "/settings", good).json()["settings"]["default"]["model"] == "m"


def test_an_address_is_not_called_connected_before_it_answered():
    def state(**known):
        made = health.WorkerState(worker="http:a", title="a", kind="address", model_runs="x")
        return made.model_copy(update=known).state

    assert state() == "Not contacted yet"
    assert state(reachable=True) == "Connected"
    assert state(reachable=False) == "Does not answer"
    assert state(signed_in=False) == "Key missing or refused"


def test_a_page_with_old_settings_cannot_undo_newer_ones(tmp_path):
    engine = Engine(tmp_path)
    one = call(engine, "GET", "").json()["settings"]
    two = call(engine, "GET", "").json()["settings"]
    first = call(engine, "POST", "/settings", one | {"max_calls": 5})
    assert first.status_code == 200
    late = call(engine, "POST", "/settings", two | {"max_tokens": 9000})
    assert late.status_code == 409
    assert "changed" in late.json()["detail"]
    assert (load_settings().max_calls, load_settings().max_tokens) == (5, None)
    again = first.json()["settings"] | {"max_tokens": 9000}
    assert call(engine, "POST", "/settings", again).status_code == 200
    assert (load_settings().max_calls, load_settings().max_tokens) == (5, 9000)


def test_settings_changed_in_the_terminal_are_not_undone_by_a_page(tmp_path):
    engine = Engine(tmp_path)
    page = call(engine, "GET", "").json()["settings"]
    assert CliRunner().invoke(app, ["workers", "add", "lm", LOCAL]).exit_code == 0
    assert call(engine, "POST", "/settings", page | {"max_calls": 5}).status_code == 409
    # Without a word on what was loaded, only an empty file may be replaced.
    assert call(engine, "POST", "/settings", {"max_calls": 5}).status_code == 409
    assert list(load_settings().endpoints) == ["lm"]


def test_a_settings_file_that_cannot_be_read_is_not_replaced(tmp_path):
    saved()
    config_file().write_text("{")
    assert call(Engine(tmp_path), "POST", "/settings", {"max_calls": 5}).status_code == 400
    assert config_file().read_text() == "{"


def test_one_limit_leaves_the_other_alone():
    run = CliRunner().invoke
    run(app, ["workers", "limits", "--max-calls", "7"])
    run(app, ["workers", "limits", "--max-tokens", "9000"])
    assert (load_settings().max_calls, load_settings().max_tokens) == (7, 9000)
    run(app, ["workers", "limits"])
    assert (load_settings().max_calls, load_settings().max_tokens) == (None, None)


def test_commands(tmp_path):
    run = CliRunner().invoke
    assert run(app, ["workers", "add", "lm", LOCAL]).exit_code == 0
    leaked = run(app, ["workers", "add", "b", LOCAL, "--key-env", "sk-secret-1"])
    assert leaked.exit_code == 2
    assert "sk-secret" not in leaked.output
    assert run(app, ["workers", "use", "http:lm", "tiny", "--for", "facts"]).exit_code == 0
    assert run(app, ["workers", "use", "http:x", "tiny"]).exit_code == 2
    listed = run(app, ["workers"]).output
    assert f"facts: tiny at {LOCAL} (this computer)" in listed
    # A job still names it, so it cannot go.
    assert run(app, ["workers", "remove", "lm"]).exit_code == 2
    assert run(app, ["workers", "reset"]).exit_code == 0
    assert run(app, ["workers", "remove", "lm"]).exit_code == 0
    assert json.loads(config_file().read_text()) == {}


def test_a_job_says_where_its_texts_go_only_when_that_is_not_the_usual_place():
    assert places(RunConfig()) == []
    save_settings(Settings(endpoints={"far": Endpoint(address="https://models.example/v1")}))
    far = WorkerChoice(worker="http:far", model="m")
    lines = places(RunConfig(jobs={"facts": far, "chat": far}))
    assert len(lines) == 1
    assert "circuit, its parts and datasheet text go to m at https://models.example/v1" in lines[0]
    [other] = places(RunConfig(worker="codex-cli", model="m"))
    assert "at OpenAI, through codex-cli" in other


@pytest.mark.parametrize("job", ["review", "facts", "verify"])
def test_accuracy_is_not_claimed_for_a_model_that_was_not_measured(job):
    other = WorkerChoice(worker="codex-cli", model="gpt-x")
    assert unmeasured(RunConfig()) == ""
    assert unmeasured(RunConfig(jobs={"build": other, "chat": other})) == ""
    assert "Not measured with this model: gpt-x." in unmeasured(RunConfig(jobs={job: other}))
    assert "gpt-x" in unmeasured(RunConfig(worker="codex-cli", model="gpt-x"))
    # The same name behind another worker is not the model that was measured.
    assert unmeasured(RunConfig(worker="codex-cli")) != ""


def test_the_report_says_that_the_model_was_not_measured(tmp_path):
    design = Path(__file__).parents[2] / "engine/boards/enable_low"
    engine = Engine(tmp_path)
    for model, said in (("gpt-x", True), (RunConfig().model, False)):
        worker = "codex-cli" if said else "claude-cli"
        run = engine.create_run(design, RunConfig(worker=worker, model=model), confine=False)
        assert ("Not measured with this model" in render(run, {}, State())) is said


def test_the_terminal_names_the_address_before_the_job_starts(tmp_path, monkeypatch):
    save_settings(Settings(endpoints={"far": Endpoint(address="https://models.example/v1")}))
    seen = []

    async def follow(engine, run, *, quiet):
        seen.append(run.config.worker)
        raise ValueError("stop here")

    monkeypatch.setattr("freppy.cli.follow", follow)
    design = Path(__file__).parents[2] / "engine/boards/enable_low"
    args = ["check", str(design), "-w", str(tmp_path), "--worker", "http:far", "--model", "m"]
    out = CliRunner().invoke(app, args)
    assert seen == ["http:far"]
    assert out.stderr.index("https://models.example/v1") < out.stderr.index("stop here")
