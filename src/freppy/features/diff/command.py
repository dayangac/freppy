from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer

if TYPE_CHECKING:
    from ...engine import Engine
    from .model import Comparison
    from .sources import Side

_JOB = re.compile(r"(run|build):([^:/]+)(?::([^:]+))?")
Root = Annotated[Path, typer.Option("--workspace", "-w", help="Folder that holds .freppy.")]


def parse_sides(engine: Engine, a: str, b: str | None) -> tuple[Side, Side]:
    """What the two words of the command line name: files, revisions, a check or layouts."""
    from .sources import Side

    if b is None and (job := _JOB.fullmatch(a)) and job[1] == "run" and not job[3]:
        return Side(run_id=job[2]), Side(run_id=job[2], version="repaired")
    if b is None:
        return Side(design_path=a, revision="HEAD"), Side(design_path=a)
    first, second = (_side(engine, x) for x in (a, b))
    if first is None and second is not None and second.design_path:
        first = Side(design_path=second.design_path, revision=a)
    if second is None and first is not None and first.design_path:
        second = Side(design_path=first.design_path, revision=b)
    if first is None or second is None:
        raise ValueError(f"there is no design {a if first is None else b}")
    return first, second


def _side(engine: Engine, text: str) -> Side | None:
    from .sources import Side

    if (engine.root / text).exists():
        return Side(design_path=text)
    if job := _JOB.fullmatch(text):
        if job[1] == "run":
            return Side(run_id=job[2], version=job[3] or "original")
        if not job[3]:
            raise ValueError(f"name a layout too, as in {text}:LAYOUT")
        return Side(build_id=job[2], candidate_id=job[3])
    revision, colon, path = text.partition(":")
    return Side(design_path=path, revision=revision) if colon and revision and path else None


async def compared(engine: Engine, a: Side, b: Side, findings: bool) -> Comparison:
    from .sources import compare_sides, opened

    async with opened(engine, a, confine=False) as one, opened(engine, b, confine=False) as two:
        return (await compare_sides(engine, one, two, findings=findings))[0]


def commands(app: typer.Typer) -> None:
    @app.command()
    def diff(
        a: Annotated[
            str, typer.Argument(help="Old version: a file, REVISION:FILE, REVISION, run:ID or build:ID:LAYOUT.")
        ],
        b: Annotated[
            str | None, typer.Argument(help="New version. Without it, A is compared with the last commit.")
        ] = None,
        workspace: Root = Path(),
        as_json: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
        findings: Annotated[bool, typer.Option(help="Also compare the free checks.")] = True,
        exit_code: Annotated[
            bool, typer.Option("--exit-code", help="Exit with 1 if anything differs.")
        ] = False,
    ) -> None:  # fmt: skip
        """Compare two versions of a design. Costs nothing."""
        from ...cli import fail, make_engine, plain
        from .words import text

        engine = make_engine(workspace)
        try:
            found = asyncio.run(compared(engine, *parse_sides(engine, a, b), findings))
        except (ValueError, OSError, LookupError, RuntimeError) as exc:
            raise fail(exc) from None
        if as_json:
            typer.echo(found.model_dump_json(indent=2))
        else:
            for line in text(found):
                indent = "  " if line.startswith("  ") else ""
                typer.echo(indent + plain(line))
        f = found.findings
        if exit_code and (found.changes or (f and (f.new or f.gone))):
            raise typer.Exit(1)
