from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import Field

from ...chat.actions import Action, ActionError, Args, Outcome
from .service import Converted, Desk, Ref

if TYPE_CHECKING:
    from ...chat.agent import Agent

FOLDER = "converted"
MAX_CODE = 3000


class ConvertPart(Args):
    part: str = Field(
        max_length=300,
        description="'Library:Name' or 'project:Name', or the reference of a part of the active design",
    )
    to: Literal["kicad", "frep", "frep-json", "tscircuit", "svg-pcb", "pcb.py", "svg"]


def keep(root: Path, made: Converted) -> str:
    """Write a new file beside the designs; never over one that says something else."""
    folder = root / FOLDER
    if folder.is_symlink():
        raise ActionError(f"{FOLDER} is a link; freppy writes only inside the workspace")
    folder.mkdir(exist_ok=True)
    name = made.output.filename
    for i in range(1, 100):
        path = folder / (name if i == 1 else f"{i}_{name}")
        try:
            with path.open("x", encoding="utf-8") as f:
                f.write(made.output.text)
        except FileExistsError:
            if path.is_symlink() or path.read_text(encoding="utf-8") != made.output.text:
                continue
        return f"{FOLDER}/{path.name}"
    raise ActionError(f"{FOLDER} is full of files with this name")


async def convert_part(agent: Agent, args: ConvertPart) -> Outcome:
    if ":" in args.part:
        ref = Ref(source=args.part)
    else:
        ref = Ref(design=agent.active_design(), part=args.part)
    root = agent.engine.root
    desk = Desk(agent.engine)
    made = await asyncio.to_thread(desk.convert, ref, args.to)
    path = await asyncio.to_thread(keep, root, made)
    proof = made.proof
    said = {
        "exact": f"the copper is the same, largest difference {proof.largest:.4f} mm",
        "differs": f"the copper differs by up to {proof.largest:.4f} mm",
        "not proven": f"not proven: {proof.reason}",
    }[proof.status]
    text = made.output.text
    data = {
        "file": path,
        "proof": said,
        "left_out": made.output.left_out,
        "code": text if len(text) <= MAX_CODE else "too long to show; it is in the file",
        "page": "Parts, in the sidebar, shows the pads and a picture",
    }
    return Outcome(f"{args.part} as {args.to}: {said}", data)


def actions() -> dict[str, Action]:
    return {
        "convert_part": Action(
            ConvertPart,
            "Convert one component footprint to KiCad, FRep, tscircuit, SVG-PCB, pcb.py or SVG, "
            "write it as a new file and prove that the copper is the same. Costs nothing.",
            convert_part,
            free=True,
        )
    }
