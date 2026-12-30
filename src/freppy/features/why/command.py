from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated

import typer


def commands(app: typer.Typer) -> None:
    @app.command()
    def why(
        design: Annotated[str, typer.Argument(help="Board in the workspace, or build:ID (build:ID:LAYOUT for one layout).")],
        seconds: Annotated[float, typer.Option(min=5, max=600, help="Most time for trying ways out.")] = 60,
        machine: Annotated[str, typer.Option(help="Machine that makes a board of your own. A build has its own.")] = "",
        take: Annotated[int | None, typer.Option(min=1, help="Make a new version of this offer: 1 is the cheapest.")] = None,
        workspace: Annotated[Path, typer.Option("--workspace", "-w", help="Folder that holds .freppy.")] = Path(),
        as_json: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
    ) -> None:  # fmt: skip
        """Say why a board could not be finished, and which changes work. Costs nothing.

        Every offer was tried, and KiCad's DRC accepted it. Ends with 1 if something is open and no
        change was found."""
        from ...cli import fail, make_engine, plain
        from ..source import Source
        from .desk import desk_for, dump
        from .words import report_lines

        engine = make_engine(workspace)
        desk = desk_for(engine)

        async def work():
            if design.startswith("build:"):
                build_id, _, layout = design[6:].partition(":")
                source = Source(build_id=build_id, candidate_id=layout) if layout else None
                job = await desk.start(source, build_id=None if source else build_id, seconds=seconds)
            else:
                job = await desk.start(Source(design_path=design), machine=machine, seconds=seconds)
            try:
                job = await desk.wait(job.id)
            except BaseException:
                await desk.stop(job.id)
                raise
            if job.state == "failed":
                raise ValueError(job.error)
            said = ""
            if take is not None:
                if take > len(job.report.offers):
                    raise ValueError(f"there are only {len(job.report.offers)} offers")
                offer = job.report.offers[take - 1].id
                job = await desk.take(job.id, offer)
                if build_id := job.builds.get(offer):
                    build = await engine.builds.wait(build_id)
                    said = f"new version {build_id}: KiCad {build.kicad}"
                else:
                    said = f"written to {job.copies[offer]}"
            return job, said

        try:
            job, said = asyncio.run(work())
        except (ValueError, OSError, LookupError, RuntimeError) as exc:
            raise fail(exc) from None
        if as_json:
            import json

            typer.echo(json.dumps(dump(job), indent=2))
        else:
            for line in report_lines(job.report):
                typer.echo(plain(line))
            typer.echo(f"{job.report.seconds:g} s")
            if said:
                typer.echo(plain(said))
        raise typer.Exit(int(bool(job.report.causes and not job.report.offers)))
