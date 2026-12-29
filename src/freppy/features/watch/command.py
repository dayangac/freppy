from __future__ import annotations

import asyncio
import contextlib
import time
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer

if TYPE_CHECKING:
    from .watcher import WatchState


def lines(state: WatchState) -> list[str]:
    from ..diff.words import finding_line

    if state.problem:
        return [f"not checked: {state.problem}"]
    f = state.findings
    total = len(f.new) + len(f.same)
    if state.checks == 1:
        return [f"first check: {total} findings; waiting for a save"]
    clock = time.strftime("%H:%M:%S", time.localtime(state.checked))
    counts = f"{len(f.new)} new, {len(f.gone)} gone, {total} in all"
    out = [f"{clock} checked {state.seconds:.1f} s after the save: {counts}"]
    out += [f"  changed: {c}" for c in state.changes]
    out += [f"  new:  {finding_line(x)}" for x in f.new]
    out += [f"  gone: {finding_line(x)}" for x in f.gone]
    return out + [f"  not run: {x}" for x in f.not_run]


def commands(app: typer.Typer) -> None:
    @app.command()
    def watch(
        design: Annotated[Path, typer.Argument(help="KiCad project, board, schematic or folder.")],
        as_json: Annotated[bool, typer.Option("--json", help="One JSON object per save.")] = False,
    ) -> None:
        """Run the free checks each time the design is saved, until Ctrl-C. Costs nothing."""
        from ...cli import fail, make_engine, plain
        from .watcher import Watch

        path = design.expanduser().absolute()
        if not path.exists():
            raise fail(f"{design} does not exist")

        async def follow() -> None:
            watching = Watch(make_engine(path.parent), path.resolve(), design.name)
            watching.start()
            checks, problem = 0, None
            async for state in watching.states():
                if state.status == "stopped":
                    raise fail(state.problem or "the watch ended")
                if state.checks == checks and state.problem == problem:
                    continue
                checks, problem = state.checks, state.problem
                if as_json:
                    typer.echo(state.model_dump_json())
                elif state.checks or problem:
                    for line in lines(state):
                        indent = "  " if line.startswith("  ") else ""
                        typer.echo(indent + plain(line))

        with contextlib.suppress(KeyboardInterrupt):
            asyncio.run(follow())
