import asyncio
import json
import os
import stat
import sys
import time

import httpx
import pytest
from typer.testing import CliRunner

from freppy.cli import app
from freppy.engine import Engine
from freppy.engine.errors import Conflict
from freppy.features.workers import health, kicad, signin
from freppy.features.workers.choose import open_worker
from freppy.features.workers.programs import PROGRAMS
from freppy.features.workers.settings import Settings
from freppy.models import WorkerChoice
from freppy.server import create_app

SECRET = "https://sign-in.example/?code=very-secret"


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """Programs that act like the real ones; nothing else is on PATH."""
    folder = tmp_path / "bin"
    folder.mkdir()
    monkeypatch.setenv("PATH", str(folder))
    monkeypatch.setenv("FREPPY_CONFIG", str(tmp_path / "config"))
    monkeypatch.setattr(health, "_seen", {})

    def make(name, *, signed_in=True, options=None, version="9.8.7", login="works", broken=False):
        flag, log = tmp_path / f"{name}-in", tmp_path / f"{name}-log"
        if signed_in:
            flag.touch()
        program = next(p for p in PROGRAMS.values() if p.exe == name)
        shown = " ".join(program.needs if options is None else options)
        exe = folder / name
        exe.write_text(f"""#!{sys.executable}
import json, os, sys, time
args = sys.argv[1:]
flag = {str(flag)!r}
with open({str(log)!r}, "a") as f:
    f.write(json.dumps(dict(args=args, pid=os.getpid(), cwd=os.getcwd())) + "\\n")
if {broken}:
    sys.exit(3)
if args == ["--version"]:
    print({version!r})
elif "--help" in args:
    print({shown!r})
elif args == ["auth", "status"]:
    print(json.dumps(dict(loggedIn=os.path.exists(flag), email="me@example.org")))
elif args == ["login", "status"]:
    sys.exit(0 if os.path.exists(flag) else 1)
elif args[:1] == ["debug"]:
    print(json.dumps(dict(models=[dict(slug="m1", visibility="list")])))
elif args in (["login"], ["auth", "login"]):
    print({SECRET!r}, flush=True)
    if {login!r} == "waits":
        time.sleep(60)
    if {login!r} == "works":
        open(flag, "w").close()
""")
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR)

    def calls(name):
        log = tmp_path / f"{name}-log"
        return [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []

    make.calls = calls
    return make


async def state_of(worker):
    return await health.probe(worker)


async def ended(signing):
    await asyncio.wait([signing.task], timeout=20)
    return signing.view()


@pytest.mark.parametrize("name", ["codex", "claude"])
async def test_one_state_in_plain_words(fake, name):
    worker = f"{name}-cli"
    assert (await state_of(worker)).state == "Not installed"
    fake(name)
    found = await state_of(worker)
    assert (found.state, found.version, found.ready) == ("Connected", "9.8.7", True)
    fake(name, options=["--help"])
    old = await state_of(worker)
    assert (old.state, old.ready) == ("Too old", False)
    fake(name, broken=True)
    assert (await state_of(worker)).state == "Does not answer"


@pytest.mark.parametrize("name", ["codex", "claude"])
async def test_not_signed_in_names_the_command(fake, name):
    fake(name, signed_in=False)
    found = await state_of(f"{name}-cli")
    assert (found.state, found.ready) == ("Not signed in", False)
    assert " ".join(PROGRAMS[f"{name}-cli"].sign_in) in found.problem


async def test_antigravity_stays_off_and_is_never_started(fake):
    assert (await state_of("agy-cli")).state == "Switched off"
    fake("agy")
    found = await state_of("agy-cli")
    assert (found.state, found.installed, found.ready) == ("Switched off", True, False)
    assert "switched off" in found.problem
    assert fake.calls("agy") == []
    with pytest.raises(ValueError, match="is switched off"):
        open_worker(WorkerChoice(worker="agy-cli", model="m"), Settings())
    with pytest.raises(ValueError, match="cannot be signed in"):
        signin.SignIn().start("agy-cli")


@pytest.mark.parametrize("name", ["codex", "claude"])
async def test_sign_in_runs_the_fixed_command_once_and_checks_again(fake, name):
    fake(name, signed_in=False)
    signing = signin.SignIn()
    assert signing.start(f"{name}-cli")["running"]
    with pytest.raises(Conflict):
        signing.start(f"{name}-cli")
    assert await ended(signing) == {"worker": f"{name}-cli", "running": False, "problem": ""}
    logins = [c for c in fake.calls(name) if c["args"] == list(PROGRAMS[f"{name}-cli"].sign_in[1:])]
    assert len(logins) == 1
    assert "signin-" in logins[0]["cwd"]
    assert (await state_of(f"{name}-cli")).state == "Connected"


async def test_an_account_in_use_is_not_replaced(fake):
    fake("codex")
    signing = signin.SignIn()
    signing.start("codex-cli")
    assert (await ended(signing))["problem"] == ""
    assert ["login"] not in [c["args"] for c in fake.calls("codex")]


async def test_a_sign_in_that_fails_says_so(fake):
    fake("codex", signed_in=False, login="fails")
    signing = signin.SignIn()
    signing.start("codex-cli")
    assert (await ended(signing))["problem"] == "Not signed in."


def gone(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


async def test_cancel_and_the_time_limit_end_the_program(fake, monkeypatch):
    fake("codex", signed_in=False, login="waits")
    signing = signin.SignIn()
    signing.start("codex-cli")
    until = time.monotonic() + 15
    while ["login"] not in [c["args"] for c in fake.calls("codex")]:
        assert time.monotonic() < until
        await asyncio.sleep(0.02)
    assert (await signing.cancel()) == {
        "worker": "codex-cli", "running": False, "problem": "Cancelled.",
    }  # fmt: skip
    assert gone(fake.calls("codex")[-1]["pid"])
    monkeypatch.setattr(signin, "LIMIT", 0.5)
    signing.start("codex-cli")
    assert "No sign-in within" in (await ended(signing))["problem"]
    [*_, last] = [c for c in fake.calls("codex") if c["args"] == ["login"]]
    assert gone(last["pid"])


def test_the_page_can_start_nothing_but_the_fixed_commands(fake, tmp_path, caplog):
    fake("codex", signed_in=False)

    async def ask():
        made = create_app(Engine(tmp_path))
        transport = httpx.ASGITransport(app=made)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            url = "/api/x/workers/signin"
            foreign = {"origin": "https://evil.example"}
            body = {"worker": "codex-cli"}
            assert (await client.post(url, json=body, headers=foreign)).status_code == 403
            assert (await client.post(url + "/cancel", headers=foreign)).status_code == 403
            assert (await client.post(url, json=body | {"args": "x"})).status_code == 422
            for name in ("sh", "codex-cli; id", "http:x", "agy-cli"):
                assert (await client.post(url, json={"worker": name})).status_code == 400
            assert fake.calls("codex") == []
            texts = [(await client.post(url, json=body)).text]
            while json.loads(texts[-1])["running"]:
                await asyncio.sleep(0.05)
                texts.append((await client.get(url)).text)
            listed = await client.get("/api/x/workers?fresh=true")
            return "".join([*texts, listed.text]), listed.json()

    text, view = asyncio.run(ask())
    assert "very-secret" not in text + caplog.text
    states = {w["worker"]: w["state"] for w in view["workers"]}
    assert states == {
        "codex-cli": "Connected", "claude-cli": "Not installed", "agy-cli": "Switched off",
    }  # fmt: skip
    assert all(p["terms_page"].startswith("https://") for p in view["programs"])


def test_an_email_that_a_program_tells_is_not_passed_on(fake, tmp_path):
    fake("claude")
    state = asyncio.run(state_of("claude-cli"))
    assert "me@example.org" not in json.dumps(state.shown())


def test_the_terminal_shows_the_same_states(fake, monkeypatch):
    fake("codex", signed_in=False)
    monkeypatch.setenv("KICAD_CLI", "/no/such/file")
    out = CliRunner().invoke(app, ["workers"]).output
    assert "codex-cli        Not signed in" in out
    assert "Sign in with: codex login" in out
    assert "claude-cli       Not installed" in out
    assert PROGRAMS["claude-cli"].install_page in out
    assert "agy-cli          Switched off" in out
    assert "kicad            Not installed" in out


def test_kicad_is_only_looked_at(tmp_path, monkeypatch):
    exe = tmp_path / "kicad-cli"
    for version, state in (("9.0.7", "Connected"), ("7.0.1", "Too old"), ("", "Does not answer")):
        exe.write_text(f"#!/bin/sh\necho '{version}'\n")
        exe.chmod(0o755)
        os.utime(exe, ns=(1, hash(version) % 10**9))
        monkeypatch.setenv("KICAD_CLI", str(exe))
        assert kicad.kicad_state()["state"] == state
        assert kicad.kicad_state()["path"] == str(exe)
