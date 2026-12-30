from __future__ import annotations

from .chip import line_of, table_named
from .model import CodePin, Program, Result
from .words import ANSWER

MOST_TEXT = 7800
_WAY = {"input": "input", "output": "output", "both": "both ways", "unknown": "direction not stated"}
_KIND = {
    "arduino": "Arduino", "idf": "ESP-IDF", "pico": "Pico SDK", "python": "MicroPython", "circuitpython": "CircuitPython",
    "cubemx": "STM32CubeMX", "hal": "STM32 HAL", "zephyr": "Zephyr",
}  # fmt: skip


def counts_gpio(program: Program) -> bool:
    """The project names a board on which a number in the code is a GPIO number."""
    table = table_named(program.board) if program.board else None
    chip = line_of(program.chip) or (line_of(table.chip) if table else "")
    return chip.startswith(("ESP32", "RP2")) and not (table and table.key == "arduino_nano_nora")


def pin_words(p: CodePin, gpio: bool = False) -> str:
    """The pin as the code numbers it. A bare number stays one, because it is no package pin."""
    raw = p.raw.removeprefix("GPIO_NUM_")
    if (p.numbering == "gpio" or (gpio and p.numbering in {"number", "analog"})) and raw.isdigit():
        return f"GPIO{raw}"
    if p.numbering == "analog":
        return f"analogRead number {raw}"
    return f"Arduino pin {raw}" if p.numbering == "number" else raw


def requirement(program: Program) -> str:
    """The pin table as the description of a board, for a build or the chat."""
    if not program.pins:
        return ""
    kind = _KIND.get(program.kind or "", "")
    lines = [f"A board for an existing {kind} firmware.".replace("  ", " ")]
    table = table_named(program.board) if program.board else None
    if chip := program.chip or (table.chip if table else ""):
        lines.append(f"Controller: {chip}.")
    if program.board:
        lines.append(f"The code is built for the board {program.board}.")
    if not (program.chip or program.board):
        lines.append("The code does not state its controller.")
    gpio = counts_gpio(program)
    lines += ["", "The firmware uses these pins. Keep them as they are:"]
    for p in program.pins:
        said = ", ".join(x for x in (p.name, p.role, _WAY[p.direction], p.about) if x)
        lines.append(f"- {pin_words(p, gpio)}: {said}")
    if program.not_read:
        lines += ["", "These places of the code could not be read, so their pins are not known:"]
        lines += [f"- {x.text[:80]} ({x.file} line {x.line})" for x in program.not_read[:20]]
    return "\n".join(lines)[:MOST_TEXT]


def program_text(program: Program) -> str:
    lines = [f"{program.path}: {_KIND.get(program.kind or '', 'unknown kind')}, {len(program.pins)} pins"]
    gpio = counts_gpio(program)
    for p in program.pins:
        name = f"{p.name}  " if p.name else ""
        lines.append(f"  {pin_words(p, gpio)}  {name}{p.role or _WAY[p.direction]}  {p.file}:{p.line}")
    lines += [f"  Not read: {x.text}, because {x.why}  {x.file}:{x.line}" for x in program.not_read]
    lines += [f"  {n}" for n in program.notes]
    return "\n".join(lines)


def said(result: Result) -> str:
    return f"{ANSWER[result.state]}: {result.headline}"


def report(result: Result) -> str:
    lines = [said(result)]
    if result.table:
        lines.append(result.table)
    for r in result.rows:
        name = f"{r.name} " if r.name else ""
        where = f"pin {r.number}" if r.number else "no pin"
        lines.append(f"  {name}{r.raw}  {r.code or '?'} {where}  {r.net or 'no net'}  {ANSWER[r.state]}  {r.file}:{r.line}")
    for state, title in (("bad", "Does not match"), ("open", "Cannot be known"), ("note", "Notes")):
        some = [r for r in result.reasons if r.state == state]
        if some:
            lines.append(title)
            lines += [f"  {r.text}{f'  {r.file}:{r.line}' if r.file else ''}" for r in some]
    if result.unused:
        lines += ["On the board, but not in the code", *(f"  {x}" for x in result.unused)]
    if result.programs:
        lines += ["Programs", *(f"  {x}" for x in result.programs)]
    return "\n".join([*lines, result.not_compared])
