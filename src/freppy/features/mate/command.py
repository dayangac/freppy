from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated

import typer


def commands(app: typer.Typer) -> None:
    @app.command()
    def mate(
        design: Annotated[str, typer.Argument(help="Board or schematic in the workspace, or run:ID.")],
        connector: Annotated[str | None, typer.Argument(help="Connector, such as J3. Without it they are listed.")] = None,
        thing: Annotated[str | None, typer.Argument(help="What plugs in, such as qwiic. Without it the known things are listed.")] = None,
        pins: Annotated[str | None, typer.Option(help='Own pin order, such as "1 GND, 2 VCC 3.3V, 3 SCL, 4 SDA".')] = None,
        gives: Annotated[bool, typer.Option(help="With --pins: the thing brings the supply.")] = False,
        variant: Annotated[str | None, typer.Option(help="Which variant, if there are several.")] = None,
        side: Annotated[str | None, typer.Option(help="Side of the board it sits on: top or bottom.")] = None,
        workspace: Annotated[Path, typer.Option("--workspace", "-w", help="Folder that holds .freppy.")] = Path(),
        as_json: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
    ) -> None:  # fmt: skip
        """Compare a connector with the thing that plugs in. Ends with 1 if it does not fit. Costs nothing."""
        from ...cli import fail, make_engine, plain
        from ..source import Source
        from .service import Service, catalog, held
        from .words import report

        service = Service(make_engine(workspace))
        try:
            if side not in (None, "top", "bottom"):
                raise ValueError("the side is top or bottom")
            source = (
                Source(run_id=design[4:])
                if design.startswith("run:")
                else Source(design_path=design)
            )
            bench = asyncio.run(service.bench(source))
            if connector is None:
                for plug in bench.plugs():
                    nets = ", ".join(n or "-" for n in plug.nets[:12])
                    typer.echo(plain(f"{plug.ref}  {plug.value}  {plug.pins} pins: {nets}"))
                return
            if thing is None and pins is None:
                for item in catalog():
                    names = ", ".join(v.id for v in item.variants)
                    typer.echo(plain(f"{item.id:<8} {item.title} ({names})"))
                return
            found = held(bench, connector, thing, pins, variant, side, gives)
        except (ValueError, OSError, LookupError, RuntimeError) as exc:
            raise fail(exc) from None
        if as_json:
            typer.echo(found.model_dump_json(indent=2))
        else:
            for line in report(found).splitlines():
                typer.echo(plain(line))
        if found.state == "no":
            raise typer.Exit(1)
