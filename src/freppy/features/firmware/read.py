from __future__ import annotations

import re
from pathlib import Path

from .c import CReader
from .files import C, ReadError, Tree, gather, programs
from .model import NotRead, Program
from .preprocess import flags_of


def kind_of(tree: Tree) -> str | None:
    """Which family the C code belongs to."""
    text = "\n".join(tree.texts[n] for n in tree.of(*C))
    if tree.of(".ino", ".pde") or re.search(r"#\s*include\s*[<\"]Arduino\.h", text) or re.search(r"\bpinMode\s*\(", text):
        return "arduino"
    for kind, pattern in (
        ("pico", r"pico/stdlib\.h|hardware/gpio\.h"),
        ("idf", r"driver/\w+\.h|\bapp_main\b|esp_\w+\.h"),
        ("hal", r"HAL_GPIO_|stm32\w+_hal"),
    ):
        if re.search(pattern, text):
            return kind
    return "arduino" if re.search(r"<avr/io\.h>|\bDDR[A-F]\b", text) else None


def read(root: Path, path: str, of_chip=None) -> Program:
    """The pins of one firmware project. Nothing in it is run."""
    tree = gather(root, path)
    try:
        return read_tree(tree, of_chip)
    except RecursionError:
        raise ReadError("the code is nested too deeply to be read") from None


def read_tree(tree: Tree, of_chip=None) -> Program:
    from .cube import read_ioc
    from .python import read_python
    from .zephyr import read_overlay

    found = Program(path=tree.path, files=len(tree.texts))
    found.programs = programs(tree)
    if found.programs:
        found.notes.append(f"There are {len(found.programs)} programs in this folder. Name one of them.")
        return found
    flags, found.board, found.chip, notes = flags_of(tree)
    found.notes += notes
    if of_chip:
        flags.of_chip = of_chip
    for name, why in tree.left:
        found.not_read.append(NotRead(text=name, why=why, file=name, line=0))
    if tree.of(".ioc"):
        read_ioc(tree, found)
        return found
    if tree.of(".overlay"):
        read_overlay(tree, found)
        return found
    if tree.of(".py") and not tree.of(*C):
        read_python(tree, found)
        return found
    found.kind = kind_of(tree)
    try:
        reader = CReader(tree, flags)
        reader.read()
    except ValueError as exc:
        raise ReadError(str(exc)) from None
    pins, missed, more = reader.result()
    found.pins, found.notes = pins, found.notes + more
    found.not_read += missed
    if reader.serial:
        found.serial = f"{reader.serial.file}:{reader.serial.line}"
    if found.kind in {"idf", "pico"}:
        for p in found.pins:
            p.numbering = "gpio" if p.numbering == "number" else p.numbering
    return found
