from __future__ import annotations

import re

from .files import Tree
from .model import CodePin, NotRead, Program, Spot
from .tokens import lines_of

_ROLE = {
    "TWIM_SDA": "SDA", "TWIM_SCL": "SCL", "TWIS_SDA": "SDA", "TWIS_SCL": "SCL", "SPIM_MOSI": "MOSI", "SPIM_MISO": "MISO",
    "SPIM_SCK": "SCK", "UART_TX": "TX", "UART_RX": "RX", "UART_RTS": "RTS", "UART_CTS": "CTS",
}  # fmt: skip
_WAY = {"SDA": "both", "SCL": "both", "MISO": "input", "RX": "input", "CTS": "input", "MOSI": "output", "SCK": "output", "TX": "output", "RTS": "output", "CS": "output"}


def read_overlay(tree: Tree, found: Program) -> None:
    found.kind = "zephyr"
    for name in tree.of(".overlay"):
        lines, _ = lines_of(tree.texts[name])
        if len(tree.of(".overlay")) > 1:
            found.not_read.append(NotRead(text=name, why="there are several overlays, one for each board", file=name, line=0))
            continue
        _one(name, lines, found)
    found.notes.append("Only the overlay was read. The board file of Zephyr may use more pins.")


def _one(name: str, lines: list[tuple[int, str]], found: Program) -> None:
    stack: list[str] = []
    off: list[int] = []
    text, starts = "", []
    for number, line in lines:
        starts.append((len(text), number))
        text += ("" if line.strip().startswith("#") else line) + "\n"

    def line_at(at: int) -> int:
        return next(n for s, n in reversed(starts) if s <= at)

    def add(raw: str, numbering: str, role: str, what: str, at: int, label: str = "", way: str = "") -> None:
        found.pins.append(
            CodePin(
                name=label, raw=raw, numbering=numbering, direction=way or _WAY.get(role, "unknown"), role=role, file=name,
                line=line_at(at), about="" if label else what, uses=[Spot(file=name, line=line_at(at), what=what)],
            )
        )  # fmt: skip

    for m in re.finditer(r"([^{};]*)([{};])", text):
        body, end = m[1], m[2]
        if end == "{":
            head = body.strip()
            stack.append(head)
            close = _close(text, m.end())
            inner = re.sub(r"\{[^{}]*\}", "", text[m.end() : close])
            if re.search(r'status\s*=\s*"disabled"', inner):
                off.append(len(stack))
            continue
        if end == "}":
            if off and off[-1] == len(stack):
                off.pop()
            if stack:
                stack.pop()
            continue
        if off:
            continue
        key, _, value = body.partition("=")
        key, at = key.strip(), m.start() + len(body) - len(body.lstrip())
        head = stack[-1] if stack else ""
        label = head.partition(":")[0].strip().lstrip("&") if head not in {"/", ""} else ""
        for g in re.finditer(r"<&gpio(\d|[a-k])\s+(\d+)([^>]*)>", value) if key.endswith("gpios") else ():
            raw = f"P{g[1].upper()}{int(g[2])}" if g[1].isalpha() else f"P{g[1]}.{int(g[2]):02d}"
            parent = " ".join(stack)
            way = "output" if "leds" in parent else "input" if re.search(r"keys|button", parent) else ""
            role = "CS" if key == "cs-gpios" else ""
            add(raw, "chip" if g[1].isalpha() else "name", role, key, at, label if way else "", way)
        for g in re.finditer(r"NRF_PSEL\(\s*(\w+)\s*,\s*(\d)\s*,\s*(\d+)\s*\)", value):
            add(f"P{g[2]}.{int(g[3]):02d}", "chip", _ROLE.get(g[1], ""), g[1], at)
        for g in re.finditer(r"&(\w+?)_(\w+?)_p([a-k])(\d{1,2})\b", value) if key.startswith("pinctrl") else ():
            role = {"sda": "SDA", "scl": "SCL", "tx": "TX", "rx": "RX", "mosi": "MOSI", "miso": "MISO", "sck": "SCK", "nss": "CS"}.get(g[2], "")
            add(f"P{g[3].upper()}{int(g[4])}", "chip", role, f"{g[1]}_{g[2]}", at)
        for g in re.finditer(r"\b(?:I2C|SPI[MS]?|UART)\d?_(SDA|SCL|TX|RX|MOSI|MISO|SCLK|SCK|CSEL|RTS|CTS)_(?:GPIO|P)(\d{1,2})\b", value):
            add(g[2], "gpio", {"SCLK": "SCK", "CSEL": "CS"}.get(g[1], g[1]), g[0], at)


def _close(text: str, at: int) -> int:
    depth = 1
    for k in range(at, len(text)):
        depth += (text[k] == "{") - (text[k] == "}")
        if not depth:
            return k
    return len(text)
