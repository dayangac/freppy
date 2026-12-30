from __future__ import annotations

import asyncio
import contextlib
import re
import signal
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Annotated

import typer

from .chat.terminal import chat
from .engine import Conflict, Engine, NotFound
from .engine.builds import Builder
from .engine.findings import UNRESOLVED, faults
from .engine.outlines import parse_outline, reshape
from .engine.report import ask, counts, doubt, headline, offer, step, unmeasured
from .features import feature_commands
from .models import (
    Build,
    BuildConfig,
    ChatConfig,
    Event,
    EventType,
    Finding,
    Fix,
    Run,
    RunConfig,
    RunStatus,
    StageName,
)

app = typer.Typer(no_args_is_help=True, add_completion=False, help="Check a PCB before you buy it.")

EXIT = {RunStatus.passed: 0, RunStatus.failed: 1}
DEFAULT_PORT = 8000
YES = "Try repairs unasked, except those that rest only on the word of a model."
DEEP = "Read the datasheet of every chip, not only of those that a finding names."

WorkerName = Annotated[str | None, typer.Option(help="Worker, as listed by: freppy workers.")]
MaxCalls = Annotated[int | None, typer.Option(min=1, help="Most model calls.")]
MaxTokens = Annotated[int | None, typer.Option(min=1, help="Most tokens, in and out.")]
Workspace = Annotated[Path, typer.Option("--workspace", "-w", help="Folder that holds .freppy.")]


def make_engine(root: Path) -> Engine:
    return Engine(root)


def plain(text: object) -> str:
    """Design text is untrusted, so it must not reach the terminal as control codes."""
    return re.sub(r"[\x00-\x1f\x7f-\x9f]+", " ", str(text)).strip()


def fail(message: object) -> typer.Exit:
    typer.echo(f"error: {plain(message)}", err=True)
    return typer.Exit(2)


def interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


async def read_line() -> str:
    # A blocking input() in a thread would survive Ctrl-C and hang the exit.
    loop = asyncio.get_running_loop()
    line = loop.create_future()

    def ready() -> None:
        if not line.done():
            line.set_result(sys.stdin.readline())

    if sys.platform == "win32":
        # Windows cannot watch a terminal; a daemon thread does not hold up the exit.
        def wait() -> None:
            text = sys.stdin.readline()
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(lambda: line.done() or line.set_result(text))

        threading.Thread(target=wait, daemon=True).start()
        return await line
    loop.add_reader(sys.stdin, ready)
    try:
        return await line
    finally:
        loop.remove_reader(sys.stdin)


def show(event: Event) -> None:
    data = event.data
    if event.type == EventType.stage_started:
        typer.echo(f"{event.stage:<8} ...")
    elif event.type == EventType.stage_finished:
        word = {"passed": "done", "error": "ERROR", "cancelled": "CANCELLED", "skipped": "NOT RUN"}[
            data["status"]
        ]
        typer.echo(f"{event.stage:<8} {word}: {plain(data['summary'])} ({data['seconds']:.1f} s)")
    elif event.type == EventType.stage_stale:
        typer.echo(f"{event.stage:<8} stale, an input changed")
    elif event.type == EventType.finding:
        finding = Finding.model_validate(data["finding"])
        if event.stage == StageName.repair and finding.status == "open":
            return
        # Native tools repeat themselves; the stage summary and the report count these.
        if finding.origin == "native":
            return
        status = "" if finding.status == "open" else f" [{finding.status.replace('_', ' ')}]"
        typer.echo(
            f"  {'NOT CHECKED' if finding.is_gap else finding.severity.upper()}{status} {plain(finding.title)}"
        )
    elif event.type == EventType.worker_finished and data.get("error"):
        typer.echo(f"  model call {plain(data['label'])} failed: {plain(data['error'])}")
    elif event.type == EventType.log:
        typer.echo(f"  {plain(data['message'])}")


async def decide(engine: Engine, event: Event, *, prompt: bool) -> None:
    finding_id, fix = event.data["finding_id"], Fix.model_validate(event.data["fix"])
    approve = False
    if prompt:
        typer.echo(f"\nProposed repair for {finding_id}: {plain(fix.summary)}")
        for edit in fix.edits:
            typer.echo(f"  - {step(edit, fmt=plain)}")
        typer.echo("It is tried on a copy; your files stay as they are. Try it? [y/N] ", nl=False)
        approve = (await read_line()).strip().lower() in ("y", "yes")
    else:
        finding = next(f for f in engine.get(event.run_id).findings if f.id == finding_id)
        hint = "only the model says so" if finding.proof == "model" else "use --yes to approve"
        typer.echo(f"repair not approved: no terminal to ask on; {hint}", err=True)
    try:
        engine.approve(event.run_id, finding_id, approve)
    except Conflict:
        return


def show_build(event: Event) -> None:
    data = event.data
    if event.type == EventType.log:
        typer.echo(f"  {plain(data['message'])}")
    if event.type != EventType.author:
        return
    kind = data.get("type")
    if kind == "step_started":
        count = f" ({data['count']} boards)" if data.get("count") else ""
        typer.echo(f"{plain(data['step'])}{count} ...")
    elif kind == "retry":
        typer.echo(f"  reply rejected: {plain('; '.join(data['errors'][:2]))}")
    elif kind == "requirements":
        for question in data["questions"]:
            typer.echo(f"  open question: {plain(question)}")
        for assumption in data["assumptions"]:
            typer.echo(f"  assumed: {plain(assumption)}")
    elif kind == "assumptions":
        for change in data["changed"]:
            typer.echo(f"  {plain(change)}")
    elif kind == "candidate" and data.get("leads"):
        state = f"score {data['score']:.1f}" if data["legal"] else plain(data["lost_because"])
        typer.echo(f"  {plain(data['id'])} leads: {state}")
    elif kind == "search_finished":
        typer.echo(f"  {data['tried']} tried, {data['legal']} legal")


async def heed_ctrl_c(builds: Builder, build_id: str, follower: asyncio.Task) -> None:
    """The first Ctrl-C ends the search and keeps its boards; the second cancels the build."""
    for press in (1, 2):
        while signal.SIGINT not in signal.sigpending():
            await asyncio.sleep(0.05)
        signal.sigwait({signal.SIGINT})
        if press == 1:
            typer.echo("Stopping the search. Press Ctrl-C again to cancel the build.", err=True)
            with contextlib.suppress(Conflict):
                builds.stop(build_id)
    follower.cancel()


async def follow_build(builds: Builder, build: Build, *, quiet: bool) -> Build:
    after = len(builds.events(build.id))
    builds.start(build.id, build.config)
    keys = None
    if sys.platform != "win32":
        keys = asyncio.create_task(heed_ctrl_c(builds, build.id, asyncio.current_task()))
    try:
        async for event in builds.subscribe(build.id, after):
            if not quiet:
                show_build(event)
    except asyncio.CancelledError:
        return await builds.cancel(build.id)
    finally:
        if keys:
            keys.cancel()
    return await builds.wait(build.id)


def say_places(config: RunConfig | BuildConfig | ChatConfig) -> None:
    from .features.workers.health import places

    for place in places(config):
        typer.echo(plain(place), err=True)


def missing(engine: Engine, config: RunConfig | BuildConfig) -> bool:
    """Say what this computer lacks for a job, and whether its model surely cannot run."""
    from .needs import say_needs

    # A model that a test or a demo brings along needs nothing here.
    if engine.modules.workers() == ["fake"]:
        return False
    return any(need.blocks for need in asyncio.run(say_needs(config)))


def execute_build(builds: Builder, build: Build, as_json: bool) -> typer.Exit:
    say_places(build.config)
    # A terminal sends Ctrl-C to every child too; blocked here, it cannot kill KiCad or a worker.
    masks = sys.platform != "win32"
    before = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT}) if masks else None
    try:
        build = asyncio.run(follow_build(builds, build, quiet=as_json))
    except (Conflict, ValueError) as exc:
        return fail(exc)
    finally:
        if masks:
            signal.pthread_sigmask(signal.SIG_SETMASK, before)
    if as_json:
        typer.echo(build.model_dump_json(indent=2))
        return typer.Exit(EXIT.get(build.status, 2))
    legal = sum(c.legal for c in build.candidates)
    doubt = ", BUT THE FUNCTION OF SOME PINS IS NOT KNOWN" if build.best and build.reasons else ""
    doubt *= build.status == "passed"
    typer.echo(f"\n{build.status.upper()}{doubt}: {legal} legal of {len(build.candidates)} boards tried")
    for reason in build.reasons:
        typer.echo(f"  {plain(reason)}")
    if build.error and build.error not in build.reasons:
        typer.echo(plain(build.error))
    if build.best:
        checked = {
            "accepted": "accepted by KiCad DRC",
            "rejected": "REJECTED by KiCad DRC",
            "not_run": "NOT checked by KiCad DRC",
        }[build.kicad]
        typer.echo(f"Best board: {build.best}, {checked}")
        try:
            typer.echo(f"  {builds.board(build.id)}")
        except NotFound:
            typer.echo("  it could not be exported")
        typer.echo("Nobody has proven that this circuit does what you described. Check it first.")
    typer.echo(f"{build.usage.price()} spent. Build: {build.id}")
    return typer.Exit(EXIT.get(build.status, 2))


async def follow(engine: Engine, run: Run, *, quiet: bool) -> Run:
    after = len(engine.events(run.id))
    engine.start(run.id, run.config)
    try:
        async for event in engine.subscribe(run.id, after):
            if not quiet:
                show(event)
            if event.type == EventType.approval_requested:
                await decide(engine, event, prompt=interactive() and not quiet)
    except asyncio.CancelledError:
        return await engine.cancel(run.id)
    return await engine.wait(run.id)


def finish(engine: Engine, run: Run, as_json: bool) -> typer.Exit:
    if as_json:
        typer.echo(run.model_dump_json(indent=2))
    else:
        groups = [g for g in faults(run.findings) if g[0].status in UNRESOLVED]
        left = [g for g in groups if g[0].severity != "info"]
        typer.echo(f"\n{headline(run)}")
        typer.echo(counts(run))
        for group in left:
            times = f" (x{len(group)})" if group[0].origin == "native" and group[1:] else ""
            typer.echo(f"  {group[0].severity.upper()} {plain(group[0].title)}{times}{doubt(group)}")
        if run.needs_repairs:
            typer.echo(
                "It passes only with the repairs in the report. Your files still have the faults."
            )
        elif any(f.status == "fixed" for f in run.findings):
            typer.echo("Your design files are unchanged; the report lists the changes to make.")
        if notes := engine.not_checked(run.id):
            typer.echo("Not checked against a datasheet:")
            for note in notes[:5]:
                typer.echo(f"  {plain(note)}")
            if len(notes) > 5:
                typer.echo(f"  and {len(notes) - 5} more, see the report")
        for more in filter(None, (unmeasured(run.config), offer(run), ask(run))):
            typer.echo(more)
        if run.error:
            typer.echo(plain(run.error))
        typer.echo(f"{run.usage.price()} spent. Report: freppy report {run.id}")
    return typer.Exit(1 if run.needs_repairs else EXIT.get(run.status, 2))


def execute(engine: Engine, run: Run, as_json: bool) -> typer.Exit:
    say_places(run.config)
    try:
        run = asyncio.run(follow(engine, run, quiet=as_json))
    except (Conflict, ValueError) as exc:
        return fail(exc)
    except KeyboardInterrupt:
        run = engine.get(run.id)
    return finish(engine, run, as_json)


@app.command()
def check(
    path: Annotated[Path, typer.Argument(help="KiCad project, folder or circuit.json.")],
    as_json: Annotated[
        bool, typer.Option("--json", help="Print the finished run as JSON.")
    ] = False,
    repair: Annotated[bool, typer.Option(help="Look for repairs and test them on a copy.")] = True,
    yes: Annotated[bool, typer.Option("--yes", "-y", help=YES)] = False,
    model: Annotated[str | None, typer.Option(help="Model name.")] = None,
    max_cost: Annotated[float | None, typer.Option(help="Spending cap in USD.")] = None,
    worker: WorkerName = None,
    max_calls: MaxCalls = None,
    max_tokens: MaxTokens = None,
    deep: Annotated[bool, typer.Option("--deep", help=DEEP)] = False,
    workspace: Workspace = Path(),
) -> None:
    """Check one design.

    Exit code: 0 passed; 1 findings remain, or it passes only with repairs that you have not
    applied to your files yet; 2 error or incomplete.
    """
    config = RunConfig(repair=repair, require_approval=not yes, deep=deep)
    given = {"model": model, "max_cost_usd": max_cost, "worker": worker, "max_calls": max_calls,
             "max_tokens": max_tokens}  # fmt: skip
    for name, value in given.items():
        if value is not None:
            setattr(config, name, value)
    engine = make_engine(workspace)
    try:
        run = engine.create_run(path.expanduser().absolute(), config, confine=False)
    except (ValueError, OSError) as exc:
        raise fail(exc) from None
    missing(engine, run.config)
    raise execute(engine, run, as_json)


Spec = Annotated[str, typer.Argument(metavar="DESCRIPTION", help="What the board must do.")]
MachineName = Annotated[
    str | None, typer.Option(help="Machine or fab profile that will make it; else generic-fab.")
]
Seed = Annotated[int, typer.Option(help="The same seed tries the same boards.")]
MaxCost = Annotated[float | None, typer.Option(help="Spending cap in USD.")]
ModelName = Annotated[str | None, typer.Option(help="Model name.")]
AsJson = Annotated[bool, typer.Option("--json", help="Print the finished build as JSON.")]


Edge = Annotated[
    str | None,
    typer.Option(
        "--outline",
        metavar="EDGE",
        help="Board edge in mm: fit, 40x30, circle:40, or a file with one corner per line. "
        "It wins over the description.",
    ),
]
Corner = Annotated[float | None, typer.Option(help="Corner radius in mm.")]
Margin = Annotated[float | None, typer.Option(help="Space between parts and edge in mm.")]
LayerCount = Annotated[
    int | None, typer.Option("--layers", metavar="1|2|4", help="Copper layers of the board.")
]


def edge(outline: str | None, corner: float | None, margin: float | None) -> dict:
    return (parse_outline(outline) if outline else {}) | {"corner": corner, "margin": margin}


def author(
    spec: str, workspace: Path, as_json: bool, *, outline: str | None, corner: float | None,
    margin: float | None, plan: Path | None = None, **options,
) -> typer.Exit:  # fmt: skip
    engine = make_engine(workspace)
    builds, approved = engine.builds, None
    try:
        options["outline"] = reshape(None, None, **edge(outline, corner, margin))
        config = BuildConfig(**{k: v for k, v in options.items() if v is not None})
        if plan:
            from .features.plan.command import open_plan

            spec, config, approved = open_plan(plan, config)
        if missing(engine, engine.modules.settle(config)):
            return fail("the chosen model is not ready, so nothing was started")
        build = builds.create(spec, config, approved=approved)
    except (ValueError, OSError) as exc:
        return fail(exc)
    return execute_build(builds, build, as_json)


@app.command()
def build(
    spec: Annotated[
        str | None, typer.Argument(metavar="[DESCRIPTION]", help="What the board must do.")
    ] = None,
    plan: Annotated[
        Path | None, typer.Option("--plan", help="Build this plan, made by: freppy plan --out.")
    ] = None,
    machine: MachineName = None,
    seed: Seed = 0,
    model: ModelName = None,
    max_cost: MaxCost = None,
    worker: WorkerName = None,
    max_calls: MaxCalls = None,
    max_tokens: MaxTokens = None,
    outline: Edge = None,
    corner: Corner = None,
    margin: Margin = None,
    layers: LayerCount = None,
    block: Annotated[
        list[str] | None,
        typer.Option(help="Ready block to offer, or: all. Repeat it for more. Off if left out."),
    ] = None,
    as_json: AsJson = False,
    workspace: Workspace = Path(),
) -> None:
    """Make a board from a description or a plan, stopping at the first legal one.

    Exit code: 0 a legal board that KiCad DRC accepts; 1 no such board; 2 error or incomplete.
    """
    if (spec is None) == (plan is None):
        raise fail("give a description or --plan, not both")
    if plan and block:
        raise fail("a plan already names its parts, so it cannot take blocks")
    if plan and any(x is not None for x in (machine, outline, corner, margin, layers)):
        raise fail("the plan holds machine, edge and layers; change them there")
    raise author(
        spec or "", workspace, as_json, plan=plan, machine=machine, seed=seed, model=model, max_cost_usd=max_cost,
        worker=worker, max_calls=max_calls, max_tokens=max_tokens, outline=outline, corner=corner, margin=margin, layers=layers,
        blocks=block,
    )  # fmt: skip


@app.command()
def maxx(
    spec: Spec,
    candidates: Annotated[
        int, typer.Option("--candidates", "-n", min=2, max=10_000, help="Boards to try.")
    ] = 64,
    machine: MachineName = None,
    seed: Seed = 0,
    model: ModelName = None,
    max_cost: MaxCost = None,
    worker: WorkerName = None,
    max_calls: MaxCalls = None,
    max_tokens: MaxTokens = None,
    outline: Edge = None,
    corner: Corner = None,
    margin: Margin = None,
    layers: LayerCount = None,
    as_json: AsJson = False,
    workspace: Workspace = Path(),
) -> None:
    """Make many boards from a description and keep the best. Exit codes are those of build."""
    raise author(
        spec, workspace, as_json, machine=machine, seed=seed, model=model, max_cost_usd=max_cost,
        worker=worker, max_calls=max_calls, max_tokens=max_tokens,
        candidates=candidates, outline=outline, corner=corner, margin=margin, layers=layers,
    )  # fmt: skip


@app.command()
def relayout(
    build_id: Annotated[str, typer.Argument(metavar="BUILD", help="The build to lay out again.")],
    outline: Edge = None,
    corner: Corner = None,
    margin: Margin = None,
    layers: LayerCount = None,
    machine: Annotated[str | None, typer.Option(help="Another machine or fab profile.")] = None,
    candidates: Annotated[
        int | None, typer.Option("--candidates", "-n", min=1, max=10_000, help="Boards to try.")
    ] = None,
    as_json: AsJson = False,
    workspace: Workspace = Path(),
) -> None:
    """Lay out the circuit of a build again with another edge, layer count or machine.

    It makes a new build, calls no model and costs nothing. What you leave out stays as it was.
    Exit codes are those of build.
    """
    builds = make_engine(workspace).builds
    try:
        changed = reshape(
            builds.edge(build_id), builds.shape(build_id), **edge(outline, corner, margin)
        )
        new = builds.relayout(
            build_id, outline=changed, layers=layers, machine=machine, candidates=candidates
        )
    except (NotFound, Conflict, ValueError, OSError) as exc:
        raise fail(exc) from None
    raise execute_build(builds, new, as_json)


def raise_limits(config: RunConfig | BuildConfig, cost, calls, tokens) -> None:
    given = {"max_cost_usd": cost, "max_calls": calls, "max_tokens": tokens}
    for name, value in given.items():
        if value is not None:
            setattr(config, name, value)


def find_build(engine: Engine, job_id: str) -> Build | None:
    try:
        return engine.builds.get(job_id, full=False)
    except NotFound:
        return None


@app.command()
def resume(
    run_id: Annotated[str, typer.Argument(metavar="RUN", help="A run or a build.")],
    as_json: Annotated[bool, typer.Option("--json")] = False,
    max_cost: Annotated[float | None, typer.Option(help="New total spending cap in USD.")] = None,
    max_calls: Annotated[int | None, typer.Option(min=1, help="New limit on all calls.")] = None,
    max_tokens: Annotated[int | None, typer.Option(min=1, help="New limit on all tokens.")] = None,
    deep: Annotated[bool, typer.Option("--deep", help=DEEP)] = False,
    ask_me: Annotated[
        bool, typer.Option("--ask", help="Ask about each repair, also after a run with --yes.")
    ] = False,
    workspace: Workspace = Path(),
) -> None:
    """Continue an interrupted, stopped or outdated run; unchanged stages are reused.

    A build starts again with the same seed and reuses the model replies already paid for.
    """
    engine = make_engine(workspace)
    try:
        if build := find_build(engine, run_id):
            if deep or ask_me:
                raise ValueError("--deep and --ask are for runs, not for builds")
            raise_limits(build.config, max_cost, max_calls, max_tokens)
            raise execute_build(engine.builds, build, as_json)
        run = engine.get(run_id)
        raise_limits(run.config, max_cost, max_calls, max_tokens)
        run.config.deep = run.config.deep or deep
        run.config.require_approval = run.config.require_approval or ask_me
    except (NotFound, ValueError) as exc:
        raise fail(exc) from None
    raise execute(engine, run, as_json)


@app.command()
def report(
    run_id: Annotated[str, typer.Argument(metavar="RUN")], workspace: Workspace = Path()
) -> None:
    """Print the markdown report of a run."""
    try:
        typer.echo(make_engine(workspace).report(run_id), nl=False)
    except NotFound as exc:
        raise fail(exc) from None


@app.command()
def runs(workspace: Workspace = Path()) -> None:
    """List runs, newest first."""
    found = make_engine(workspace).list_runs()
    for run in found:
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(run.created))
        typer.echo(f"{run.id}  {when}  {run.status:<9}  {plain(run.design_path)}")
    if not found:
        typer.echo("no runs yet")


def bind(port: int | None) -> socket.socket:
    """A listening loopback socket; without an explicit port a busy default is replaced."""
    for candidate in (port,) if port is not None else (DEFAULT_PORT, 0):
        sock = socket.socket()
        # On Windows this option would let two servers share one port.
        if sys.platform != "win32":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", candidate))
            sock.listen()
            return sock
        except OSError as exc:
            sock.close()
            error = exc
    raise fail(f"cannot listen on port {port}: {error}")


def serve(engine: Engine, port: int | None, browser: bool, **options) -> None:
    import uvicorn

    from .server import create_app

    web = create_app(engine, **options)

    class Server(uvicorn.Server):
        async def shutdown(self, sockets=None) -> None:
            # Event streams end only once their chats and runs stop, and the server waits for them.
            await web.state.chats.shutdown()
            await engine.shutdown()
            await super().shutdown(sockets)

    sock = bind(port)
    url = f"http://127.0.0.1:{sock.getsockname()[1]}/"
    config = uvicorn.Config(web, log_level="warning", timeout_graceful_shutdown=2)
    typer.echo(f"freppy is at {url} (Ctrl-C stops it)")
    if browser:
        webbrowser.open(url)
    Server(config).run(sockets=[sock])


app.command()(chat)

Port = Annotated[int | None, typer.Option(min=0, max=65535, help="Port on 127.0.0.1.")]
Browser = Annotated[bool, typer.Option(help="Open a browser window.")]


@app.command()
def gui(
    workspace: Annotated[Path, typer.Argument(help="Folder with designs.")] = Path(),
    port: Port = None,
    browser: Browser = True,
    dev_origin: Annotated[
        list[str] | None, typer.Option(help="Extra allowed origin, for a GUI dev server.")
    ] = None,
) -> None:
    """Serve the GUI for a workspace. A folder that does not exist yet is made."""
    if not workspace.exists() and workspace.parent.is_dir():
        workspace.mkdir()
        typer.echo(f"New folder for your boards: {plain(workspace.absolute())}")
    if not workspace.is_dir():
        raise fail(f"not a folder: {workspace}")
    from .needs import say_needs

    checks = set()
    # The page is up at once; what is missing follows when KiCad and the model have answered.
    serve(make_engine(workspace), port, browser, origins=dev_origin or (),
          on_start=lambda: checks.add(asyncio.create_task(say_needs())))  # fmt: skip


@app.command()
def demo(
    terminal: Annotated[
        bool, typer.Option("--terminal", help="Run here, without a web server.")
    ] = False,
    yes: Annotated[bool, typer.Option("--yes", "-y", help=YES)] = False,
    port: Port = None,
    browser: Browser = True,
) -> None:
    """Run a bundled design with scripted model replies; needs no model and no KiCad.

    It starts a web server on this computer (127.0.0.1) and shows the run in the browser until
    you press Ctrl-C. With --terminal it runs here instead and ends by itself.
    """
    import tempfile

    from .engine.demo import create_demo

    with tempfile.TemporaryDirectory(prefix="freppy-demo-") as folder:
        engine, run = create_demo(Path(folder), require_approval=not yes)
        typer.echo("Demo: the model replies and datasheet facts are scripted.")
        if terminal:
            code = execute(engine, run, False)
            typer.echo(engine.report(run.id))
            raise code
        serve(engine, port, browser, on_start=lambda: engine.start(run.id))


feature_commands(app)
