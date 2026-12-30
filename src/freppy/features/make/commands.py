import re
import shutil
import tempfile
from pathlib import Path
from typing import Annotated

import typer

from .job import Made, flatness, make
from .setup import (
    CUT_TOOLS,
    MACHINES,
    MODS,
    TRACE_TOOLS,
    Setup,
    make_setup,
    mods_link,
    parse_tool,
    plain_error,
)


def _plain(text: object) -> str:
    return re.sub(r"[\x00-\x1f\x7f-\x9f]+", " ", str(text)).strip()


def report(made: Made) -> list[str]:
    lines = []
    for r in made.reach:
        lines.append(f"{r.side}: {r.ok} of {r.total} nets come out separate and whole")
        lines += [f"  stay joined: {', '.join(g)}" for g in r.joined]
        lines += [
            f"  {p.gap:.3f} mm between {p.a} and {p.b} at {p.x:.2f}, {p.y:.2f}"
            for p in r.places[:20]
        ]
        if r.fits:
            lines.append(f"  a cut of {r.fits:.3f} mm would pass everywhere")
        lines += [f"  falls apart: {n}" for n in r.split] + [f"  is lost: {n}" for n in r.lost]
        lines += [f"  track of {t.net} is left {t.left:.3f} mm wide" for t in r.thin[:20]]
        lines += flatness(r)
    return lines + [f"note: {n}" for n in made.notes]


def make_commands(app: typer.Typer) -> None:
    machines, tools, cutters = ", ".join(MACHINES), ", ".join(TRACE_TOOLS), ", ".join(CUT_TOOLS)
    own = Setup()

    @app.command("make")
    def command(
        board: Annotated[Path, typer.Argument(help="Board file. It is only read.")],
        machine: Annotated[str, typer.Option(help=f"One of {machines}.")] = own.machine,
        tool: Annotated[
            str, typer.Option(help=f"For the traces: {tools}, a diameter in mm, or v<angle>/<tip>.")
        ] = "1/64",
        cutter: Annotated[
            str, typer.Option(help=f"For holes and outline: {cutters}, or a diameter in mm.")
        ] = "1/32",
        cutter_length: Annotated[
            float | None, typer.Option(help="How deep the cutter can cut, in mm.")
        ] = None,
        thickness: Annotated[
            float | None, typer.Option(help="Thickness of the board in mm, instead of the file's.")
        ] = None,
        hole_step: Annotated[float | None, typer.Option(help="Depth of one pass in holes.")] = None,
        cut_step: Annotated[float | None, typer.Option(help="Depth of one pass outside.")] = None,
        passes: Annotated[int, typer.Option(help="Passes around the copper.")] = own.passes,
        depth: Annotated[float, typer.Option(help="Depth of the traces in mm.")] = own.depth,
        copper: Annotated[float, typer.Option(help="Thickness of the copper in mm.")] = own.copper,
        uneven: Annotated[
            float | None,
            typer.Option(help="How far the copper may lie off from Z zero, up or down, in mm."),
        ] = None,
        bite: Annotated[
            float, typer.Option(help="How far the tool may cut into tracks to pass a gap, in mm.")
        ] = own.bite,
        tabs: Annotated[int, typer.Option(help="Tabs that hold the board.")] = own.tabs,
        feed: Annotated[float | None, typer.Option(help="Cutting speed in mm/s.")] = None,
        plunge: Annotated[float | None, typer.Option(help="Plunge speed in mm/s.")] = None,
        spindle: Annotated[int | None, typer.Option(help="Turns per minute, G-code only.")] = None,
        dpi: Annotated[int, typer.Option(help="Resolution of the pictures.")] = own.dpi,
        mods: Annotated[str, typer.Option(help="Address of mods, or of your own copy.")] = MODS,
        out: Annotated[Path | None, typer.Option(help="New folder for the files.")] = None,
    ) -> None:
        """Files to mill or laser a board at home: pictures for mods, G-code or Roland RML.

        Ends with 1 if nets stay joined or fall apart."""
        from ...ingest import IngestError, load

        try:
            setup = make_setup(
                machine=machine, tool=parse_tool(tool, TRACE_TOOLS), passes=passes, depth=depth,
                cutter=parse_tool(cutter, CUT_TOOLS, cutter_length), bite=bite, tabs=tabs, feed=feed,
                plunge=plunge, spindle=spindle, dpi=dpi, thickness=thickness,
                hole_step=hole_step, cut_step=cut_step, copper=copper, uneven=uneven,
            )  # fmt: skip
            link = mods_link(setup.place.program, mods)
            design = load(board)
            target = out or Path(f"{board.stem}-make")
            if target.exists() and (not target.is_dir() or any(target.iterdir())):
                raise ValueError(f"{target} is not empty; name a new folder with --out")
            with tempfile.TemporaryDirectory() as tmp:
                made = make(design, setup, Path(tmp))
                target.mkdir(parents=True, exist_ok=True)
                for path in (Path(tmp) / made.id).iterdir():
                    if path.name != "made.json":
                        shutil.copyfile(path, target / path.name)
        except (ValueError, OSError, IngestError) as error:
            typer.echo(f"error: {_plain(plain_error(error))}", err=True)
            raise typer.Exit(2) from None
        for line in report(made):
            typer.echo(re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", line))
        typer.echo(f"{target}:")
        for file in made.files:
            took = f", about {file.seconds / 60:.0f} min or more" if file.seconds else ""
            typer.echo(f"  {file.name}{took}")
        typer.echo(f"mods: {link}")
        typer.echo(made.caution)
        raise typer.Exit(0 if made.clean else 1)
