from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Annotated

import typer


def _plain(text: object) -> str:
    return re.sub(r"[\x00-\x1f\x7f-\x9f]+", " ", str(text)).strip()


def _fail(message: object) -> typer.Exit:
    typer.echo(f"error: {_plain(message)}", err=True)
    return typer.Exit(2)


def add(app: typer.Typer) -> None:
    @app.command()
    def schematic(
        board: Annotated[str, typer.Argument(help="Build id, or a design without KiCad sheets.")],
        out: Annotated[Path, typer.Option("--out", "-o", help="Folder for the project.")] = Path(),
        zipped: Annotated[bool, typer.Option("--zip", help="Write one zip.")] = False,
        workspace: Annotated[
            Path, typer.Option("--workspace", "-w", help="Folder that holds .freppy.")
        ] = Path(),
    ) -> None:
        """Write a KiCad project with a schematic that belongs to the board."""
        from ...engine import Engine, NotFound
        from ...export import ExportError
        from ...ingest import IngestError
        from ..source import Source
        from .service import Desk, find

        try:
            engine = Engine(workspace)
            if re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{6}", board):
                build = engine.builds.get(board)
                if not build.best:
                    raise ValueError("that build has no legal board")
                source = Source(build_id=board, candidate_id=build.best)
            else:
                source = Source(design_path=board)
            desk = Desk()
            origin = asyncio.run(find(engine, source))
            made = desk.project(origin)
            proof = desk.proof(origin)
            if zipped:
                out.mkdir(parents=True, exist_ok=True)
                target = out / f"{made.name}-kicad.zip"
                with target.open("xb") as f:
                    f.write(made.zipped())
            else:
                target = out / made.name
                made.write(target)
        except FileExistsError as exc:
            raise _fail(f"{exc.filename or exc} already exists") from None
        except (IngestError, ExportError, NotFound, ValueError, OSError) as exc:
            raise _fail(exc) from None
        for problem in proof.problems:
            typer.echo(f"FAULT {_plain(problem)}")
        for note in proof.circuit:
            typer.echo(f"look  {_plain(note)}")
        same = "same netlist as the design" if proof.ok else "NOT PROVEN"
        typer.echo(f"{proof.pins} pins, {same}. Files: {target}")
        if not proof.ok:
            raise typer.Exit(1)
