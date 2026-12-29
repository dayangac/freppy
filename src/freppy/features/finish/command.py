from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Annotated

import typer


def add(app: typer.Typer) -> None:
    @app.command("finish")
    def command(
        board: Annotated[Path, typer.Argument(help="KiCad board or project. It is only read.")],
        out: Annotated[Path, typer.Option("--out", "-o", help="New folder for the finished copy.")],
        routes: Annotated[bool, typer.Option("--routes", help="Route what is open.")] = False,
        vias: Annotated[bool, typer.Option("--vias", help="Add ground vias.")] = False,
        texts: Annotated[bool, typer.Option("--texts", help="Tidy the reference texts.")] = False,
        net: Annotated[
            list[str] | None, typer.Option(help="Route only this net. Can be given again.")
        ] = None,
        ground: Annotated[str | None, typer.Option(help="Name of the ground net.")] = None,
        spacing: Annotated[
            float, typer.Option(min=1, max=50, help="Distance between ground vias in mm.")
        ] = 5,
        under_parts: Annotated[
            bool, typer.Option("--under-parts", help="Allow ground vias under parts.")
        ] = False,
        both_sides: Annotated[
            bool, typer.Option("--both-sides", help="Also use a side that has no copper yet.")
        ] = False,
        thinnest: Annotated[
            float | None, typer.Option(help="Thinnest track in mm, if wider than the board's rule.")
        ] = None,
        seconds: Annotated[
            float, typer.Option(min=5, max=1800, help="Most time for the routing.")
        ] = 180,
        look: Annotated[
            bool, typer.Option("--look", help="Only list what is open, write nothing.")
        ] = False,
    ) -> None:
        """Finish a half-done KiCad board on a copy: open routes, ground vias, reference texts.

        Without a switch it does all three. Ends with 1 if something stays open or KiCad finds a
        new fault."""
        from ...cli import fail, plain
        from ...export import ExportError
        from ...ingest import IngestError
        from . import run, words
        from .board import SUFFIXES
        from .model import Options
        from .origin import board_file

        say = lambda text: typer.echo(plain(text), err=True)
        try:
            source = board_file(board.expanduser().absolute())
            every = not (routes or vias or texts)
            options = Options(
                routes=routes or every, vias=vias or every, texts=texts or every, nets=net or None,
                ground=ground, spacing=spacing, under_parts=under_parts, thinnest=thinnest,
                seconds=seconds, both_sides=both_sides,
            )  # fmt: skip
            if not look and out.exists() and (not out.is_dir() or any(out.iterdir())):
                raise ValueError(f"{out} is not empty; name a new folder with --out")
            with tempfile.TemporaryDirectory(prefix="freppy-finish-") as tmp:
                before = run.look(source, Path(tmp) / "look", options.nets)
                typer.echo(f"{len(before.open)} open connections")
                for one in before.open:
                    typer.echo(f"  {plain(words.link(one))}")
                if look:
                    return
                report = run.finish(source, Path(tmp) / "work", options, say)
                out.mkdir(parents=True, exist_ok=True)
                made = Path(report.file)
                for suffix in SUFFIXES:
                    if made.with_suffix(suffix).is_file():
                        with (out / f"{source.stem}{suffix}").open("xb") as f:
                            f.write(made.with_suffix(suffix).read_bytes())
        except (IngestError, ExportError, ValueError, OSError) as exc:
            raise fail(exc) from None
        for line in words.summary(report):
            typer.echo("  " * line.startswith("  ") + plain(line))
        typer.echo(f"written to {out / f'{source.stem}.kicad_pcb'}")
        judged = report.judged
        faults = judged.new_kinds or any(f.severity == "error" for f in judged.new)
        raise typer.Exit(int(bool(report.left or faults or not judged.agrees)))
