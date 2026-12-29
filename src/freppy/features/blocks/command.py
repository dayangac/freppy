from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated

import typer

from .library import BlockError, get_block, load_blocks, read_record, status_of


def commands(app: typer.Typer) -> None:
    blocks = typer.Typer(no_args_is_help=True, help="Ready circuit blocks.")
    app.add_typer(blocks, name="blocks")

    @blocks.command("list")
    def list_blocks() -> None:
        """Show every block and how far it is proven."""
        for block in load_blocks().values():
            typer.echo(f"{block.id:20} {status_of(block):22} {block.title}")

    @blocks.command()
    def check(
        names: Annotated[list[str] | None, typer.Argument(help="Blocks; all if left out.")] = None,
        boards: Annotated[bool, typer.Option(help="Also lay out and route each block.")] = True,
        jobs: Annotated[int, typer.Option(help="Processes for the layouts.")] = 3,
        save: Annotated[bool, typer.Option(help="Keep the result as the block's record.")] = False,
        keep: Annotated[Path | None, typer.Option(help="Folder for the KiCad boards.")] = None,
    ) -> None:
        """Check blocks against their documents, the KiCad libraries and KiCad's DRC."""
        from .check import check_block, refuse_kept, save_record

        failed = False
        names = list(dict.fromkeys(names or load_blocks()))
        try:
            for name in names if keep and boards else ():
                refuse_kept(get_block(name), keep)
        except BlockError as e:
            typer.echo(str(e), err=True)
            raise typer.Exit(1) from None
        for name in names:
            block, designs = get_block(name), []
            record = asyncio.run(
                check_block(block, boards=boards, jobs=jobs, keep=keep, on_board=designs.append)
            )
            typer.echo(f"{name}: {'passed' if record.passed else 'not passed'}")
            for line in record.lines:
                typer.echo(f"  {line.check}: {line.result}. {line.detail}")
            failed |= any(x.result == "failed" for x in record.lines)
            if save:
                save_record(block, record, designs[0] if designs else None)
        if failed:
            raise typer.Exit(1)

    @blocks.command()
    def show(name: str) -> None:
        """Show the parts, sources and checks of one block."""
        block = get_block(name)
        typer.echo(f"{block.title}: {status_of(block)}\n{block.about}\n")
        for ref, part in block.parts.items():
            typer.echo(f"  {ref:5} {part.value:18} {part.mpn:24} {part.role}")
        for fact in block.facts:
            typer.echo(f"  {fact.says} [{block.sources[fact.source].title}, page {fact.page}]")
        record = read_record(block)
        for line in record.lines if record else ():
            typer.echo(f"  {line.check}: {line.result}. {line.detail}")
