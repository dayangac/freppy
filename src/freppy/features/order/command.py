from __future__ import annotations

import asyncio
import re
import tempfile
from pathlib import Path
from typing import Annotated

import typer

MARK = {"stop": "STOP", "look": "look", "fine": "ok"}


def _plain(text: object) -> str:
    return re.sub(r"[\x00-\x1f\x7f-\x9f]+", " ", str(text)).strip()


def _fail(message: object) -> typer.Exit:
    typer.echo(f"error: {_plain(message)}", err=True)
    return typer.Exit(2)


def add(app: typer.Typer) -> None:
    @app.command()
    def order(
        board: Annotated[str, typer.Argument(help="Board file, project folder or build id.")],
        out: Annotated[Path, typer.Option("--out", "-o", help="Folder for the zip.")] = Path(),
        maker: Annotated[
            str, typer.Option("--maker", "-m", help="jlcpcb, pcbway or plain.")
        ] = "jlcpcb",
        compare: Annotated[
            bool, typer.Option("--compare", help="Also list which makers can make the board.")
        ] = False,
        workspace: Annotated[
            Path, typer.Option("--workspace", "-w", help="Folder that holds .freppy.")
        ] = Path(),
    ) -> None:
        """Write the files to order a board. freppy never orders or uploads anything."""
        from ...engine import Engine, NotFound
        from ...export import ExportError
        from ...ingest import IngestError, load
        from ...machine import list_machines
        from ..source import Source
        from .board import find, of_file
        from .makers import get_maker
        from .ready import compare_machines
        from .service import Desk

        try:
            chosen = get_maker(maker)
            path = Path(board).expanduser()
            engine = Engine(workspace)
            if path.exists():
                origin = of_file(engine, path.absolute(), load(path))
            elif re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{6}", board):
                build = engine.builds.get(board)
                if not build.best:
                    raise ValueError("that build has no legal board")
                source = Source(build_id=board, candidate_id=build.best)
                origin = asyncio.run(find(engine, source))
            else:
                raise ValueError(f"{board} is neither a board nor a build")
            with tempfile.TemporaryDirectory(prefix="order-") as tmp:
                desk = Desk(Path(tmp))
                made = desk.order(origin, chosen)
                name, content = desk.zip(origin, chosen)
            out.mkdir(parents=True, exist_ok=True)
            target = out / name
            with target.open("xb") as f:
                f.write(content)
        except FileExistsError as exc:
            raise _fail(f"{exc.filename or out} already exists") from None
        except (IngestError, ExportError, NotFound, ValueError, OSError) as exc:
            raise _fail(exc) from None
        for e in made.entries:
            typer.echo(f"{MARK[e.state]:<5} {_plain(e.title)}")
            if e.detail and e.state != "fine":
                typer.echo(f"      {_plain(e.detail)}")
        if compare:
            typer.echo("")
            for r in compare_machines(origin.design, list_machines()):
                typer.echo(f"{'ok' if r.ok else 'NO':<5} {r.title}")
                for limit in r.limits:
                    typer.echo(f"      {_plain(limit.title)}: {_plain(limit.detail)}")
        typer.echo("")
        typer.echo(f"{'NOT READY. ' if made.stops else ''}Files: {target}")
        if made.stops:
            raise typer.Exit(1)
