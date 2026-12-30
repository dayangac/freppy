"""Programs and boards that surely do not fit, made from ones that do."""

from itertools import combinations

from firmware_board import CHIPS, board, symbol
from firmware_code import FAMILIES

NOWHERE = {"avr": ("10", "6", "PD6"), "uno": ("21", "6", ""), "nano": ("9", "6", ""), "esp32": ("10", "25", ""), "s3": ("19", "11", ""),
           "c3": ("16", "2", ""), "pico": ("24", "18", ""), "rp2040": ("29", "18", ""), "stm32": ("29", "", "PA8"), "nrf": ("19", "", "P0.16")}  # fmt: skip
# Not on this chip or module at all.
ABSENT = {"avr": "77", "uno": "42", "nano": "42", "esp32": "24", "s3": "33", "c3": "30", "pico": "23", "rp2040": "35", "stm32": "PE4", "nrf": "P1.02"}


def pins_of(name):
    chip, _, col, _ = FAMILIES[name]
    return {k: r[col] for k, r in CHIPS[chip][2].items()}


def tied(chip, signal, net):
    """The signal is not wired to the chip, and its pin hangs on a supply."""
    made = board(chip, without=(signal,))
    number = CHIPS[chip][2][signal][0]
    u1 = made.part("U1")
    u1.pin(number).net = net
    from tests.features.firmware.firmware_board import design

    return design(*made.parts)


def wrong(name):
    """(what is wrong, pins that the program uses, board)."""
    chip, _, col, _ = FAMILIES[name]
    p = pins_of(name)
    signals = [k for k in p if not (name == "nrf-zephyr" and k == "POT")]
    default = {"SDA", "SCL"} if name.endswith("arduino") and chip in {"avr", "uno", "nano"} else set()
    coded = [k for k in signals if k not in default]
    good = board(chip)
    for k in coded:
        yield f"{k} on an open pin", p | {k: NOWHERE[chip][col]}, good
        yield f"{k} on a pin that is absent", p | {k: ABSENT[chip]}, good
    # The Pico SDK only names the bus, and the pin settles the line: the same program.
    same = [{"SDA", "SCL"}, {"TX", "RX"}] if name.endswith("-sdk") else []
    for a, b in combinations(coded, 2):
        if {a, b} in same:
            continue
        yield f"{a} and {b} exchanged in the code", p | {a: p[b], b: p[a]}, good
    for a, b in combinations(signals, 2):
        yield f"{a} and {b} exchanged on the board", p, board(chip, swap=(a, b))
    for k in signals:
        yield f"{k} left out on the board", p, board(chip, without=(k,))
        yield f"{k} tied to ground", p, tied(chip, k, "GND")
        yield f"{k} tied to a supply", p, tied(chip, k, "+3V3")
    for a in coded:
        for b in coded:
            if a != b and name != "stm32-cube":
                yield f"{a} on the pin of {b}", p | {a: p[b]}, good
    if col == 1:
        numbers = {n for n, _, _ in symbol(CHIPS[chip][0])}
        package = {k: CHIPS[chip][2][k][0] for k in coded}
        assert set(package.values()) <= numbers
        yield "package pin numbers in the code", p | package, good
        for k in coded:
            if package[k] != p[k]:
                yield f"package pin number of {k} in the code", p | {k: package[k]}, good
