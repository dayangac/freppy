from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Annotated, get_args

import typer

from ...engine.report import unmeasured
from ...models import ModelJob, RunConfig, WorkerChoice
from .choose import SHIPPED
from .health import SENT, WorkerState, check_endpoint, list_workers, where
from .kicad import kicad_state
from .programs import PROGRAMS
from .settings import HTTP, Endpoint, Settings, load_settings, save_settings

JOBS = get_args(ModelJob)


def _plain(text: object) -> str:
    return re.sub(r"[\x00-\x1f\x7f-\x9f]+", " ", str(text)).strip()


def _stop(message: object) -> typer.Exit:
    typer.echo(f"error: {_plain(message)}", err=True)
    return typer.Exit(2)


def _settings() -> Settings:
    try:
        return load_settings()
    except ValueError as exc:
        raise _stop(exc) from None


def _save(settings: Settings) -> None:
    from .router import checked

    try:
        save_settings(checked(settings))
    except (ValueError, OSError) as exc:
        raise _stop(exc) from None


def _show(state: WorkerState) -> None:
    named = f"{state.title} {state.version or ''}".strip() if state.kind == "program" else ""
    line = f"{state.worker:<16} {state.state}"
    if state.ready:
        line += f", price {state.price}, model runs: {state.model_runs}"
    typer.echo(line + "".join(f", {_plain(x)}" for x in (named, state.address) if x))
    if state.off:
        typer.echo(f"  {PROGRAMS[state.worker].terms}")
    if state.problem:
        typer.echo(f"  {_plain(state.problem)}")
    if state.models:
        typer.echo(f"  models: {_plain(', '.join(state.models[:12]))}")


def add_commands(app: typer.Typer) -> None:
    group = typer.Typer(help="Models that do the work, on the net or on your own computer.")

    @group.callback(invoke_without_command=True)
    def workers(context: typer.Context) -> None:
        if context.invoked_subcommand:
            return
        settings = _settings()
        for state in asyncio.run(list_workers(settings, fresh=True)):
            _show(state)
            if not state.installed and not state.off:
                typer.echo(f"  how to install it: {PROGRAMS[state.worker].install_page}")
        kicad = kicad_state()
        where_is = f", {kicad['version']}, {kicad['path']}" if kicad["path"] else ""
        typer.echo(f"{'kicad':<16} {kicad['state']}{_plain(where_is)}")
        if kicad["problem"]:
            typer.echo(f"  {_plain(kicad['problem'])}")
        typer.echo(f"\ndefault: {where(settings.default or SHIPPED, settings)}")
        for job, choice in settings.jobs.items():
            typer.echo(f"{job}: {where(choice, settings)}")

    @group.command()
    def add(
        name: Annotated[str, typer.Argument(help="Your name for it, such as ollama.")],
        address: Annotated[str, typer.Argument(help="Such as http://localhost:11434/v1")],
        key_env: Annotated[
            str | None, typer.Option(help="Name of the environment variable with the key.")
        ] = None,
        price_in: Annotated[float | None, typer.Option(help="USD per million tokens in.")] = None,
        price_out: Annotated[float | None, typer.Option(help="USD per million tokens out.")] = None,
        context: Annotated[
            int | None, typer.Option(min=2000, help="Tokens that the model takes at once.")
        ] = None,
    ) -> None:
        """Add a server that speaks the OpenAI chat protocol. Nothing is sent to it yet."""
        settings = _settings()
        try:
            made = Endpoint(
                address=address,
                key_env=key_env,
                price_in=price_in,
                price_out=price_out,
                context=context,
            )
            settings = Settings.model_validate(
                settings.model_dump() | {"endpoints": {**settings.endpoints, name: made}}
            )
        except ValueError as exc:
            # The rejected value may be a key, so it is not repeated.
            raise _stop(exc.errors(include_input=False)[0]["msg"]) from None
        _save(settings)
        typer.echo(f"{HTTP}{name}: {made.address} ({made.place})")
        typer.echo(f"Try it with: freppy workers check {name}")

    @group.command()
    def remove(name: str) -> None:
        """Forget an address."""
        settings = _settings()
        if settings.endpoints.pop(name.removeprefix(HTTP), None) is None:
            raise _stop(f"no address with the name {name}")
        _save(settings)

    @group.command()
    def check(name: str) -> None:
        """Ask an address for its models."""
        name = name.removeprefix(HTTP)
        endpoint = _settings().endpoints.get(name)
        if endpoint is None:
            raise _stop(f"no address with the name {name}")
        typer.echo(f"Asking {endpoint.address} ({endpoint.place})")
        state = asyncio.run(check_endpoint(name, endpoint))
        _show(state)
        raise typer.Exit(0 if state.ready else 1)

    @group.command()
    def use(
        worker: Annotated[str, typer.Argument(help="As listed by: freppy workers")],
        model: Annotated[str, typer.Argument(help="Model name.")],
        job: Annotated[
            str | None, typer.Option("--for", help=f"Only for one job: {', '.join(JOBS)}.")
        ] = None,
    ) -> None:
        """Choose the model for all jobs, or for one."""
        settings = _settings()
        if job is not None and job not in JOBS:
            raise _stop(f"unknown job {job}; choose from {', '.join(JOBS)}")
        try:
            choice = WorkerChoice(worker=worker, model=model)
        except ValueError:
            raise _stop("the name is too long") from None
        if job:
            settings.jobs[job] = choice
        else:
            settings.default = choice
        _save(settings)
        typer.echo(f"{job or 'default'}: {where(choice, settings)}")
        if choice != SHIPPED:
            typer.echo(f"{SENT} {where(choice, settings)}")
        if job not in ("build", "chat"):
            trial = RunConfig(worker=choice.worker, model=choice.model)
            if said := unmeasured(trial):
                typer.echo(said)

    @group.command()
    def reset() -> None:
        """Go back to the model that freppy starts with. Addresses stay."""
        _save(_settings().model_copy(update={"default": None, "jobs": {}}))

    @group.command()
    def limits(
        max_calls: Annotated[int | None, typer.Option(min=1)] = None,
        max_tokens: Annotated[int | None, typer.Option(min=1)] = None,
    ) -> None:
        """Set the most calls and tokens for each check, build and chat. Without values: none."""
        given = {"max_calls": max_calls, "max_tokens": max_tokens}
        update = {k: v for k, v in given.items() if v is not None} or given
        _save(_settings().model_copy(update=update))

    @group.command()
    def rules(
        workspace: Annotated[Path, typer.Option("--workspace", "-w")] = Path(),
    ) -> None:
        """Show which limits the project file of a workspace sets."""
        from ...engine import Engine
        from .router import rules_view

        view = rules_view(Engine(workspace))
        if view["error"]:
            raise _stop(view["error"])
        if not view["found"]:
            typer.echo(f"no {view['file']} in this workspace")
            return
        for line in view["limits"]:
            typer.echo(f"{line['name']}: {line['value']}")
        if maker := view["prefer"]["maker"]:
            used = "used if you name none" if view["maker_applies"] else "only a suggestion"
            typer.echo(f"Maker: {_plain(maker)} ({used})")
        for name in view["ignored"]:
            typer.echo(f"ignored, a project file may not set it: {_plain(name)}")

    app.add_typer(group, name="workers")
