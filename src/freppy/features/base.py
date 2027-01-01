from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import typer
    from fastapi import APIRouter

    from ..chat.actions import Action
    from ..engine import Engine


@dataclass(frozen=True)
class Feature:
    """One add-on. The callables run late, so a feature may import freely inside them.

    `router` gets no prefix: its paths are served under `/api/x/<name>`.
    """

    name: str
    title: str
    about: str = ""
    router: Callable[[Engine], APIRouter] | None = None
    commands: Callable[[typer.Typer], None] | None = None
    actions: Callable[[], dict[str, Action]] | None = None


def late(package: str, target: str) -> Callable[..., Any]:
    """`module:name` inside `package`, imported at the first call. A plain value is returned as is."""
    module, _, name = target.partition(":")

    def call(*args: Any) -> Any:
        found = getattr(import_module(f".{module}", package), name)
        return found(*args) if callable(found) else found

    return call
