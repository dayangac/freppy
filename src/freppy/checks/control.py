from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from ..models import Design
from .kinds import kind_of
from .names import is_ground, supply

Level = Literal["high", "low"]
Kind = Literal[
    "enable", "output_enable", "shutdown", "reset", "standby", "mode", "boot", "chip_select"
]
_KINDS: dict[Kind, str] = {
    "output_enable": r"\d?OE\d?|OUT(?:PUT)?_?EN(?:ABLE)?",
    "enable": r"(?:\w+_)?EN\d?|EN_\w+|ENA|ENABLE\d?|CE|ON",
    "shutdown": r"SHDN|SHUTDOWN|SDN|PDN?|PWDN|PWRDN|POWER_?DOWN",
    "reset": r"RST|RESET|MCLR|XRES|(?:SYS|HW)_?RE?SE?T",
    "standby": r"STBY|STDBY|STANDBY|SLEEP|SLP",
    "mode": r"MODE_?\d?|MODE_?SEL",
    "boot": r"BOOT_?\d?|BOOT_?(?:SEL|MODE)",
    "chip_select": r"CS\d?|SS|SSEL|SCS",
}


@dataclass(frozen=True)
class ControlPin:
    ref: str
    pin: str
    name: str
    net: str
    kind: Kind
    rail: Level
    # None if the name does not settle which level is the active one.
    active: Level | None

    @property
    def unsettled(self) -> bool:
        """Whether only the datasheet says what this level does. A mode pin has no wrong level."""
        return self.active is None and self.kind not in ("mode", "boot")


def _match(text: str) -> Kind | None:
    return next((k for k, p in _KINDS.items() if re.fullmatch(p, text)), None)


def control_kind(name: str) -> tuple[Kind, Level | None] | None:
    """What a pin name says the pin controls, and its active level if the name settles it."""
    for raw in re.split(r"[/\s,()|\[\]]+(?![^{]*\})", name.replace("{slash}", "/")):
        bare = re.sub(r"~?\{([^}]*)\}|~", r"\1", raw)
        low = "~" in raw or bare.endswith(("#", "*")) or name.strip().startswith("/")
        text = bare.strip("#*").upper()
        # EN_N is an inverted enable, not the enable of something called N.
        if text.endswith("_N") and (kind := _match(text[:-2])):
            return kind, "low"
        # The B may mean "bar" or a second channel, as in OEB and ENB.
        if text.endswith("B") and (kind := _match(text[:-1].rstrip("_"))):
            return kind, "low" if low else None
        if kind := _match(text):
            return kind, "low" if low else "high" if re.search(r"EN(?!C)", text) else None
        for short in (re.sub(r"^N_?", "", text), re.sub(r"N$", "", text)):
            if short != text and (kind := _match(short)):
                return kind, "low"
    return None


def control_pins(design: Design) -> list[ControlPin]:
    """Control pins of fitted chips that are tied straight to a supply or to ground."""
    out = []
    for part in sorted(design.parts, key=lambda p: p.ref):
        if part.dnp or len(part.pins) < 2 or kind_of(part) not in {"U", "?"}:
            continue
        for pin in part.pins:
            low = is_ground(pin.net)
            if not (low or supply(pin.net)[0]) or not (found := control_kind(pin.name)):
                continue
            rail: Level = "low" if low else "high"
            out.append(
                ControlPin(part.ref, pin.number, pin.name, pin.net or "", found[0], rail, found[1])
            )
    return out
