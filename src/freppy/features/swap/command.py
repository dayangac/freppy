from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated

import typer


def commands(app: typer.Typer) -> None:
    @app.command()
    def swap(
        design: Annotated[str, typer.Argument(help="Board in the workspace, run:ID, or build:ID.")],
        ref: Annotated[str | None, typer.Argument(help="Part to replace, such as C3. Without it they are listed.")] = None,
        part: Annotated[str | None, typer.Argument(help="What you have: Library:Name of a symbol or footprint, or project:Name.")] = None,
        value: Annotated[str | None, typer.Option(help='Its value, such as "100n 25V X7R".')] = None,
        footprint: Annotated[str | None, typer.Option(help="Its footprint, if a symbol comes in several.")] = None,
        pins: Annotated[str | None, typer.Option(help='Its pin order from the data sheet, such as "1 GND, 2 VO, 3 VI".')] = None,
        facts: Annotated[str | None, typer.Option(help='What its data sheet says, such as "25V, 1A, dropout 1.1V, input to 15V".')] = None,
        old_facts: Annotated[str | None, typer.Option(help="The same about the part on the board.")] = None,
        make: Annotated[bool, typer.Option("--make", help="Save a new version with it. The board itself stays as it is.")] = False,
        anyway: Annotated[bool, typer.Option("--anyway", help="With --make: also if the answer cannot be known.")] = False,
        find: Annotated[str | None, typer.Option(help="Search the libraries instead.")] = None,
        workspace: Annotated[Path, typer.Option("--workspace", "-w", help="Folder that holds .freppy.")] = Path(),
        as_json: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
    ) -> None:  # fmt: skip
        """Compare a part of a board with the one you have. Ends with 1 if it does not fit. Costs nothing."""
        from ...cli import fail, make_engine, plain
        from ...parts import use_project
        from ..source import Source
        from .model import Ask
        from .parts import search
        from .service import Service
        from .words import made_text, report

        engine = make_engine(workspace)
        service = Service(engine)

        def named() -> Source:
            if design.startswith("run:"):
                return Source(run_id=design[4:])
            if design.startswith("build:"):
                build_id, _, layout = design[6:].partition(":")
                layout = layout or engine.builds.get(build_id).best or ""
                if not layout:
                    raise ValueError("this build has no finished layout")
                return Source(build_id=build_id, candidate_id=layout)
            return Source(design_path=design)

        async def work(source: Source, ask: Ask):
            if not make:
                return await service.compare(source, ask), None
            made = await service.make(source, ask, anyway)
            if made.build_id:
                build = await engine.builds.wait(made.build_id)
                made.finished = build.status.value == "passed"
                if not made.finished:
                    made.notes.append(
                        f"KiCad's check of this version ended as {build.status.value}"
                    )
            return made.result, made

        try:
            if find is not None:
                use_project(engine.root)
                for hit in search(find):
                    typer.echo(plain(f"{hit.source}  {hit.about}"))
                return
            source = named()
            if ref is None:
                for row in asyncio.run(service.parts(source))[1]:
                    typer.echo(plain(f"{row.ref}  {row.value}  {row.footprint}"))
                return
            if (
                part is None
                and value is None
                and footprint is None
                and facts is None
                and pins is None
            ):
                raise ValueError("say what you have instead: a library part, or --value")
            ask = Ask(
                ref=ref,
                part=part,
                value=value,
                footprint=footprint,
                pins=pins,
                facts=facts,
                old_facts=old_facts,
            )
            found, made = asyncio.run(work(source, ask))
        except (ValueError, OSError, LookupError, RuntimeError) as exc:
            raise fail(exc) from None
        if as_json:
            typer.echo((made or found).model_dump_json(indent=2))
        else:
            for line in (report(found) + (f"\n{made_text(made)}" if made else "")).splitlines():
                typer.echo(plain(line))
        if found.state == "no" or (made and made.finished is False):
            raise typer.Exit(1)
