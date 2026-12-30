from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated

import typer


def commands(app: typer.Typer) -> None:
    @app.command()
    def firmware(
        code: Annotated[str | None, typer.Argument(help="File or folder with the firmware, inside the workspace. Without it they are listed.")] = None,
        design: Annotated[str | None, typer.Argument(help="Board in the workspace, run:ID, or build:ID. Without it only the pins are read.")] = None,
        ref: Annotated[str | None, typer.Option(help="Which controller runs the code, if the board has several, such as U1.")] = None,
        board: Annotated[str | None, typer.Option(help="Board that the code is built for, such as esp32dev, if the project does not say it.")] = None,
        text: Annotated[bool, typer.Option("--text", help="Print the pins as a description for freppy build.")] = False,
        workspace: Annotated[Path, typer.Option("--workspace", "-w", help="Folder that holds .freppy.")] = Path(),
        as_json: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
    ) -> None:  # fmt: skip
        """Read the pins out of a firmware project and hold them against a board. Ends with 1 if they do not match. Costs nothing."""
        from ...cli import fail, make_engine, plain
        from ..source import Source
        from .model import Ask
        from .service import Service
        from .text import program_text, report

        engine = make_engine(workspace)
        service = Service(engine)

        def named(design: str) -> Source:
            if design.startswith("run:"):
                return Source(run_id=design[4:])
            if design.startswith("build:"):
                build_id, _, layout = design[6:].partition(":")
                layout = layout or engine.builds.get(build_id).best or ""
                if not layout:
                    raise ValueError("this build has no finished layout")
                return Source(build_id=build_id, candidate_id=layout)
            return Source(design_path=design)

        def show(some: str) -> None:
            for line in some.splitlines():
                typer.echo(plain(line))

        try:
            if code is None:
                show("\n".join(f"{x.path}  {x.kind}" for x in asyncio.run(service.found())))
                return
            if design is None or text:
                program, described = asyncio.run(service.read(code))
                if as_json:
                    typer.echo(program.model_dump_json(indent=2))
                elif text and not described:
                    raise ValueError("no pin was found in this code")
                else:
                    show(described if text else program_text(program))
                return
            ask = Ask(path=code, ref=ref, board=board)
            found = asyncio.run(service.compare(named(design), ask))
        except (ValueError, OSError, LookupError, RuntimeError) as exc:
            raise fail(exc) from None
        if as_json:
            typer.echo(found.model_dump_json(indent=2))
        else:
            show(report(found))
        if found.state == "no":
            raise typer.Exit(1)
