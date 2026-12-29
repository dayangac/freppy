from __future__ import annotations

import importlib
import logging
import pkgutil
import re
from collections.abc import Iterator
from contextlib import contextmanager
from functools import cache
from importlib.metadata import entry_points
from typing import TYPE_CHECKING, Any

from .base import Feature

if TYPE_CHECKING:
    import typer
    from fastapi import APIRouter

    from ..chat.actions import Action
    from ..engine import Engine

GROUP = "freppy.features"
NAME = re.compile(r"[a-z][a-z0-9-]{0,30}")
OWN = {"base", "registry", "source"}
log = logging.getLogger(__name__)


def _check(found: Any, where: str) -> Feature:
    if not isinstance(found, Feature):
        raise TypeError(f"{where} is not a Feature")
    if not NAME.fullmatch(found.name):
        raise ValueError(f"{where} has a bad name: {found.name!r}")
    return found


def _own() -> list[tuple[str, Any]]:
    package = importlib.import_module(__package__)
    names = [m.name for m in pkgutil.iter_modules(package.__path__) if m.name not in OWN]
    return [(n, lambda n=n: importlib.import_module(f"{__package__}.{n}").feature) for n in names]


@cache
def load_features() -> tuple[tuple[Feature, ...], dict[str, str]]:
    """The features that work, and why the others do not.

    Only installed code counts. A workspace holds untrusted files, so nothing is loaded from it.
    """
    good: dict[str, Feature] = {}
    bad: dict[str, str] = {}
    for name, get in _own() + [(e.name, e.load) for e in entry_points(group=GROUP)]:
        try:
            feature = _check(get(), name)
            if feature.name in good:
                raise ValueError(f"the name {feature.name!r} is taken")
            good[feature.name] = feature
        except Exception as exc:  # noqa: BLE001
            log.warning("feature %s was left out: %s", name, exc)
            bad[name] = f"{type(exc).__name__}: {exc}"
    return tuple(good.values()), bad


@contextmanager
def _alone(feature: Feature, part: str) -> Iterator[None]:
    """A feature that fails loses this part, and the others go on."""
    try:
        yield
    except Exception as exc:  # noqa: BLE001
        log.warning("feature %s has no %s: %s", feature.name, part, exc)
        load_features()[1][feature.name] = f"{type(exc).__name__}: {exc}"


def feature_router(engine: Engine) -> APIRouter:
    from fastapi import APIRouter

    router = APIRouter(prefix="/api/x")
    good, broken = load_features()
    for feature in good:
        if feature.router:
            with _alone(feature, "endpoints"):
                router.include_router(feature.router(engine), prefix=f"/{feature.name}")

    @router.get("")
    async def listing() -> dict[str, Any]:
        found = [{"name": f.name, "title": f.title, "about": f.about} for f in good]
        return {"features": found, "broken": broken}

    return router


def feature_commands(app: typer.Typer) -> None:
    for feature in load_features()[0]:
        if feature.commands:
            with _alone(feature, "commands"):
                feature.commands(app)


def feature_actions(known: dict[str, Action]) -> dict[str, Action]:
    """What the chat agent can do besides `known`; a feature cannot replace a built-in action."""
    found: dict[str, Action] = {}
    for feature in load_features()[0]:
        if feature.actions:
            with _alone(feature, "chat actions"):
                more = feature.actions()
                if taken := more.keys() & (known.keys() | found.keys()):
                    raise ValueError(f"the action {min(taken)!r} is taken")
                found |= more
    return found
