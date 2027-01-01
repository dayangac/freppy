from __future__ import annotations

import re

import typer


def plain(text: object) -> str:
    """Design text is untrusted, so it must not reach the terminal as control codes."""
    return re.sub(r"[\x00-\x1f\x7f-\x9f]+", " ", str(text)).strip()


def fail(message: object) -> typer.Exit:
    typer.echo(f"error: {plain(message)}", err=True)
    return typer.Exit(2)
