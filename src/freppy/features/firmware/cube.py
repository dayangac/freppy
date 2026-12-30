from __future__ import annotations

import re

from .files import Tree
from .model import CodePin, NotRead, Program, Spot

_ROLE = [
    (r"I2C\d_SDA", "SDA", "both"), (r"I2C\d_SCL", "SCL", "both"), (r"SPI\d_MOSI", "MOSI", "output"), (r"SPI\d_MISO", "MISO", "input"),
    (r"SPI\d_SCK", "SCK", "output"), (r"SPI\d_NSS", "CS", "output"), (r"(?:LP)?US?ART\d_TX", "TX", "output"),
    (r"(?:LP)?US?ART\d_RX", "RX", "input"), (r"(?:LP)?US?ART\d_RTS\w*", "RTS", "output"), (r"(?:LP)?US?ART\d_CTS\w*", "CTS", "input"),
]  # fmt: skip


def read_ioc(tree: Tree, found: Program) -> None:
    """The pin table of a CubeMX project. It is the source of the code, so the code is not read."""
    found.kind = "cubemx"
    name = tree.of(".ioc")[0]
    pins: dict[str, dict[str, tuple[str, int]]] = {}
    shared: dict[str, str] = {}
    for number, line in enumerate(tree.texts[name].split("\n"), 1):
        key, eq, value = line.strip().partition("=")
        if not eq or key.startswith("#"):
            continue
        value = value.replace("\\:", ":").replace("\\#", "#").strip()
        if key == "Mcu.UserName":
            found.chip = value
        elif m := re.match(r"SH\.([^=]+)\.\d+$", key):
            shared.setdefault(m[1], value.split(",")[0])
        elif m := re.match(r"(P[A-K]\d{1,2})(?!\d)[^.=]*\.(Signal|GPIO_Label)$", key.replace("\\ ", " ")):
            held = pins.setdefault(m[1], {})
            if m[2] in held and held[m[2]][0] != value:
                found.not_read.append(NotRead(text=m[1], why="the file gives this pin twice", file=name, line=number))
            held[m[2]] = (value, number)
    for pin, says in pins.items():
        if "Signal" not in says:
            continue
        signal, line = says["Signal"]
        signal = shared.get(signal, signal)
        label = says.get("GPIO_Label", ("", 0))[0].split("[")[0].strip()
        way, role = "unknown", ""
        if signal == "GPIO_Output":
            way = "output"
        elif signal in {"GPIO_Input", "GPIO_Analog"} or re.match(r"GPIO_EXTI|ADC\w*_IN|GPXTI", signal):
            way = "input"
        elif re.match(r"DAC\w*_OUT", signal) or re.match(r"TIM\d+_CH", signal):
            way = "output" if signal.startswith("DAC") else "unknown"
        for pattern, kind, direction in _ROLE:
            if re.fullmatch(pattern, signal):
                way, role = direction, kind
        about = "" if signal.startswith(("GPIO", "GPXTI")) else signal
        found.pins.append(
            CodePin(
                name=label, raw=pin, numbering="chip", direction=way, role=role, about=about, file=name, line=line,
                uses=[Spot(file=name, line=line, what=signal)],
            )
        )  # fmt: skip
    if not found.pins:
        found.not_read.append(NotRead(text=name, why="no pin has a signal in it", file=name, line=0))
