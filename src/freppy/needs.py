from __future__ import annotations

import asyncio
import re
import sys

import typer

from .features.workers.choose import SHIPPED
from .features.workers.health import WorkerState, list_workers
from .features.workers.kicad import kicad_state
from .features.workers.programs import PROGRAMS
from .features.workers.settings import load_settings
from .models import BuildConfig, Model, RunConfig

KICAD = 9
KICAD_PAGE = "https://www.kicad.org/download/"
WITHOUT_KICAD = (
    "Still works: looking at a board file (.kicad_pcb), tscircuit designs, files for a mill and "
    "the demo. Does not work: reading schematics, KiCad's own checks, order files and the proof "
    "of a built board."
)
WITHOUT_MODEL = (
    "Still works: what needs no model, such as editing by hand, files for a mill and, with KiCad, "
    "its checks and order files. Does not work: chat, building from a description, and the search "
    "for circuit mistakes."
)
AGAIN = "Then start freppy again."


class Need(Model):
    """Something that is missing on this computer."""

    name: str
    problem: str
    works: str
    steps: list[str]
    # Without it a job cannot do its work, and that is certain.
    blocks: bool = False


def _kicad_steps() -> list[str]:
    if sys.platform == "darwin":
        how = f"Load KiCad {KICAD} from {KICAD_PAGE} and drag it to Applications."
    elif sys.platform == "win32":
        how = f"Load the KiCad {KICAD} installer from {KICAD_PAGE} and run it."
    else:
        how = (
            f"Install KiCad {KICAD} as a package of your system, see {KICAD_PAGE}. "
            "freppy does not find a Flatpak, because that has no kicad-cli on PATH."
        )
    return [how, "If KiCad is in an unusual place, set KICAD_CLI to the full path of kicad-cli.",
            AGAIN]  # fmt: skip


def _kicad() -> Need | None:
    state = kicad_state()
    if state["state"] == "Connected":
        return None
    # The usual message repeats the steps below.
    unset = state["state"] == "Not installed" and "does not exist" not in state["problem"]
    problem = "It was not found on this computer." if unset else state["problem"].rstrip(".") + "."
    return Need(name="KiCad", problem=problem, works=WITHOUT_KICAD, steps=_kicad_steps())


def _model(state: WorkerState) -> Need:
    if state.kind == "address":
        problem = state.problem or "It cannot be used now."
        steps = ["Set the variable in the terminal in which you start freppy.", AGAIN]
        return Need(name=state.title, problem=problem, works=WITHOUT_MODEL, steps=steps,
                    blocks=state.signed_in is False)  # fmt: skip
    program = PROGRAMS[state.worker]
    steps = [] if state.installed else [f"Install it: {program.install_page}"]
    if state.off:
        steps.insert(0, "Switch it on: page Integrations.")
    if not state.installed or state.signed_in is False:
        steps.append(f"Sign in with the program itself: {' '.join(program.sign_in)}. "
                     "freppy never asks for a password or key.")  # fmt: skip
    steps += [AGAIN, "Or choose another model: page Integrations, or freppy workers."]
    problem = f"The chosen model needs {program.title} ({program.exe}). {state.problem}".strip()
    sure = not state.installed or state.signed_in is False or state.too_old or bool(state.off)
    return Need(name=state.title, problem=problem, works=WITHOUT_MODEL, steps=steps, blocks=sure)


async def find_needs(chosen: set[str], workers: list[WorkerState]) -> list[Need]:
    """What is missing for KiCad and the chosen workers. Contacts no address."""
    kicad = await asyncio.to_thread(_kicad)
    models = [_model(w) for w in workers if w.worker in chosen and not w.ready]
    return [*([kicad] if kicad else []), *models]


def print_needs(needs: list[Need]) -> None:
    for need in needs:
        lines = [f"\nMissing: {need.name}. {need.problem}", f"  {need.works}"]
        lines += [f"  - {step}" for step in need.steps]
        # The version of a program is text from outside.
        plain = [re.sub(r"[\x00-\x09\x0b-\x1f\x7f-\x9f]", " ", x) for x in lines]
        typer.echo("\n".join(plain), err=True)


async def say_needs(config: RunConfig | BuildConfig | None = None) -> list[Need]:
    """Print what is missing for one job, or for the settings of the user."""
    try:
        settings = load_settings()
    except ValueError as exc:
        typer.echo(f"error: {exc}", err=True)
        return []
    if config:
        chosen = {config.worker, *(c.worker for c in config.jobs.values())}
    else:
        chosen = {c.worker for c in [settings.default or SHIPPED, *settings.jobs.values()]}
    needs = await find_needs(chosen, await list_workers(settings))
    print_needs(needs)
    return needs
