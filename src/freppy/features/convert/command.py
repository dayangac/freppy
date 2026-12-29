from __future__ import annotations

import re
from pathlib import Path
from typing import Annotated

import typer

FORMAT_HELP = "kicad, frep, frep-json, tscircuit, svg-pcb, pcb.py or svg."


def _plain(text: object) -> str:
    return re.sub(r"[\x00-\x1f\x7f-\x9f]+", " ", str(text)).strip()


def _fail(message: object) -> typer.Exit:
    typer.echo(f"error: {_plain(message)}", err=True)
    return typer.Exit(2)


def add(app: typer.Typer) -> None:
    @app.command()
    def convert(
        source: Annotated[
            str,
            typer.Argument(help="Library:Part, a library such as Package_SO, a file or a folder."),
        ],
        to: Annotated[str, typer.Option("--to", "-t", help=FORMAT_HELP)] = "frep",
        out: Annotated[
            Path | None,
            typer.Option("--out", "-o", help="Folder. Without it, one part is printed."),
        ] = None,
        part: Annotated[
            str | None, typer.Option("--part", "-p", help="Name of one part in a file of many.")
        ] = None,
        check: Annotated[
            bool, typer.Option("--check", help="Also list what looks wrong with the part.")
        ] = False,
        symbol: Annotated[
            str | None, typer.Option("--symbol", help="KiCad symbol to check the pins against.")
        ] = None,
        compare: Annotated[
            str | None, typer.Option("--compare", help="A second part; show what differs.")
        ] = None,
        save: Annotated[
            str | None, typer.Option("--save", help="Keep the part in this workspace by this name.")
        ] = None,
        workspace: Annotated[
            Path, typer.Option("--workspace", "-w", help="Folder that holds .freppy.")
        ] = Path(),
    ) -> None:
        """Turn a part, or a whole library, into another format and prove the copper is the same.

        Exit code: 0 every part is exact; 1 some differ, are not proven or were refused; 2 error.
        """
        from ...ingest import IngestError
        from ...parts import use_project
        from .batch import convert_all, loaders
        from .errors import ConvertError
        from .formats import format_of
        from .service import convert as convert_one
        from .service import differ, view
        from .shelf import Shelf

        use_project(workspace)
        try:
            format_of(to)
            rows = loaders(source)
            if part is not None:
                rows = [r for r in rows if r[0] == part]
                if not rows:
                    raise ConvertError(f"no part {part!r} in {source}")
            single = len(rows) == 1
            if (check or symbol or compare or save) and not single:
                raise ConvertError(f"{source} has {len(rows)} parts; choose one with --part")
            if compare:
                other = loaders(compare)
                if len(other) != 1:
                    raise ConvertError(f"{compare} has {len(other)} parts")
                raise typer.Exit(_compare(differ(rows[0][1](), other[0][1]()).proof))
            if save:
                typer.echo(f"Saved as {Shelf(workspace).save(rows[0][1](), save)}")
                return
            if check or symbol:
                seen = view(rows[0][1](), symbol)
                for c in seen.checks:
                    typer.echo(f"{c.state:<5} {_plain(c.title)}")
                    if text := c.detail or ", ".join(c.pads[:20]):
                        typer.echo(f"      {_plain(text)}")
                raise typer.Exit(1 if any(c.state == "fault" for c in seen.checks) else 0)
            if out is None:
                if not single:
                    raise ConvertError(f"{source} has {len(rows)} parts; name a folder with --out")
                made = convert_one(rows[0][1](), to)
                typer.echo(made.output.text, nl=False)
                typer.echo(f"{_said(made.proof)}", err=True)
                raise typer.Exit(0 if made.proof.status == "exact" else 1)
            done = 0

            def tell(row) -> None:
                nonlocal done
                done += 1
                if done % 200 == 0:
                    typer.echo(f"{done} of {len(rows)}", err=True)

            summary = convert_all(rows, to, out, tell=tell)
        except (ConvertError, IngestError, ValueError, OSError) as exc:
            raise _fail(exc) from None
        for row in summary.rows:
            if row.status != "exact":
                size = f", {row.largest:.4f} mm" if row.status == "differs" and row.largest else ""
                typer.echo(f"{row.status:<10} {_plain(row.part)}{size}: {_plain(row.reason)}")
        counts = summary.counts
        typer.echo(", ".join(f"{counts[k]} {k}" for k in
                             ("exact", "differs", "not proven", "refused") if counts[k]))  # fmt: skip
        typer.echo(f"Files: {out}")
        if summary.licence:
            typer.echo(summary.licence)
        raise typer.Exit(0 if counts["exact"] == len(summary.rows) else 1)


def _said(proof) -> str:
    if proof.status == "exact":
        return f"exact: read back by the {proof.judge}, largest difference {proof.largest:.4f} mm"
    if proof.status == "differs":
        return f"DIFFERS: largest difference {proof.largest:.4f} mm"
    return f"NOT PROVEN: {_plain(proof.reason)}"


def _compare(proof) -> int:
    same = proof.status == "exact"
    typer.echo("The copper is the same" if same else "The copper differs")
    for name, pads in (("only in the first", proof.missing), ("only in the second", proof.added)):
        if pads:
            typer.echo(f"  {name}: {_plain(', '.join(pads))}")
    for old, new in proof.renamed.items():
        typer.echo(f"  pad {_plain(old)} is called {_plain(new)}")
    for p in proof.pads:
        if p.worst > 0.002 or p.problem:
            typer.echo(f"  pad {_plain(p.number) or '(no number)'}: "
                       f"{p.worst:.3f} mm {_plain(p.problem)}".rstrip())  # fmt: skip
    return 0 if same else 1
