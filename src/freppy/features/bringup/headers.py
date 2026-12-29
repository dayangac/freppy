from __future__ import annotations

import re

from .model import Controller, PinRow

FORMATS = {
    "c": ("board_pins.h", "text/x-c", "C header"),
    "arduino": ("board_pins_arduino.h", "text/x-c", "Arduino header"),
    "micropython": ("board_pins.py", "text/x-python", "MicroPython"),
    "csv": ("board_pins.csv", "text/csv", "Table"),
}
NO_OVERLAY = "A Zephyr overlay is not offered: nothing here can prove that it is right."


class NoHeader(ValueError):
    """Why a file cannot be made for these controllers."""


def _say(text: str) -> str:
    """Design text inside a comment: one line, and nothing that ends or continues it."""
    text = re.sub(r"[^\x20-\x7e]+", " ", text)
    return re.sub(r"\*/|/\*|//|\\|\?\?", " ", text).strip()


def _note(row: PinRow) -> str:
    said = [f"{row.code}, package pin {row.number}, net {row.net}"]
    if row.also:
        said.append(f"the same package pin is also {', '.join(row.also)}")
    if row.direction != "unknown":
        said.append({"input": "input", "output": "output", "both": "both ways"}[row.direction])
    if row.on:
        said.append(", ".join(row.on[:4]) + (" and more" if len(row.on) > 4 else ""))
    if row.reserved:
        said.append(f"CAREFUL: {row.reserved}")
    return _say("; ".join(said))


def _named(chips: list[Controller]) -> list[tuple[Controller, PinRow, str]]:
    """Every named pin. With several controllers the name starts with the part."""
    found, taken = [], set()
    for chip in chips:
        before = re.sub(r"[^A-Za-z0-9]+", "_", chip.ref).upper() + "_" if len(chips) > 1 else ""
        for row in chip.rows:
            if not row.label:
                continue
            base, count = before + row.label, 1
            name = base
            while name in taken:
                count += 1
                name = f"{base}_{count}"
            taken.add(name)
            found.append((chip, row, name))
    return found


def _left(chips: list[Controller]) -> list[str]:
    """One line for each wired pin that has no name here."""
    found = [
        _say(f"{chip.ref} pin {x.number} ({x.name}), net {x.net}: {x.why}.")
        for chip in chips
        for x in chip.left
    ]
    if not found:
        return []
    return ["Wired pins that are left out. Pins named as supply or ground are not listed.", *found]


def _title(chips: list[Controller], board: str) -> str:
    who = ", ".join(f"{c.ref} {c.value}" for c in chips)
    return _say(f"Pins of {who} on {board}. Made from the circuit.")


def c_header(chips: list[Controller], board: str) -> str:
    out = [f"/* {_title(chips, board)} */"]
    out += [f"/* {_say(c.marks)} */" for c in chips]
    out += ["#ifndef BOARD_PINS_H", "#define BOARD_PINS_H", ""]
    for _, row, name in _named(chips):
        out.append(f"/* {_note(row)} */")
        code = row.code or ""
        if m := re.fullmatch(r"P([A-K])(\d+)", code):
            out += [f"#define BOARD_{name}_PORT '{m[1]}'", f"#define BOARD_{name}_BIT {m[2]}"]
        elif m := re.fullmatch(r"P(\d)\.(\d+)", code):
            out += [f"#define BOARD_{name}_PORT {m[1]}", f"#define BOARD_{name}_BIT {int(m[2])}"]
        elif m := re.fullmatch(r"GPIO(\d+)", code):
            out.append(f"#define BOARD_{name}_GPIO {m[1]}")
        else:
            out.append(f'#define BOARD_{name}_NAME "{_say(code)}"')
    out += [f"/* {x} */" for x in _left(chips)]
    return "\n".join([*out, "", "#endif", ""])


# variants/standard/pins_arduino.h of the Arduino AVR core.
_AVR328 = {
    **{f"PD{i}": str(i) for i in range(8)},
    **{f"PB{i}": str(8 + i) for i in range(6)},
    **{f"PC{i}": f"A{i}" for i in range(6)},
}


def arduino_pin(family: str, code: str | None) -> str | None:
    """What a sketch calls the pin, for the cores where that is certain."""
    if not code:
        return None
    if family == "avr328":
        return _AVR328.get(code)
    if family == "stm32" and re.fullmatch(r"P[A-K]\d+", code):
        return code
    if family in {"esp32", "rp2040"} and (m := re.fullmatch(r"GPIO(\d+)", code)):
        return m[1]
    if family in {"xiao", "arduino"} and re.fullmatch(r"[DA]\d+", code):
        # The cores of these boards define D0; on the Uno and Nano the number is meant.
        return code if family == "xiao" or code[0] == "A" else code[1:]
    return None


CORES = {
    "avr328": "the standard variant of the Arduino AVR core",
    "stm32": "the STM32 core (stm32duino)",
    "esp32": "GPIO numbers, as in the ESP32 core",
    "rp2040": "GPIO numbers, as in the RP2040 cores",
    "xiao": "the Seeed cores for XIAO boards",
    "arduino": "the numbers printed on the Arduino board",
}


def arduino_header(chips: list[Controller], board: str) -> str:
    out = [f"// {_title(chips, board)}"]
    for chip in chips:
        core = CORES.get(chip.family)
        out.append(
            f"// {chip.ref}: pin names of {core}."
            if core
            else f"// {_say(chip.ref)}: no Arduino pin numbers are known for {_say(chip.value)}."
        )
        out.append(f"// {_say(chip.marks)}")
    out += ["#pragma once", "#include <Arduino.h>", ""]
    made = 0
    for chip, row, name in _named(chips):
        pin = arduino_pin(chip.family, row.code)
        if pin is None:
            out.append(f"// {name}: no Arduino number known. {_note(row)}")
            continue
        made += 1
        kind = "uint32_t" if chip.family == "stm32" else "uint8_t"
        out.append(f"static const {kind} BOARD_{name} = {pin};  // {_note(row)}")
    if not made:
        raise NoHeader("no Arduino pin numbers are known for this controller")
    out += [f"// {x}" for x in _left(chips)]
    return "\n".join([*out, ""])


def micropython_pin(family: str, code: str | None) -> str | None:
    if family in {"esp32", "rp2040"} and (m := re.fullmatch(r"GPIO(\d+)", code or "")):
        return m[1]
    if family == "stm32" and (m := re.fullmatch(r"P([A-K]\d+)", code or "")):
        return f'"{m[1]}"'
    return None


def micropython(chips: list[Controller], board: str) -> str:
    out = [f"# {_title(chips, board)}", "# Use: machine.Pin(NAME)"]
    out += [f"# {_say(c.marks)}" for c in chips]
    out.append("")
    made = 0
    for chip, row, name in _named(chips):
        pin = micropython_pin(chip.family, row.code)
        if pin is None:
            out.append(f"# {name}: left out, no MicroPython name known. {_note(row)}")
            continue
        made += 1
        out.append(f"{name} = {pin}  # {_note(row)}")
    if not made:
        raise NoHeader("no MicroPython pin names are known for this controller")
    out += [f"# {x}" for x in _left(chips)]
    return "\n".join([*out, ""])


def table(chips: list[Controller], board: str) -> str:
    import csv
    import io

    held = io.StringIO()
    write = csv.writer(held)
    write.writerow(
        [
            "part",
            "package pin",
            "pin",
            "net",
            "name",
            "direction",
            "direction from",
            "connected to",
            "careful",
            "careful from",
            "left out because",
        ]
    )
    for chip in chips:
        reasons = {x.number: x for x in chip.left}
        for r in chip.rows:
            way = "" if r.direction == "unknown" else r.direction
            cells = [
                chip.ref,
                r.number,
                f"{r.name} ({r.code}, also {', '.join(r.also)})" if r.also else r.name,
                r.net or "",
                r.label,
                way,
                r.direction_from,
                "; ".join(r.on),
                r.reserved,
                r.reserved_from,
                x.why if (x := reasons.pop(r.number, None)) else "",
            ]
            # A spreadsheet runs a cell that starts like a formula.
            write.writerow([f"'{x}" if x[:1] in "=+-@\t\r" and x else x for x in cells])
        for x in reasons.values():
            cells = [chip.ref, x.number, x.name, x.net, *[""] * 6, x.why]
            write.writerow([f"'{y}" if y[:1] in "=+-@\t\r" and y else y for y in cells])
    return held.getvalue()


def make(kind: str, chips: list[Controller], board: str) -> str:
    if not chips:
        raise NoHeader("no controller was found on this board")
    makers = {"c": c_header, "arduino": arduino_header, "micropython": micropython, "csv": table}
    if kind not in makers:
        raise NoHeader(f"there is no format {kind}; known: {', '.join(makers)}")
    return makers[kind](chips, board)
