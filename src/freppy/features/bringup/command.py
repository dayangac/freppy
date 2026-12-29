from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated

import typer

FORMS = {
    ".md": "markdown", ".html": "page", ".h": "c", ".py": "micropython", ".csv": "csv",
}  # fmt: skip


def commands(app: typer.Typer) -> None:
    @app.command()
    def bringup(
        design: Annotated[str, typer.Argument(help="Board or schematic in the workspace, or run:ID.")],
        output: Annotated[
            Path | None,
            typer.Option("--output", "-o", help="File to write: .html to print, .md, .h (C), .py (MicroPython) or .csv."),
        ] = None,
        arduino: Annotated[bool, typer.Option(help="Write the .h file for an Arduino sketch.")] = False,
        letter: Annotated[bool, typer.Option(help="Print page in Letter size instead of A4.")] = False,
        workspace: Annotated[Path, typer.Option("--workspace", "-w", help="Folder that holds .freppy.")] = Path(),
        as_json: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
    ) -> None:  # fmt: skip
        """Make the sheet for the first test of a board, and the pin table for its firmware. Costs nothing."""
        from ...cli import fail, make_engine, plain
        from ..source import Source
        from .headers import make
        from .markdown import markdown
        from .page import page
        from .service import Service

        engine = make_engine(workspace)
        service = Service(engine)
        try:
            source = (
                Source(run_id=design[4:])
                if design.startswith("run:")
                else Source(design_path=design)
            )
            sheet, made = asyncio.run(service.sheet(source))
            saved = service.entries(source).read()
            if output is None:
                text = sheet.model_dump_json(indent=2) if as_json else markdown(sheet, saved)
            else:
                form = FORMS.get(output.suffix.lower())
                if form is None:
                    raise ValueError(f"the file must end in {', '.join(FORMS)}")
                if form == "markdown":
                    text = markdown(sheet, saved)
                elif form == "page":
                    text = page(sheet, made, saved, "Letter" if letter else "A4")
                else:
                    text = make(
                        "arduino" if arduino and form == "c" else form,
                        sheet.controllers,
                        sheet.name,
                    )
                if output.exists():
                    raise ValueError(f"{output} exists already")
                output.write_text(text, encoding="utf-8")
        except (ValueError, OSError, LookupError, RuntimeError) as exc:
            raise fail(exc) from None
        if output is not None:
            typer.echo(plain(f"wrote {output}"))
        else:
            for line in text.splitlines():
                typer.echo(plain(line) if not as_json else line)
